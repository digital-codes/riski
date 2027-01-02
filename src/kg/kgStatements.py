"""Extract request and response statements per pair (stage 4).

Capability: ``kg-statement-extraction`` (task 5.1/5.2). For each
identified pair two structured LLM calls (JSON-constrained prompts, one
per stage — design D5/D11):

* **request stage** over the pair's request/modification documents:
  topic/title, request type, meeting date, document id + file names,
  author (joined from the author statement row), intended impact,
  affected audience, actor, precise requested action, start/end dates,
  expected benefit, involved cost — with source document/chunk
  references; fields stay EMPTY when the source has nothing.
* **response stage** over the response documents (verified protocols,
  agenda-item files) + the pair's outcome:
  response type, result, action, executing actor, expected cost,
  start/end dates, modifications to the request, dependencies or
  constraints (e.g. third-party funding condition, Haushaltssperre).
* modification pairs (class ``modification``) are linked to the closest
  original request pair by deterministic title similarity (difflib
  ratio ≥ 0.75 among request pairs around the same meeting date).

Extracted pairs move status ``identified -> statements`` (resume-safe:
re-runs skip completed pairs). Statements land in the kg layer of the
main PostgreSQL database directly (``kg_statements``/``kg_groundings``
— change: kg-store-postgres-cutover); grounding bags materialize their
``kg_groundings`` record in the same run.

Usage::

    python -m src.kg.kgStatements --limit 10            # sample
    python -m src.kg.kgStatements --model granite4.2:8b # default
    python -m src.kg.kgStatements --skip-request        # responses only
    python -m src.kg.kgStatements --endpoint deepinfra  # nemotron backend
    python -m src.kg.kgStatements --grounding-only      # backfill grounding
                                                        # rows (model-free)

Endpoints come from the named registry (``--endpoint``, default
``"ollama"``, the offline fallback); ``deepinfra`` resolves the baseline
nemotron model from ``config/extract_defaults.yaml`` and records model //
endpoint provenance on every statement and grounding row. The inline
crosscheck critic rides the greenpt metis SystemOne decision model
(``SYSONE_URL``/``SYSONE_MDL``/``SYSONE_KEY`` in ``private.py``,
threshold noul ≥ 0.5; ``--crosscheck-verdict-model`` names only the
language-model FALLBACK for SystemOne-unreachable runs — with `None`
the fallback falls to the client's default chat model."""

from __future__ import annotations

try:  # script-mode import bootstrap
    import _bootstrap  # noqa: F401
except ImportError:
    pass

import argparse
import difflib
import json
from typing import Any

from src.db import get_engine, get_logger
from src.kg.kgRemote import KgRemote
from src.kg.kgStore import KgStore
from src.kg.kgStatus import StatusTicker
from src.kg.kgVocab import load_vocab
from src.remote import get_prompt

log = get_logger("riski.kg.statements")

DEFAULT_MODEL = "granite4.2:8b"
MAX_TEXT_CHARS = 12000
MODIFY_RATIO = 0.75

REQUEST_FIELDS = [
    "topic",
    "request_type",
    "meeting_date",
    "document_id",
    "file_names",
    "author",
    "intended_impact",
    "audience",
    "action_actor",
    "requested_action",
    "start_date",
    "end_date",
    "expected_benefit",
    "involved_cost",
    "source_refs",
]
RESPONSE_FIELDS = [
    "response_type",
    "result",
    "planned_action",
    "action_executor",
    "expected_cost",
    "start_date",
    "end_date",
    "request_modifications",
    "dependencies_constraints",
    "source_refs",
]

# change: centralize-llm-instruction-prompts — the request/response
# extraction instruction texts moved to config/instruction_prompts.json
# (ids: kg-statement-request / kg-statement-response); the {fields}
# placeholder is formatted at the call site so vocab changes stay in code.


def _fields(row_json: Any) -> dict:
    """Statement fields from a store row: pg JSONB rows deserialize to
    dicts directly, backfill/legacy rows carry strings."""
    if isinstance(row_json, dict):
        return row_json
    return json.loads(row_json)


