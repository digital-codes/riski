"""Deployment-instance configuration (change: instance-agnostic-config).

One config file (`config/instance.yaml` by default; path overridable via
``RISKI_INSTANCE_CONFIG``) plus an environment overlay
(``RISKI_<SECTION>__<KEY>``, double underscore splits nesting) makes the
pipeline runnable against a second OParl backend (new database, new
download folders, another city) without touching source code.

Resolution order per value: environment variable → instance config file →
code-level defaults (``DEFAULTS`` — the current Karlsruhe deployment). When
neither env override nor config file is present, every value equals
today's behavior, so existing deployments and tests need no config file.

Coarse data-root contract (change: update-preflight-dirs, 2026-12-28):
``RISKI_DATA_DIR`` — the same env the orchestrator (``src/riskiUpdate.py``)
and ``src/update/pgIngestGate.py`` already honor — rewrites the four
``paths`` directory defaults to ``<RISKI_DATA_DIR>/ko{,_pdf,_extracted,_sums}``.
Precedence mirrors the documented rule (env > file > defaults): a
fine-grained ``RISKI_PATHS__*`` env override beats it, it beats the
instance config file's pinned paths (the shipped ``config/instance.yaml``
documents the Karlsruhe defaults and must not quarantine a foreign
deployment back onto ``/mnt_ai``). One env var only — no
``RISKI_PATHS__*`` quartet — re-routes crawler + enrichment to the same
foreign tree.

Known second-instance target (verification, see design D6/open questions):
Dresden — https://oparl.dresden.de/system (public OParl 1.1, single body
"0001", SOMACOS Session); requires its own database name and download
folders, never shared with the Karlsruhe instance.
"""

# Dual-mode import support.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

import copy
import functools
import os
from pathlib import Path
from typing import Any, Dict

import yaml

DEFAULT_CONFIG_PATH = "config/instance.yaml"
ENV_PREFIX = "RISKI_"
ENV_NESTING_SEP = "__"

# Code-level defaults == today's Karlsruhe deployment (single source of
# truth; an absent instance config reproduces current behavior exactly).
DEFAULT_DATA_DIR = "/mnt_ai/data/odd26/ris"

# path keys that derive from RISKI_DATA_DIR (see module docstring): key ->
# subdirectory below the data root. The derived values replace the
# Karlsruhe defaults below at the DEFAULTS stage of _build_config().
DATA_DIR_DERIVED_PATHS = {
    "json_dir": "ko",
    "pdf_dir": "ko_pdf",
    "extracted_dir": "ko_extracted",
    "sums_dir": "ko_sums",
}

