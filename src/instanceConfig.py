"""Deployment-instance configuration (change: instance-agnostic-config).

One config file (`config/instance.yaml` by default; path overridable via
``RISKI_INSTANCE_CONFIG``) plus an environment overlay
(``RISKI_<SECTION>__<KEY>``, double underscore splits nesting) makes the
pipeline runnable against a second OParl backend (new database, new
download folders, another city) without touching source code. The
repository ships only the TEMPLATE (``config/instance.yaml.template`` —
copy it to the live path on a new deployment); the live
``config/instance.yaml`` is deployment-local and git-ignored. Without a
config file the loader resolves pure ``DEFAULTS``.

Resolution order per value: environment variable → instance config file →
code-level defaults (``DEFAULTS`` — the current Karlsruhe deployment). When
neither env override nor config file is present, every value equals
today's behavior, so existing deployments and tests need no config file.

Config-anchored environment defaults (change: config-anchored-env-defaults):
environment-controlled knobs with defaults NEVER carry verbatim literals
at their call sites. Each knob's default lives in ``DEFAULTS`` (mirrored
by ``config/instance.yaml.template``) and resolves via :func:`flag` /
:func:`setting`: legacy env name first (``ALIASES`` — e.g. ``REMOTE_LLM_LOG``,
``RISKI_TIMING``, ``RISKI_GROUNDING_TIMEOUT``), then the config file
(including the ``RISKI_<SECTION>__<KEY>`` overlay), then the ``DEFAULTS``
anchor. Bootstrap identifiers (``RISKI_INSTANCE_CONFIG``, ``RISKI_DATA_DIR``),
credentials and foreign endpoints stay plain ``os.getenv`` reads
(``ALLOWED_ENV_BOOTSTRAP`` allowlist, enforced by the unit-suite guard).
``config_key_for_env`` documents each alias's anchor.

Coarse data-root contract (change: update-preflight-dirs, 2026-12-28):
``RISKI_DATA_DIR`` — the same env the orchestrator (``src/riskiUpdate.py``)
and ``src/update/pgIngestGate.py`` already honor — rewrites the four
``paths`` directory defaults to ``<RISKI_DATA_DIR>/ko{,_pdf,_extracted,_sums}``.
Precedence mirrors the documented rule (env > file > defaults): a
fine-grained ``RISKI_PATHS__*`` env override beats it, it beats the
instance config file's pinned paths (the shipped
``config/instance.yaml.template`` documents the Karlsruhe defaults and
must not quarantine a foreign deployment back onto ``/mnt_ai``). One
env var only — no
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
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Tuple

import yaml

DEFAULT_CONFIG_PATH = "config/instance.yaml"
#: the SHIPPED template is the carrier of the deployment-shape defaults
# (path literals live THERE, not in code — owner rule 2026-12-31;
# tracked file, so it is always present in a checkout)
TEMPLATE_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "instance.yaml.template")
ENV_PREFIX = "RISKI_"
ENV_NESTING_SEP = "__"


def _template_defaults() -> Dict[str, Any]:
    """Parse the shipped template once (cached per process) to source
    the path-ish DEFAULTS values from it (owner rule: no host path
    literals in module code)."""
    try:
        with open(TEMPLATE_CONFIG_PATH, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001 - defaults must never crash imports
        import logging
        logging.getLogger(__name__).warning(
            "instanceConfig: shipped template unreadable (%s) — "
            "DEFAULTS path values empty; deployments MUST provide their "
            "own config file (RISKI_INSTANCE_CONFIG)", exc)
        return {}


_TEMPLATE_OPTS = _template_defaults()

# Code-level defaults — the deployment-shape/path VALUES live in the
# shipped template (see _template_defaults); an absent instance config
# reproduces the template (Karlsruhe default) exactly.
_tpl_paths = _TEMPLATE_OPTS.get("paths") or {}
_tpl_update = _TEMPLATE_OPTS.get("update") or {}
DEFAULT_DATA_DIR = str(Path(_tpl_paths.get("json_dir", "")).parent)

# path keys that derive from RISKI_DATA_DIR (see module docstring): key ->
# subdirectory below the data root. The derived values replace the
# Karlsruhe defaults below at the DEFAULTS stage of _build_config().
DATA_DIR_DERIVED_PATHS = {
    "json_dir": "ko",
    "pdf_dir": "ko_pdf",
    "extracted_dir": "ko_extracted",
    "sums_dir": "ko_sums",
}

DEFAULTS: Dict[str, Dict[str, Any]] = deepcopy(_TEMPLATE_OPTS)

# ----------------------------------------------------------------------
# REQUIRED defaults manifest (STRUCTURAL wiring, not values — the values
# live in config/instance.yaml.template, the single defaults source).
# Every dotted path callers resolve (see ALIASES + the direct
# setting() call sites) must exist in the shipped defaults file, else
# the import fails loudly: a silently partial defaults set must never
# reach a deployment.
# ----------------------------------------------------------------------
_EXTRA_REQUIRED_DEFAULTS = (
    "update.chain_phase_timeout",
    "import.miss_budget",
    "import.ocr_scope",
    "import.scope",
    "import.summarize_scope",
    "import.tags_scope",
    "oparl.filter_horizon_min_days",
    "paths.newsletter_dir",
)


def _required_default_keys() -> Tuple[str, ...]:
    keys = set(_EXTRA_REQUIRED_DEFAULTS)
    for _env, target in ALIASES.items():
        anchors = target if isinstance(target, list) else [target]
        for sec, key in anchors:
            keys.add(f"{sec}.{key}")
    return tuple(sorted(keys))


def _dotted(m: Dict[str, Any], prefix: str = "") -> set:
    out = set()
    for k, v in m.items():
        p = f"{prefix}.{k}" if prefix else k
        out |= _dotted(v, p) if isinstance(v, dict) else {p}
    return out


def _require_completeness(shipped: Dict[str, Any]) -> None:
    if not shipped:
        raise RuntimeError(
            "instanceConfig: config/instance.yaml.template unreadable — "
            "no defaults available (it is the single defaults source); "
            "restore the file or point RISKI_INSTANCE_CONFIG at a live "
            "config")
    _leaf_exclusion = {
        "frontend.data_sources",   # list value (not a scalar leaf)
        "oparl.bodies", "oparl.url_rewrites",
    }
    have = _dotted(shipped)
    have |= _leaf_exclusion
    missing = [k for k in _required_default_keys() if k not in have]
    if missing:
        raise RuntimeError(
            "instanceConfig: shipped defaults incomplete — missing key "
            f"paths in config/instance.yaml.template: {missing} (the "
            "template is the single defaults source; restore the keys "
            "or adjust the anchors)")
    # belt: keys present but wrong invoked type (dict where scalar
    # expected) would break resolution downstream — scalar leaves must
    # not be dicts
    for k in _required_default_keys():
        node: Any = shipped
        for part in k.split("."):
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            node = node[part]
        if isinstance(node, dict):
            raise RuntimeError(
                f"instanceConfig: shipped defaults incomplete — key "
                f"'{k}' resolves to a mapping, expected a scalar in "
                "config/instance.yaml.template")


def config_path() -> str:
    """Path of the instance config file (env ``RISKI_INSTANCE_CONFIG``)."""
    return os.getenv("RISKI_INSTANCE_CONFIG") or DEFAULT_CONFIG_PATH


# ----------------------------------------------------------------------
# Config-anchored environment defaults (change:
# config-anchored-env-defaults). Every env-controlled knob with a default
# value resolves through flag()/setting() below; the literal default
# lives in the SHIPPED TEMPLATE (single source — change
# defaults-single-source-instance-yaml), never at the call site. Legacy
# env names keep working via ALIASES (env > config file > shipped
# defaults anchor).
# ----------------------------------------------------------------------

# verbatim os.getenv defaults are only acceptable for identifiers that
# must resolve BEFORE a config can exist, credentials, and foreign-system
# endpoints — enforced by the unit-suite guard test against this set
ALLOWED_ENV_BOOTSTRAP = {
    "RISKI_INSTANCE_CONFIG",   # locates the config file itself
    "RISKI_DATA_DIR",          # coarse pre-config path contract
    "POSTGRES_URL", "POSTGRES_RO_URL", "RISKI_PG_ADMIN_DB",  # credentials
    "RISKI_USER", "RISKI_PASSWORD",  # legacy analysis scripts (credentials)
    "STATE_TOKEN_SECRET",      # thread-state signing secret (credential)
    "RIS_DATABASE_URL",        # schema-server foreign endpoint
    "SYSONE_TIMEOUT",          # foreign decoder endpoint knob
}

# legacy env name -> (section, key) in DEFAULTS. An entry may map to
# MULTIPLE anchors when one env name feeding call sites with different
# historical effective defaults (RISKI_GATE_VERIFY_FRACTION: the ingest
# gate drift check 0.01, the crawl-side inline pass 0.0) — setting the
# env overrides both, exactly like before.
ALIASES: Dict[str, Any] = {
    "REMOTE_LLM_LOG": ("remote", "llm_log"),
    "REMOTE_PROMPT_ENFORCE": ("remote", "prompt_enforce"),
    "REMOTE_MAX_RETRIES": ("remote", "max_retries"),
    "REMOTE_BASE_DELAY": ("remote", "base_delay"),
    "EMBED_DIM": ("remote", "embed_dim"),
    "EMB_DIM": ("remote", "embed_dim"),
    "REMOTE_REASONING_EFFORT": ("remote", "reasoning_effort"),
    "LEXICAL_STOP_TERMS_FILE": ("paths", "lexical_stop_terms_file"),
    "MEETING_WEB_URL_FILE": ("paths", "meeting_web_url_file"),
    "KG_APP_INTEGRATION": ("search", "kg_app_integration"),
    "RISKI_PARALLEL_SIGNALS": ("search", "parallel_signals"),
    "RISKI_PHRASE_RECALL": ("search", "phrase_recall"),
    "RISKI_CHUNK_RECALL": ("search", "chunk_recall"),
    "RISKI_ASK_PARALLEL": ("search", "ask_parallel"),
    "RISKI_FACET_TTL": ("search", "facet_ttl"),
    "RISKI_TIMING": ("telemetry", "timing"),
    "RISKI_API_TRACE": ("telemetry", "api_trace"),
    "REMOTE_LLM_LOG_PATH": ("remote", "llm_log_path"),
    "RISKI_PROMPTS_CONFIG": ("remote", "prompts_config"),
    "RISKI_SNAPSHOT_DIR": ("update", "snapshot_dir"),
    "RISKI_UPDATE_LOCK": ("update", "lock_file"),
    "RISKI_SUMMARY_LOG": ("update", "summary_log"),
    "RISKI_GROUNDING_TIMEOUT": ("update", "grounding_timeout"),
    "RISKI_PHASE_TIMEOUT": ("update", "phase_timeout"),
    "RISKI_GATE_VERIFY_FRACTION": [
        ("update", "gate_verify_fraction"),
        ("update", "gate_verify_fraction_crawl"),
    ],
    "RISKI_PII_ERASURE": ("update", "pii_erasure_enabled"),
    "RISKI_PII_ERASURE_APPLY": ("update", "pii_erasure_apply"),
    "RISKI_PII_ERASURE_NO_LLM": ("update", "pii_erasure_no_llm"),
    "RISKI_PII_ERASURE_MAX_FILES": ("update", "pii_erasure_max_files"),
    "RISKI_PII_ERASURE_TIMEOUT": ("update", "pii_erasure_timeout"),
    "RISKI_PII_ERASURE_STATE": ("update", "pii_erasure_state"),
    "RISKI_PII_ERASURE_ARTIFACTS": ("update", "pii_erasure_artifacts"),
    "RISKI_STORY_LLM_SLEEP": ("stories", "llm_sleep"),
    "RISKI_STORY_LLM_RETRY_SLEEP": ("stories", "llm_retry_sleep"),
    "RISKI_STORY_OLC_FALLBACK": ("stories", "olc_fallback"),
    "RISKI_STORY_DI_FALLBACK": ("stories", "di_fallback"),
    "RISKI_STORY_DI_MODEL": ("stories", "di_model"),
    "RISKI_IMPORT_WORKERS": ("update", "import_workers"),
    "RISKI_CHUNK_HARD": ("update", "chunk_hard"),
    "RISKI_OLLAMA_PRELOAD": ("remote", "ollama_preload"),
    "RISKI_OLLAMA_PRELOAD_TIMEOUT": ("remote", "ollama_preload_timeout"),
    "RISKI_OLLAMA_KEEP_ALIVE": ("remote", "ollama_keep_alive"),
    "STATE_TOKEN_MAX_AGE": ("search", "state_token_max_age"),
}

_TRUTHY_OFF = {"0", "false", "no", "off"}


_require_completeness(_TEMPLATE_OPTS)


def config_key_for_env(env_name: str):
    """The (section, key) anchor(s) a legacy env name maps to (first
    anchor when multiple); (None, None) when the name is not aliased."""
    target = ALIASES.get(env_name)
    if target is None:
        return (None, None)
    anchors = target if isinstance(target, list) else [target]
    return anchors[0]


def _alias_anchors(env_name: str):
    target = ALIASES.get(env_name)
    if target is None:
        return []
    return list(target) if isinstance(target, list) else [target]


def _knob_value(section_name: str, key: str, env_names: tuple):
    """env > config file (incl. RISKI_*__* overlay) > DEFAULTS anchor."""
    for name in env_names:
        value = os.getenv(name)
        if value is not None and value != "":
            return value
    return (get_instance_config().get(section_name) or {}).get(key)


def _env_names(env: str, env_alt: tuple) -> tuple:
    return ((env,) if env else ()) + tuple(env_alt)


def flag(section_name: str, key: str, env: str = None,
         env_alt: tuple = ()) -> bool:
    """Boolean/kill-switch knob (config-anchored default; change:
    config-anchored-env-defaults). Parsing matches today's convention:
    lowercase-trimmed value in {"0","false","no","off"} -> False, else
    True (non-strings via bool())."""
    value = _knob_value(section_name, key, _env_names(env, env_alt))
    if isinstance(value, str):
        return value.strip().lower() not in _TRUTHY_OFF
    return bool(value)


def setting(section_name: str, key: str, env: str = None,
            env_alt: tuple = (), cast=None):
    """String/number/path knob (config-anchored default; change:
    config-anchored-env-defaults). ``cast`` applies exactly like the
    former ``int(os.getenv(...))`` / ``float(os.getenv(...))`` — raising
    on garbage values."""
    value = _knob_value(section_name, key, _env_names(env, env_alt))
    if cast is not None and value is not None:
        return cast(value)
    return value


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