def texts_for_role(conn: Any, doc_keys: list[str], n_docs: int = 4) -> tuple[str, list[str]]:
    """Head text of the pair's documents for one role; returns (text, doc ids)."""
    import re

    from sqlalchemy import text as _t

    texts, ids = [], []
    for dk in doc_keys[:n_docs]:
        rows = conn.execute(
            _t(
                """
                SELECT fc.text, f."oparlId", f.filename
                FROM "File_chunks" fc
                JOIN "File" f ON f.sid = fc."file_sid"
                WHERE f."oparlKey" = :dk
                ORDER BY fc.chunk_index LIMIT 8
                """
            ),
            {"dk": dk},
        ).fetchall()
        if rows:
            body = "".join((r[0] or "") for r in rows)[:MAX_TEXT_CHARS]
            texts.append(f"[Dok {rows[0][1]} {rows[0][2]}]\n{body}")
            ids.append(rows[0][1])
        else:
            teaser = conn.execute(
                _t('SELECT COALESCE(teaser, \'\') FROM "File" WHERE "oparlKey" = :k'),
                {"k": dk},
            ).scalar()
            if teaser:
                texts.append(teaser[:2000])
    return "\n\n".join(texts), ids



# ---------------------------------------------------------------------------
# grounding-facts alignment (change: adopt-rismdl-tag-schema)
# ---------------------------------------------------------------------------
# rismdl's Grounding.facts contract: ONE facts JSONB per document, keys
# limited to the closed 15-key grounding-keys vocabulary, confidence
# inside facts.provenance. The two kg stage bags fold per rismdl's
# KG_FIELD_TO_KEY mapping (requested_action+planned_action -> action,
# involved_cost+expected_cost -> cost, ...). request_type stays out (it
# is the doctype). Values that exist are kept; empties never invent facts.

_GROUNDING_FOLDS: list[tuple[str, tuple[str, ...]]] = [
    ("topic", ("topic",)),
    ("audience", ("audience",)),
    ("author", ("author",)),
    ("action", ("requested_action", "planned_action")),
    ("outcome", ("response_type", "result", "outcome_db")),
    ("actor", ("action_actor", "action_executor")),
    ("cost", ("involved_cost", "expected_cost")),
    ("impact", ("expected_benefit", "intended_impact")),
    ("constraints", ("request_modifications", "dependencies_constraints")),
    ("start_date", ("start_date",)),
    ("end_date", ("end_date",)),
    ("meeting_date", ("meeting_date",)),
]

_GROUNDING_LIST_FOLDS = [
    ("source_refs", ("source_refs",)),
    ("related_documents", ("document_id", "file_names")),
]


def grounding_facts_from_stages(request_clean: dict | None,
                                response_clean: dict | None,
                                *,
                                confidence: float = 0.0,
                                model: str | None = None,
                                provider: str | None = None) -> dict:
    """Fold the request/response stage bags into rismdl grounding facts
    (15-key vocabulary, validated — invented keys dropped with a log
    NOTICE, matching ``validate_grounding_facts`` semantics). *model*/
    *provider* stamp the run that produced the statements (change:
    nemotron-import D4) so tuning variants stay distinguishable."""
    from src.schema import validate_grounding_facts
    import datetime as _dt

    bags = [b for b in (request_clean, response_clean) if b]
    facts: dict = {}
    for key, fields in _GROUNDING_FOLDS:
        values = [str(b.get(f, "") or "") for b in bags for f in fields]
        values = [v.strip() for v in values if v and v.strip()]
        if values:
            facts[key] = " | ".join(dict.fromkeys(values))
    for key, fields in _GROUNDING_LIST_FOLDS:
        items: list = []
        for b in bags:
            for f in fields:
                value = b.get(f)
                if isinstance(value, list):
                    items.extend(str(v) for v in value if v)
                elif value:
                    for chunk in str(value).replace("|", ",").split(","):
                        if chunk.strip():
                            items.append(chunk.strip())
        if items:
            facts[key] = list(dict.fromkeys(items))
    facts["provenance"] = {
        "stage": "kg-statements",
        "method": "kg-grounding-fold-v1",
        "confidence": round(confidence, 3),
        "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
    }
    if model:
        facts["provenance"]["model"] = str(model)
    if provider:
        facts["provenance"]["provider"] = str(provider)
    return validate_grounding_facts(facts, strict=False)