DEFAULTS: Dict[str, Dict[str, Any]] = {
    "oparl": {
        # OParl 1.1 system URL and crawl scope (change: oparl-endpoint-web2
        # — Karlsruhe moved web1.karlsruhe.de → web2.karlsruhe.de; web2
        # serves proper /ris/oparl paths, so the former "/ris prefix
        # restore" rewrite rule is gone; the rewrite MECHANISM stays for
        # other instances / endpoint regressions, add rules via instance
        # config)
        "system_url": "https://web2.karlsruhe.de/ris/oparl",
        "bodies": [],  # empty = crawl every body the system reports
        "page_limit": 1000,
        "request_delay": 0.25,
        # ordered regex rewrites applied to fetched URLs (empty by default)
        "url_rewrites": [],
    },
    "paths": {
        "json_dir": f"{DEFAULT_DATA_DIR}/ko",
        "pdf_dir": f"{DEFAULT_DATA_DIR}/ko_pdf",
        "extracted_dir": f"{DEFAULT_DATA_DIR}/ko_extracted",
        "sums_dir": f"{DEFAULT_DATA_DIR}/ko_sums",
        "log_filename": "ko_update_crawl.log",
        # per-deployment feature-config files (referenced, not duplicated)
        "intents_file": "config/intents.yaml",
        "lexical_stop_terms_file": "config/lexical_stop_terms.txt",
        "meeting_web_url_file": "config/meeting_web_url.txt",
    },
    "geo": {
        # street/district source data (see pgAddStreets/pgAddDistricts)
        "streets_file": "docs/streetNames.json",
        "districts_file": "references/geo/stadtteile.geojson",
        "district_columns": {"name": "NAME", "number": "NUMMER"},
        # city name for the map view and the address-block boilerplate
        # heuristic (house number + postal code + city)
        "city": "Karlsruhe",
        "map_center": [49.0069, 8.4037],
        "map_zoom": 12,
    },
    "rules": {
        # deterministic geo-gate address-block regex city (geoGate)
        "address_regex_city": "Karlsruhe",
        # venue-boilerplate patterns stripped before file geo matching
        # (pgAddFileGeoRefs); Karlsruhe's town-hall venue line
        "venue_noise": [
            r"(Bürgerssa?al\s*[,\s]+\s*)?Rath(aus|auses)(\s+(?:am|auf dem))?\s+Marktplatz\b",
        ],
        # Karlsruhe product-code convention in Haushalt document types
        "haushalt_codes": True,
        # organization classification: ordered (regex → label) rules
        "org_classification": [
            {"pattern": r"^ortschaftsrat\b", "label": "Ortschaftsrat"},
            {"pattern": r"ausschuss", "label": "Ausschuss"},
            {"pattern": r"beirat", "label": "Beirat und Stiftung"},
            {"pattern": r"^gemeinderat\b", "label": "Gemeinderat"},
            {"pattern": r"^ortsverwaltung\b", "label": "Ortsverwaltung"},
            {"pattern": r"^dezernat\b", "label": "Dezernat"},
            {"pattern": r"\beamt\b|amt für|amt$", "label": "Amt"},
            {"pattern": r"^eigenbetrieb\b", "label": "Eigenbetrieb"},
            {"pattern": r"fraktion", "label": "Fraktion"},
            {"pattern": r"gmbh|ggmbh|gmbh \(| ag\b|verbund|stadtwerke|volkswohnung|betriebe",
             "label": "Beteiligungsgesellschaft"},
            {"pattern": r"^stabsstelle\b", "label": "Stabsstelle"},
            {"pattern": r"^personalrat\b", "label": "Personalrat"},
        ],
        "org_classification_fallback": "Sonstiges",
    },
    "search": {
        # Hybrid recall fusion weights (change: fix-hybrid-search-ranking).
        # Weighted-RRF: score(id) = Σ_s w_s / (k + rank_s). Signal order is
        # always (lexical, name-vectors, content-vectors) — see
        # docs/search-weights.md (must be updated in the same commit as any
        # behavioural change here).
        # fusion mode: "scores" = per-signal normalized score blending
        # (change: fix-hybrid-search-ranking) — absolute calibration keeps
        # within-signal strength (a cosine 0.35 chunk outranks a 0.47 one);
        # "rrf" = original rank-only reciprocal-rank fusion (kill switch)
        "fusion_mode": "scores",
        # change: add-bm25-hybrid-search — bm25 = german-config tsvector
        # rank signal over File_chunks.text_pii (medium slot like nv)
        "fusion_weights": {"lex": 1.5, "nv": 0.8, "vc": 1.2, "bm25": 0.8},
        # calibration anchors for score blending (see docs/search-weights.md):
        # lexical similarity below lex_floor scores 0, above 1.0 scores 1;
        # cosine distance vec_near -> 1.0, vec_far -> 0.0 (linear between)
        "fusion_score_calibration": {
            # empirically calibrated on live queries (name-vector distances
            # cluster at 0.26–0.45; lexical matches meaningful above ~0.35)
            "lex_floor": 0.35, "vec_near": 0.20, "vec_far": 0.85,
            # change: add-bm25-hybrid-search — ts_rank_cd spans on 7k-char
            # chunks; initial anchors, recalibrate with the golden set
            "bm25_floor": 0.02, "bm25_ceiling": 0.25,
        },
        # false falls back to plain RRF (all weights 1.0) — kill switch
        "weighted_fusion": True,
        # change: add-bm25-hybrid-search — bm25-style term-rank signal over
        # File_chunks.text_pii (generated tsvector + GIN). Default OFF:
        # adoption is a measured operator decision (golden-set gate); env
        # override RISKI_SEARCH__BM25_RECALL follows the standard overlay;
        # RISKI_BM25_RECALL=0 hard-blocks regardless of config.
        "bm25_recall": False,
        # rerank acceptance cutoff (files need rerank score >= cutoff)
        "rerank_cutoff": 0.8,
        # a lexically-matching File is kept when its rerank score is below
        # `rerank_cutoff`, ranked by fusion * min(rerank, cutoff)
        "lexical_rerank_override": True,
        # per-signal recall depth (change: fix-hybrid-search-ranking
        # extension) — candidates collected per signal before fusion; the
        # dominant cost is the content HNSW oversample (limit*6, cap 1000)
        "per_signal": 100,
        # rerank runs over the first N candidates by fused score BEFORE the
        # top_k cut; candidates beyond the window keep the clamped fallback
        # score fusion * rerank_cutoff. Batch reranker = one HTTP call for
        # the whole window; chat reranker = N LLM calls (lower for chat)
        "rerank_max_candidates": 60,
        # listwise chat rerank (fragment B): fired only when the reranker
        # is dropped (RERANK_MODE None); ONE SUMMARY_MDL call over the
        # fused-first candidates. Window 50 because minutes protocols fuse
        # at rank 30-45 behind name-vector ghost matches; each entry shows
        # a 600-char snippet of the best chunk (~8k prompt tokens/call).
        "listwise_rerank": True,
        "listwise_window": 50,
        # change: ask-parallel-recall — shard fan-out for the listwise
        # stage, clamped to 1..4 (owner cap on concurrent remote calls).
        # MODEL-DEPENDENT: default 4 — with reasoning chat models
        # (mistral-5*) per-call reasoning scales with candidate count, so
        # the shard fan-out wins (measured 2026-12-29, report update
        # section); set 1 (the pristine single call) for non-reasoning
        # models (mistral-small class measured WORSE sharded). Kill
        # switch: RISKI_ASK_PARALLEL=0 disables the ask-path pool (shards
        # AND the summary-context prewarm run without it).
        "listwise_shards": 4,
    },
    "pii": {
        # Storage-level PII masking (change: mask-pii-text): the mirrors
        # (File.teaser_pii / File_chunks.text_pii, person names replaced by
        # same-length "X" runs) are maintained on EVERY update run by the
        # trailing pii_masks phase. This flag controls only CONSUMPTION:
        # when true (default) the result summarizer reads the masked
        # mirrors; false = raw text everywhere (kill switch — mirrors stay
        # maintained, re-enabling is instantly safe).
        "use_pii_text": True,
    },
    "web": {
        "cors_origins": [
            "http://localhost:5173", "http://localhost:4173",
            "http://localhost:5199",
        ],
        # Karlsruhe calendar convention: base URL + "termin-<nr>" + TOP anchor
        "meeting_url_template": "{base}termin-{number}",
    },
    "frontend": {
        "title": "RISKI Karlsruhe",
        "heading": "Das Karlsruher Ratsinformationssystem — erklärt.",
        "footer": ("riski — das Karlsruher Ratsinformationssystem erklären "
                   "… offene OParl-Daten der Stadt Karlsruhe"),
        "default_query": ("wo liegt die Governance für Digitalisierung "
                          "bei der Stadt Karlsruhe"),
        "oparl_link": "https://web2.karlsruhe.de/ris/oparl",
        "imprint_url": "/#/impressum",
        "privacy_url": "/#/datenschutz",
        "data_sources": [
            {"name": "Sitzungskalender der Stadt Karlsruhe",
             "url": "https://sitzungskalender.karlsruhe.de/db/ratsinformation/start"},
        ],
    },
}