class StatementExtractor:
    def __init__(self, remote: KgRemote, model: str = DEFAULT_MODEL):
        self.remote = remote
        self.model = model

    # ------------------------------------------------------------------
    def extract(self, stage: str, body: str, extra: str = "") -> dict:
        fields = ", ".join('"' + f + '"' for f in (REQUEST_FIELDS if stage == "request" else RESPONSE_FIELDS))
        # instruction part from the shared prompt registry
        # (change: centralize-llm-instruction-prompts)
        if stage == "request":
            prompt_id, call_id = "kg-statement-request", "kgStatements.extract.1"
        else:
            prompt_id, call_id = "kg-statement-response", "kgStatements.extract.2"
        prompt = get_prompt(prompt_id).format(fields=fields)
        if extra:
            prompt += f"\n{extra}"
        return self.remote.chat_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": body or "<kein Text>"},
            ],
            model=self.model,
            prompt_id=prompt_id,
            call_id=call_id,
        )

    # ------------------------------------------------------------------
    def sanitize(self, stage: str, out: dict, meta: dict) -> dict:
        """Keep only declared fields, fill meta-owned fields, drop junk."""
        fields = REQUEST_FIELDS if stage == "request" else RESPONSE_FIELDS
        clean = {f: str(out.get(f, "") or "") for f in fields if f != "source_refs"}
        refs = out.get("source_refs")
        clean["source_refs"] = refs if isinstance(refs, list) else []
        for key, value in meta.items():
            clean[key] = value
        return clean


def _pair_confidence(pair: Any) -> float:
    """Pair confidence with sqlite3.Row-safe access (fix, nemotron-import:
    ``Row.get`` does not exist — the AttributeError swallowed by the
    emission handler silently voided grounding emission on live runs)."""
    try:
        value = pair["confidence"]
    except (KeyError, IndexError):
        return 0.0
    return float(value) if value is not None else 0.0


def grounding_backfill(store: KgStore) -> dict:
    """Emit grounding-stage rows for pairs with stored statements but no
    grounding row (``--grounding-only``; change: nemotron-import D5).

    Model-free: folds validated bags from the STORED statements, stamps
    provenance with the original run's model (``extraction_meta.model``) or
    ``"backfill"``, and never overwrites an existing grounding row."""
    rows = store.all_statements(["request", "response"])
    have_grounding = store.grounding_pair_keys()
    bags: dict[str, dict] = {}
    orig_model: dict[str, str] = {}
    for r in rows:
        if r["pair_key"] in have_grounding:
            continue
        try:
            bags.setdefault(r["pair_key"], {})[r["stage"]] = _fields(r["fields_json"])
        except (TypeError, ValueError):
            continue  # unparsable statement row: leave to re-extraction
    stats = {"pairs": 0, "emitted": 0, "invalid": 0}
    for pair_key, bag in bags.items():
        meta = {}
        for stage_bag in bag.values():
            meta.update(stage_bag.get("extraction_meta") or {})
        one = dict(meta)
        req = bag.get("request")
        resp = bag.get("response")
        # the fold wants cleaned topic/author etc. with meta-owned values —
        # stored rows already carry them merged; pass them through as-is
        try:
            facts = grounding_facts_from_stages(
                req, resp,
                confidence=0.0,
                model=one.get("model") or "backfill",
                provider=one.get("endpoint") or "backfill",
            )
        except Exception:  # noqa: BLE001 — never poison the run (rare)
            stats["invalid"] += 1
            continue
        store.upsert_statement(
            pair_key, "grounding", None, json.dumps(facts, ensure_ascii=False)
        )
        # materialize the anchored kg_groundings record ONLY where the
        # store implements the pg grounding surface (the retired SQLite
        # store has no grounding table — its backfill stays row-level,
        # matching the pre-cutover semantics)
        if hasattr(store, "grounding_anchor") and (
                not store.has_grounding(pair_key)):  # never overwrite
            try:
                store.upsert_grounding(pair_key, facts)
            except ValueError:
                stats["invalid"] += 1
                continue
        stats["emitted"] += 1
    stats["pairs"] = len(bags)
    return stats


def _extractable_pairs(pairs: list) -> tuple[list, int]:
    """Partition identified pairs into extraction-eligible ones and the
    informative skips (change: kg-grounding-priority D1): pairs whose
    ``request_type`` maps to a known informative class (e.g.
    ``informationsvorlage``) never drive statement extraction. Returns
    ``(eligible_pairs, n_skipped_informative)``; unknown/empty request
    types stay eligible (defensive — extraction as before)."""
    from src.kg.kgVocab import informative_pair_types
    informative = informative_pair_types()
    eligible = [
        p for p in pairs
        if (p["request_type"] or "").strip().lower() not in informative
    ]
    return eligible, len(pairs) - len(eligible)


def modification_links(store: KgStore) -> int:
    """Link modification pairs to their original request pair (D11).

    Title similarity uses the Paper names from PostgreSQL (attachment
    names are boilerplate like "Änderungs-/Ergänzungsantrag" and would
    match everything at ratio 1.0).
    """
    from sqlalchemy import text as _t

    from src.db import get_engine

    conn = get_engine(readonly=True).connect()
    names: dict[str, str] = {}
    for row in conn.execute(_t('SELECT "oparlId", name FROM "Paper"')):
        names[row[0]] = row[1] or ""
    conn.close()

    mods = store.query(
        """
        SELECT paper_oparl || '|' || meeting_oparl AS pair_key,
               paper_oparl AS paper_key, session_date::text AS meeting_date
        FROM kg_pairs WHERE request_type = 'aenderungsantrag'
        """)
    cands = store.query(
        """
        SELECT paper_oparl || '|' || meeting_oparl AS pair_key,
               paper_oparl AS paper_key, session_date::text AS meeting_date
        FROM kg_pairs
        WHERE request_type IN ('antrag', 'anfrage', 'beschlussvorlage')
        """)

    import difflib

    def _year(md: str | None) -> int | None:
        try:
            return int(md.split("-")[0])
        except (ValueError, AttributeError, IndexError):
            return None

    links = 0
    for mod in mods:
        mod_title = names.get(mod["paper_key"], "")
        if not mod_title:
            continue
        mod_year = _year(mod["meeting_date"])
        best_key, best_ratio = None, 0.0
        for cand in cands:
            cand_title = names.get(cand["paper_key"], "")
            if not cand_title or cand["pair_key"] == mod["pair_key"]:
                continue
            # prefer temporally close originals (± 1 year): only run the
            # expensive difflib when the years are plausibly adjacent —
            # a modification request always follows its original closely
            cy = _year(cand["meeting_date"])
            if mod_year is not None and cy is not None and abs(cy - mod_year) > 1:
                continue
            ratio = difflib.SequenceMatcher(
                None, mod_title.lower(), cand_title.lower()
            ).ratio()
            if mod_year is not None and cy is not None and abs(cy - mod_year) <= 1:
                ratio = min(1.0, ratio + 0.1)
            if ratio > best_ratio:
                best_key, best_ratio = cand["pair_key"], ratio
        if best_key and best_ratio >= MODIFY_RATIO:
            store.upsert_statement(
                mod["pair_key"],
                "link",
                None,
                json.dumps(
                    {"modifies": best_key, "title_ratio": round(best_ratio, 3),
                     "title": mod_title},
                    ensure_ascii=False,
                ),
            )
            links += 1
    return links


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", default=None,
                        help="deprecated: store is the PostgreSQL kg layer "
                             "(path argument ignored)")
    parser.add_argument(
        "--model", default=None,
        help="language model override; None = endpoint default "
        "(olc: OLC_SUMMARY_MDL, ollama: granite4.2:8b)")
    parser.add_argument("--endpoint", default="ollama")
    parser.add_argument("--limit", type=int, default=0, help="at most N pairs")
    parser.add_argument("--skip-request", action="store_true")
    parser.add_argument("--skip-response", action="store_true")
    parser.add_argument(
        "--crosscheck", action="store_true", default=True,
        help="verify each pair's statements right after extraction "
        "(d3:2b SystemOne verdict; user decision 2026-11-18)")
    parser.add_argument(
        "--no-crosscheck", dest="crosscheck", action="store_false",
        help="skip the inline verdict (rarely wanted)")
    parser.add_argument(
        "--crosscheck-verdict-model", default=None,
        help="language-model fallback for the verdict (default d3:2b "
        "local SystemOne)")
    parser.add_argument(
        "--commit-every", type=int, default=5,
        help="checkpoint every N pairs (each write already commits; the "
        "long bulk run must survive interruption without repeating work)",
    )
    parser.add_argument(
        "--grounding-only", action="store_true",
        help="model-free backfill: fold grounding-stage rows for pairs with "
        "stored statements but no grounding row; never overwrites "
        "existing rows (change: nemotron-import)",
    )
    args = parser.parse_args()

    engine = get_engine(readonly=True)
    conn = engine.connect()
    store = KgStore()  # PostgreSQL kg layer (path argument inert)
    vocab = load_vocab()

    if args.grounding_only:
        # model-free mode: runs before any endpoint wiring (no remote call)
        ticker = StatusTicker()
        ticker.section("grounding backfill")
        stats = grounding_backfill(store)
        store.commit()
        ticker.tick(f"backfill done: {stats}", force=True)
        conn.close()
        store.close()
        return 0

    remote = KgRemote(args.endpoint)
    remote.available_models()  # accessibility check
    if args.model and args.model not in remote.available_models():
        log.warning(
            "model %s not offered by endpoint %s — using endpoint default",
            args.model, args.endpoint,
        )
        args.model = None
    # resolved model for provenance announcements (change: nemotron-import):
    # on config-driven cloud endpoints the model comes from the endpoint
    # itself (extract_defaults.yaml), never invented
    model_used = args.model or getattr(remote, "_chat_model", None) or args.endpoint
    log.info("extraction backend: endpoint=%s model=%s", args.endpoint, model_used)

    extractor = StatementExtractor(remote, args.model)
    # verdict route: the inline cross-check needs the SystemOne decision
    # protocol. The client is built from the config block that supplies
    # the SYSONE_* pins — for the production chain that is the block
    # named "olc" in kgRemote's CLOUD_CONFIG_ATTRS (owner clarification
    # 2027-01-02: the log line naming "olc" was misleading — the ACTUAL
    # verdicts ride greenpt metis via private.py's SYSONE_URL/SYSONE_MDL;
    # the ollama.com chat route is NOT used for verdicts).
    crosscheck_remote = remote
    if args.endpoint == "deepinfra":
        crosscheck_remote = KgRemote("decision")   # exact block name; 'olc' is the deprecated alias
        log.info(
            "crosscheck verdicts: SystemOne decision model=%s @ %s "
            "(private.py SYSONE_MDL/SYSONE_URL)",
            getattr(crosscheck_remote, "_sysone_model", None),
            getattr(crosscheck_remote, "_sysone_url", None))
    modification_links(store)

    ticker = StatusTicker()
    ticker.section("statements")
    pairs, n_informative = _extractable_pairs(store.pairs_by_status("identified"))
    # change: kg-grounding-priority — informative pairs never drive
    # statement extraction (D1): the request paper is an informative
    # template (no authoritative decision facts, often 300+ pages). The
    # pair and its documents stay listed; no facts are harvested from it.
    # response-bearing pairs first (they carry the decision evidence);
    # the rest follows — both groups preserve store order otherwise
    with_response, without_response = [], []
    with_resp_ids = {
        int(r["pair_id"]) for r in store.query(
            "SELECT DISTINCT pair_id FROM kg_pair_documents WHERE role = 'response'")
    }
    for pair in pairs:
        (with_response if int(pair["pair_id"]) in with_resp_ids
         else without_response).append(pair)
    pairs = with_response + without_response
    ticker.tick(
        f"queue: {len(with_response)} pairs with response docs, "
        f"{len(without_response)} without, {n_informative} informative skipped",
        force=True,
    )
    stats = {
        "pairs": 0, "request_ok": 0, "response_ok": 0, "errors": 0,
        "crosscheck_passed": 0, "crosscheck_failed": 0, "crosscheck_errors": 0,
        "skipped_informative": 0,
    }
    stats["skipped_informative"] = n_informative
    for pair in pairs:
        if args.limit and stats["pairs"] >= args.limit:
            break
        stats["pairs"] += 1
        ticker.tick(
            f"pairs={stats['pairs']} request={stats['request_ok']} "
            f"response={stats['response_ok']} errors={stats['errors']}"
        )
        docs = store.documents_for_pair(pair["pair_key"])
        role_keys = {
            r: [d["doc_key"] for d in docs if d["role"] == r]
            for r in ("request", "modification", "response")
        }
        author_row = store.query_one(
            "SELECT fields_json FROM kg_statements WHERE pair_id = :pid "
            "AND stage = 'author'", {"pid": pair["pair_id"]})
        author = _fields(author_row["fields_json"]).get("author", "") \
            if author_row else ""

        # ---- request stage ------------------------------------------
        _req_clean: dict | None = None
        _resp_clean: dict | None = None
        if not args.skip_request:
            req_docs = role_keys["request"] + role_keys["modification"]
            body, ids = texts_for_role(conn, req_docs)
            # metadata comes from the DB, never from the model
            filenames = [
                d["filename"] for d in docs if d["role"] in ("request", "modification") and d["filename"]
            ]
            meta = {
                "meeting_date": pair["meeting_date"] or "",
                "author": author,
                "request_type": pair["request_type"] or "",
                "document_id": "|".join(ids),
                "file_names": ", ".join(filenames),
                "extraction_meta": {"model": model_used, "endpoint": args.endpoint},
            }
            try:
                out = extractor.extract("request", body)
                clean = extractor.sanitize("request", out, meta)
                for owned in ("meeting_date", "author", "request_type", "document_id", "file_names"):
                    clean[owned] = meta[owned]  # DB values always win
                _req_clean = clean
                store.upsert_statement(
                    pair["pair_key"], "request", None, json.dumps(clean, ensure_ascii=False)
                )
                stats["request_ok"] += 1
            except Exception as exc:  # noqa: BLE001
                stats["errors"] += 1
                log.warning("request extraction failed for %s: %s", pair["pair_key"], exc)

        # ---- response stage -----------------------------------------
        if not args.skip_response:
            cand_ids = role_keys["response"]
            if cand_ids:
                body, ids = texts_for_role(conn, cand_ids)
                epilogue = (
                    f"Vorbekannt aus der Datenbank: Ergebnis='{pair['outcome']}', "
                    f"Beschluss der Sitzung vom {pair['meeting_date']}."
                )
                try:
                    out = extractor.extract("response", body, epilogue)
                    clean = extractor.sanitize(
                        "response",
                        out,
                        {
                            "meeting_date": pair["meeting_date"] or "",
                            "outcome_db": pair["outcome"] or "",
                            "document_id": "|".join(cand_ids[:4]),
                            "extraction_meta": {"model": model_used, "endpoint": args.endpoint},
                        },
                    )
                    clean["meeting_date"] = pair["meeting_date"] or ""
                    _resp_clean = clean
                    store.upsert_statement(
                        pair["pair_key"], "response", None, json.dumps(clean, ensure_ascii=False)
                    )
                    stats["response_ok"] += 1
                except Exception as exc:  # noqa: BLE001
                    stats["errors"] += 1
                    log.warning("response extraction failed for %s: %s", pair["pair_key"], exc)

        # ---- grounding-facts emission (change: adopt-rismdl-tag-schema)
        # one validated facts row per pair (rismdl Grounding.facts contract)
        if _req_clean is not None or _resp_clean is not None:
            try:
                facts = grounding_facts_from_stages(
                    _req_clean,
                    _resp_clean,
                    confidence=_pair_confidence(pair),
                    model=model_used,
                    provider=args.endpoint,
                )
                store.upsert_statement(
                    pair["pair_key"], "grounding", None,
                    json.dumps(facts, ensure_ascii=False),
                )
                store.upsert_grounding(pair["pair_key"], facts)
                stats["grounding_emitted"] = stats.get("grounding_emitted", 0) + 1
            except Exception as exc:  # noqa: BLE001
                stats["grounding_errors"] = stats.get("grounding_errors", 0) + 1
                log.warning("grounding facts failed for %s: %s", pair["pair_key"], exc)

        # ---- inline cross-check (design D12; user 2026-11-18: verify
        # every pair as we go, don't defer the verdicts) --------------
        if args.crosscheck:
            from src.kg.kgCrossCheck import check_pair

            try:
                record = check_pair(
                    crosscheck_remote, conn, store, pair["pair_key"],
                    verdict_model=args.crosscheck_verdict_model,
                )
                if record.get("verdict") == "failed":
                    stats["crosscheck_failed"] += 1
                elif record.get("verdict") == "passed":
                    stats["crosscheck_passed"] += 1
            except Exception as exc:  # noqa: BLE001
                stats["crosscheck_errors"] += 1
                log.warning("crosscheck failed for %s: %s", pair["pair_key"], exc)

        store.set_pair_status(pair["pair_key"], "statements")
        if args.commit_every and stats["pairs"] % args.commit_every == 0:
            store.commit()  # checkpoint: resume later without repeating

    store.commit()
    ticker.tick(f"done: {stats}", force=True)
    conn.close()
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