def config_path() -> str:
    """Path of the instance config file (env ``RISKI_INSTANCE_CONFIG``)."""
    return os.getenv("RISKI_INSTANCE_CONFIG") or DEFAULT_CONFIG_PATH


def _env_overrides() -> Dict[str, Any]:
    """Nested dict from ``RISKI_<SECTION>__<KEY>`` environment variables
    (values parsed as YAML scalars so numbers/bools/lists work; a parse
    failure keeps the raw string)."""
    out: Dict[str, Any] = {}
    for key, value in os.environ.items():
        if not key.startswith(ENV_PREFIX) or ENV_NESTING_SEP not in key:
            continue
        path = key[len(ENV_PREFIX):].lower().split(ENV_NESTING_SEP)
        node = out
        for part in path[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                break  # conflicting nesting; ignore this variable
        else:
            try:
                import yaml as _y

                parsed = _y.safe_load(value)
            except Exception:  # noqa: BLE001 - keep raw text on parse errors
                parsed = value
            node[path[-1]] = parsed
    return out


def _deep_merge(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """Overlay wins per leaf key; nested dicts merge recursively."""
    out = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_config_file(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(
            f"instance config {path!r} must be a mapping of sections")
    return data


def _apply_data_dir(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Rewrite ``RISKI_DATA_DIR``-derived paths (coarse env contract; the
    fine-grained ``RISKI_PATHS__*`` overlay applied after it still wins
    per key). ``cfg`` is modified in place and returned."""
    data_dir = (os.getenv("RISKI_DATA_DIR") or "").strip()
    if not data_dir:
        return cfg
    paths = dict(cfg.get("paths") or {})
    root = Path(data_dir)
    for key, sub in DATA_DIR_DERIVED_PATHS.items():
        paths[key] = str(root / sub)
    cfg["paths"] = paths
    return cfg


def _build_config() -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULTS)
    path = config_path()
    if os.path.exists(path):
        cfg = _deep_merge(cfg, _load_config_file(path))
    # coarse env contract AFTER the file (env > file), BEFORE the
    # fine-grained RISKI_PATHS__* overlay (fine-grained > coarse)
    cfg = _deep_merge(cfg, _apply_data_dir(cfg))
    cfg = _deep_merge(cfg, _env_overrides())
    return cfg


@functools.lru_cache(maxsize=1)
def get_instance_config() -> Dict[str, Any]:
    """The merged instance configuration (cached per process).

    Tests can call ``get_instance_config.cache_clear()`` after mutating the
    environment or writing a config file."""
    return _build_config()


def section(name: str) -> Dict[str, Any]:
    """A single config section, merged over its defaults."""
    return get_instance_config().get(name) or {}


def clear_cache() -> None:
    """Drop the cached config (config file / env changed under us)."""
    get_instance_config.cache_clear()
