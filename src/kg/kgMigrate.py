"""Migrate the kg SQLite prototype store into `riski_agentic` (PostgreSQL).

Implements change `kg-postgres-integration`:

* DDL phase      — `kg_*` tables (review-corrected, docs/kg-migration-
                   postgres-proposal.md §2) + `kg_ingestion_runs` cursor +
                   the partial unique index on `File_tags_assoc`
                   + `*_tags_assoc.updated` freshness column
* import phases  — rows read from the SQLite store, resolved to sids via
                   LEFT JOINs (design D1 — declarative resolution), all
                   writes idempotent upserts
* verification   — per-table row-count gate (mismatch aborts in apply
                   mode), per-stage cursor bookkeeping

Dry run is the default: `--apply` performs the writes. Sid-resolution
misses are listed by class (empty doc_key, deleted sources, unknown
oparl ids).

Change `kg-tuning-import`: the tag phase is an explicit, gated import
of the staging tag rows into the unified assignment store (registry
pair validation is the authority; the SQLite ``qualifiers`` FK gate is
extraction-time sanity only). The former ``kg_tags``/``kg_qualifiers``/
``kg_doc_qualifiers`` mirrors are retired (schema ``tag_retired``) and
are neither created nor written; a grounding phase materializes the
validated per-pair grounding facts as ``kg_groundings`` records.

Usage::

    python -m src.kg.kgMigrate                        # dry run
    python -m src.kg.kgMigrate --apply                # execute
    python -m src.kg.kgMigrate --store results/kg_statements.sqlite
    python -m src.kg.kgMigrate --apply --skip-tags    # statements pass only
    python -m src.kg.kgMigrate --apply --skip-grounding

Change `kg-store-postgres-cutover`: the migrator is the LEGACY BACKFILL
tool for the retired SQLite store (the active kg stages write the pg
kg layer directly — the role model is one-off). The full-fidelity
backfill mode `--import-sqlite` imports the store as the source of
truth (import, never regenerate): real `pairs.status` + `pre_stage`,
statements incl. doc-level rows resolved to `file_sid` (pair-level
keeps NULL), verify_note overwrite semantics, file_meta/links refresh,
tag + grounding phases included, and the cutover gates — per-table
row counts, status distributions, and the frozen golden sample
(`results/kg_backfill_golden_sample.json`, ~10 statement-bearing pairs
selected deterministically BEFORE the apply and compared field by
field afterwards (JSON canonical, NULL-aware doc keys)). Run with the
chain idle; runbook: `docs/kgMigrateKnit.md`.

    python -m src.kg.kgMigrate --import-sqlite             # freeze + plan
    python -m src.kg.kgMigrate --import-sqlite --apply     # backfill + gates
"""

from __future__ import annotations

try:  # script-mode import bootstrap
    import _bootstrap  # noqa: F401
except ImportError:
    pass

import argparse
import datetime
import json
import os
import sys
from typing import Any

from sqlalchemy import text

from src.db import get_engine, get_logger
from src.kg.kgStore import SqliteStore, ensure_ddl as _kg_store_ddl
from src.kg.kgStatus import StatusTicker

log = get_logger("riski.kg.migrate")

DEFAULT_STORE = "results/kg_statements.sqlite"

# DDL single source (change kg-store-postgres-cutover): the kg_* DDL
# + kg_signal_priority function live in kgStore (the stage store
# self-provisions them); kgMigrate delegates.


def ensure_ddl(engine: Any) -> None:
    """Idempotent DDL phase (single source: src.kg.kgStore.ensure_ddl)."""
    _kg_store_ddl(engine)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", default=DEFAULT_STORE)
    parser.add_argument("--apply", action="store_true", help="execute writes")
    parser.add_argument("--skip-tags", action="store_true")
    parser.add_argument("--skip-grounding", action="store_true")
    parser.add_argument("--skip-statements", action="store_true")
    parser.add_argument("--source-only", action="store_true", help="read phase only")
    parser.add_argument(
        "--import-sqlite", action="store_true",
        help="legacy full-fidelity backfill (change kg-store-postgres-"
             "cutover): import the retired SQLite store as source of truth "
             "(real status/pre_stage, doc-level statements, verify_note "
             "overwrite) with the cutover gates (counts, status "
             "distributions, golden sample)")
    parser.add_argument(
        "--golden-manifest", default=GOLDEN_DEFAULT_PATH,
        help="path of the frozen golden-sample manifest "
             f"(default {GOLDEN_DEFAULT_PATH})")
    parser.add_argument(
        "--golden-sample-size", type=int, default=10,
        help="golden sample size (statement-bearing pairs; default 10)")
    args = parser.parse_args()

    engine = get_engine()  # RW for DDL/apply; reads go through a RO session
    pg = engine.connect()
    store = SqliteStore(args.store)  # legacy source reader (change kg-store-postgres-cutover)
    ticker = StatusTicker()
    ticker.section("migrate")

    ticker.tick("DDL phase (ensure kg_* tables)...", force=True)
    ensure_ddl(engine)
    counts = {"planned": {}, "writes": {}, "errors": 0}
    store.ensure_pre_stage()  # legacy stores carry the additive columns

    if args.import_sqlite:
        # cutover backfill: SQLite source of truth → pg kg layer with the
        # full-fidelity import + gates (no separate source-pair flow)
        run_import_sqlite(pg, engine, store, args, ticker, counts)
        pg.close()
        store.close()
        return 0

    # ------------- source read + resolution stats (task 1.2) -----------
    ro = get_engine(readonly=True).connect()
    # deleted flags exist only where OParl delivered a deleted column
    # (verified live: Paper/Consultation/File yes, Meeting no)
    existing_cols: dict[str, set[str]] = {}
    with get_engine(readonly=True).connect() as ro:
        for tbl in ("Paper", "Meeting", "File"):
            existing_cols[tbl] = {
                r[0]
                for r in ro.execute(
                    text("SELECT column_name FROM information_schema.columns "
                         "WHERE table_name = :t"), {"t": tbl}
                )
            }
    P_DELETED = "p.deleted AS paper_deleted" if "deleted" in existing_cols["Paper"] else "NULL::boolean AS paper_deleted"
    M_DELETED = "m.deleted AS meeting_deleted" if "deleted" in existing_cols["Meeting"] else "NULL::boolean AS meeting_deleted"
    resolve_sql = text(
        f"""
        SELECT s.pair_key,
               p.sid  AS paper_sid,
               {P_DELETED},
               m.sid  AS meeting_sid,
               {M_DELETED}
        FROM source_pairs s
        LEFT JOIN "Paper" p   ON p."oparlId" = s.paper_key
        LEFT JOIN "Meeting" m ON m."oparlId" = s.meeting_key
        """
    )
    # load sqlite pairs into a session-scoped temp table for joining
    pg.execute(text("DROP TABLE IF EXISTS kg_migrate_src_pairs"))
    pg.execute(text("CREATE TEMP TABLE source_pairs (pair_key TEXT PRIMARY KEY, "
                    "paper_key TEXT, meeting_key TEXT, session_date TEXT, "
                    "request_type TEXT, outcome TEXT, confidence REAL, "
                    "signal TEXT, pre_stage INT, status TEXT)"))
    src_rows = store.conn.execute(
        "SELECT pair_key, paper_key, meeting_key, meeting_date, request_type, "
        "outcome, confidence, signal, pre_stage, status FROM pairs").fetchall()
    pg.execute(
        text("INSERT INTO source_pairs (pair_key, paper_key, meeting_key, session_date, "
             "request_type, outcome, confidence, signal, pre_stage, status) "
             "VALUES (:pair_key, :paper_key, :meeting_key, :meeting_date, "
             ":request_type, :outcome, :confidence, :signal, :pre_stage, :status)"),
        [dict(r) for r in src_rows],
    )
    pg.commit()
    counts["planned"]["pairs"] = len(src_rows)

    resolution = pg.execute(resolve_sql).fetchall()
    misses = {
        "paper_unresolved": [r.pair_key for r in resolution if r.paper_sid is None],
        "meeting_unresolved": [r.pair_key for r in resolution if r.meeting_sid is None],
        "paper_deleted": [r.pair_key for r in resolution if r.paper_deleted],
        "meeting_deleted": [r.pair_key for r in resolution if r.meeting_deleted],
    }
    counts["resolution_misses"] = {k: len(v) for k, v in misses.items()}
    for k, v in misses.items():
        if v:
            log.warning("resolution misses %s: %d, first: %s", k, len(v), v[:10])
    resolved = [
        r for r in resolution
        if r.paper_sid is not None and r.meeting_sid is not None
        and not (r.paper_deleted or r.meeting_deleted)
    ]
    counts["resolution_ok"] = len(resolved)
    ticker.tick(f"pairs resolved: {len(resolved)}/{len(resolution)}; "
                f"misses: {counts['resolution_misses']}", force=True)

    # cleanup temp table
    pg.execute(text("DROP TABLE IF EXISTS source_pairs"))
    pg.commit()
    ro.close()
    run_apply(pg, store, args, ticker, counts)
    _finish(pg, store, ticker, counts)
    pg.close()
    store.close()
    return 0


def run_apply(pg, store: SqliteStore, args, ticker, counts: dict) -> None:
    """Apply phases 2.1-2.3 + 3.x when --apply. Skips nothing by default; all upserts (idempotent)."""
    versions = {"pv": "bulk-2026-11"}
    if not args.apply:
        # dry-run planned counts, no writes
        for t in ("pairs", "pair_documents", "pair_links", "statements", "crosschecks", "file_tags", "doc_qualifiers"):
            counts["planned"][t] = store.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        counts["planned"]["groundings"] = store.conn.execute(
            "SELECT COUNT(*) FROM statements WHERE stage = 'grounding'").fetchone()[0]
        grounding_detail = grounding_anchor_profile(pg, store)
        counts["planned"]["grounding_anchored"] = grounding_detail["anchored"]
        counts["planned"]["grounding_pair_only"] = grounding_detail["pair_only"]
        counts["planned"]["grounding_pairs_unresolved"] = grounding_detail["pairs_unresolved"]
        # tag phase detail (change kg-tuning-import): distinct staged tag
        # keys and their expected deferrals, reported without writing
        counts["planned"]["tag_keys"] = store.conn.execute(
            "SELECT COUNT(DISTINCT doc_key || '|' || tag) FROM file_tags").fetchone()[0]
        tag_detail = tag_source_profile(pg, store)
        counts["planned"]["tag_unresolved_docs"] = tag_detail["unresolved_docs"]
        counts["planned"]["tag_pair_invalid"] = tag_detail["pair_invalid"]
        ticker.tick(f"planned: {counts['planned']}", force=True)
        return
    import_pairs(pg, store, counts, versions)
    import_statements(pg, store, counts, versions)
    import_crosschecks(pg, store, counts, versions)
    if not args.skip_tags:
        import_tags(pg, store, counts, versions)
        verify_tag_counts(pg, store, counts, ticker)
    if not args.skip_grounding:
        import_groundings(pg, store, counts)
        verify_grounding_counts(pg, store, counts, ticker)
    verify_counts(pg, store, counts, ticker)


def tag_source_profile(pg, store: SqliteStore, item_table: str = "File") -> dict:
    """Distinct staged (doc_key, tag) keys and their deferral classes.

    Read-only helper for the dry-run plan and the tag verification gate:
    counts the stable-key dedup of ``file_tags`` and splits out rows that
    cannot be published (unresolved documents, pair-invalid qualifiers).
    Pairs that validate but carry a grounded qualifier stay publishable —
    the registry validation happens again at write time.
    """
    from src.schema import validate_pair

    profile = {"distinct_keys": 0, "pair_invalid": 0, "unresolved_docs": 0,
               "grounded": 0}
    rows = store.conn.execute(
        """
        SELECT ft.doc_key, ft.tag, ft.qualifier
        FROM file_tags ft
        GROUP BY ft.doc_key, ft.tag, ft.qualifier
        """
    ).fetchall()
    resolved_keys = set()
    doc_keys = set()
    for r in rows:
        if r["qualifier"]:
            try:
                validate_pair(r["tag"], r["qualifier"])
            except ValueError:
                profile["pair_invalid"] += 1
                continue
            profile["grounded"] += 1
        resolved_keys.add((r["doc_key"], r["tag"]))
        doc_keys.add(r["doc_key"])
    profile["distinct_keys"] = len(resolved_keys)
    for k in sorted(doc_keys):
        sid = pg.execute(
            text(f'SELECT sid FROM "{item_table}" WHERE "oparlKey" = :k'), {"k": k}
        ).scalar()
        if sid is None:
            profile["unresolved_docs"] += 1
    return profile


def grounding_anchor_profile(pg, store: SqliteStore) -> dict:
    """Read-only anchor classes of the staged grounding rows for the
    dry-run plan: anchored response/attached documents, pair-only
    anchors (unresolvable document) and pairs absent from kg_pairs."""
    seen: dict[str, str] = {}
    for r in store.conn.execute(
        "SELECT pair_key, doc_key, role FROM pair_documents "
        "ORDER BY pair_key, CASE role WHEN 'response' THEN 0 ELSE 1 END, rowid"
    ).fetchall():
        seen.setdefault(r["pair_key"], r["doc_key"])
    known = set()
    for r in pg.execute(
        text("SELECT paper_oparl || '|' || meeting_oparl FROM kg_pairs")
    ).fetchall():
        known.add(r[0])
    profile = {"anchored": 0, "pair_only": 0, "pairs_unresolved": 0}
    for st in store.conn.execute(
        "SELECT DISTINCT pair_key FROM statements WHERE stage = 'grounding'"
    ).fetchall():
        pair_key = st["pair_key"]
        if pair_key not in known:
            profile["pairs_unresolved"] += 1
            continue
        doc_key = seen.get(pair_key)
        if doc_key is None:
            profile["pair_only"] += 1
            continue
        sid = pg.execute(
            text('SELECT sid FROM "File" WHERE "oparlKey" = :k'), {"k": doc_key}
        ).scalar()
        if sid is None:
            profile["pair_only"] += 1
        else:
            profile["anchored"] += 1
    return profile


def import_pairs(pg, store: SqliteStore, counts: dict, versions: dict) -> None:
    """Task 2.1: kg_pairs + kg_pair_documents + kg_pair_links.

    Restarted-session-safe: rows upsert on pair identity; the Signal
    priority merge (design D2) enforces the outcome upgrade rule.
    """
    # load sqlite pairs into a temp table for the join
    pg.execute(text("DROP TABLE IF EXISTS kg_migrate_src_pairs CASCADE"))
    pg.execute(text(
        "CREATE TEMP TABLE source_pairs (pair_key TEXT PRIMARY KEY, paper_key TEXT, "
        "meeting_key TEXT, session_date TEXT, request_type TEXT, outcome TEXT, "
        "confidence REAL, signal TEXT, pre_stage INT, status TEXT)"))
    rows = store.conn.execute(
        "SELECT pair_key, paper_key, meeting_key, meeting_date, request_type, "
        "outcome, confidence, signal, pre_stage, status FROM pairs").fetchall()
    pg.execute(
        text("INSERT INTO source_pairs VALUES (:pair_key, :paper_key, :meeting_key, "
             ":meeting_date, :request_type, :outcome, :confidence, :signal, :pre_stage, :status)"),
        [dict(r) for r in rows])
    pg.execute(text("DROP TABLE IF EXISTS kg_migrate_src_pairs CASCADE"))

    upsert_pairs = text(
        """
        INSERT INTO kg_pairs (paper_sid, meeting_sid, paper_oparl, meeting_oparl,
                              session_date, request_type, outcome,
                              outcome_confidence, outcome_signal,
                              pre_stage, status, pipeline_version)
        SELECT p.sid, m.sid, s.paper_key, s.meeting_key, NULLIF(s.session_date,'')::date,
               s.request_type, s.outcome, s.confidence, s.signal,
               COALESCE(s.pre_stage, 0) = 1, 'identified'::text, :pv
        FROM source_pairs s
        JOIN "Paper" p      ON p."oparlId" = s.paper_key
        JOIN "Meeting" m    ON m."oparlId" = s.meeting_key
        WHERE p.sid IS NOT NULL AND m.sid IS NOT NULL
        ON CONFLICT (paper_sid, meeting_sid) DO UPDATE SET
            outcome = CASE WHEN kg_signal_priority(COALESCE(EXCLUDED.outcome_signal, '')) >=
                                kg_signal_priority(COALESCE(kg_pairs.outcome_signal, ''))
                           THEN EXCLUDED.outcome ELSE kg_pairs.outcome END,
            outcome_confidence = EXCLUDED.outcome_confidence,
            outcome_signal     = EXCLUDED.outcome_signal,
            pre_stage          = EXCLUDED.pre_stage,
            updated_at         = now()
        """)
    pg.execute(upsert_pairs, {"pv": versions["pv"]})
    pg.commit()

    # pair_documents
    docs = store.conn.execute(
        "SELECT pd.pair_key, pd.doc_key, pd.role, pd.verify_note FROM pair_documents pd"
    ).fetchall()
    upsert_docs = text(
        """
        INSERT INTO kg_pair_documents (pair_id, file_sid, role, verify_note)
        SELECT kp.pair_id, f.sid, pd.role, pd.verify_note
        FROM (VALUES :batch) AS pd(pair_key, doc_key, role, verify_note)
        JOIN kg_pairs kp ON kp.pipeline düşünce_version = :pv AND kp.paper_oparl || '|' || kp.meeting_oparl = pd.pair_key
        JOIN "File" f ON f."oparlKey" = pd.doc_key
        ON CONFLICT (pair_id, file_sid, role) DO UPDATE SET
            verify_note = COALESCE(EXCLUDED.verify_note, kg_pair_documents.verify_note)
        """)
    # simpler robust loop: map sqlite pair_key → pair_id in python
    id_map = {
        r[0]: r[1]
        for r in pg.execute(text("SELECT paper_oparl || '|' || meeting_oparl, pair_id FROM kg_pairs"))
    }
    doc_rows = []
    for d in docs:
        pid = id_map.get(d["pair_key"])
        if pid is None:
            continue
        fsid = pg.execute(
            text('SELECT sid FROM "File" WHERE "oparlKey" = :k'), {"k": d["doc_key"]}
        ).scalar()
        if fsid is None:
            counts.setdefault("doc_sid_misses", []).append(d["doc_key"])
            continue
        doc_rows.append({"pid": pid, "fsid": fsid, "role": d["role"],
                         "note": d["verify_note"]})
    pg.execute(text(
        """
        INSERT INTO kg_pair_documents (pair_id, file_sid, role, verify_note)
        VALUES (:pid, :fsid, :role, :note)
        ON CONFLICT (pair_id, file_sid, role) DO UPDATE SET
            verify_note = COALESCE(EXCLUDED.verify_note, kg_pair_documents.verify_note)
        """), doc_rows)
    counts["writes"]["kg_pair_documents"] = len(doc_rows)

    # pair_links
    links = store.conn.execute(
        "SELECT prev_pair_key, next_pair_key, relation FROM pair_links").fetchall()
    link_rows = []
    for l in links:
        prev_pid = id_map.get(l["prev_pair_key"])
        next_pid = id_map.get(l["next_pair_key"])
        if prev_pid and next_pid:
            link_rows.append({"p": prev_pid, "n": next_pid, "rel": l["relation"]})
    pg.execute(text(
        """
        INSERT INTO kg_pair_links (prev_pair_id, next_pair_id, relation)
        VALUES (:p, :n, :rel)
        ON CONFLICT (prev_pair_id, next_pair_id) DO NOTHING
        """), link_rows)
    counts["writes"]["kg_pair_links"] = len(link_rows)

    # ---- statements (task 2.2) -----------------------------------
    id_map = {
        r[0]: r[1]
        for r in pg.execute(text("SELECT paper_oparl || '|' || meeting_oparl AS pk, pair_id FROM kg_pairs"))
    }
    stmt_rows = []
    rejects = []
    for st in store.conn.execute(
        "SELECT pair_key, stage, fields_json FROM statements"
        " GROUP BY pair_key, stage, COALESCE(doc_key, '')").fetchall():
        pid = id_map.get(st["pair_key"])
        if pid is None:
            continue
        try:
            fields = json.loads(st["fields_json"])
        except json.JSONDecodeError as exc:
            rejects.append((st["pair_key"], st["stage"], str(exc)))
            continue
        stmt_rows.append({"pid": pid, "stage": st["stage"],
                          "fields": json.dumps(fields, ensure_ascii=False)})
    for chunk in [stmt_rows[i:i+500] for i in range(0, len(stmt_rows), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_statements (pair_id, stage, fields_json)
            VALUES (:pid, :stage, CAST(:fields AS jsonb))
            ON CONFLICT (pair_id, stage, COALESCE(doc_sid, 0)) DO UPDATE SET
                fields_json = EXCLUDED.fields_json,
                updated_at  = now()
            """), chunk)
    counts["writes"]["kg_statements"] = len(stmt_rows)
    pg.commit()
    if rejects:
        counts["stmt_rejects"] = rejects[:20]
        log.warning("statement json rejects: %d (first %s)", len(rejects), rejects[:5])

    # ---- crosschecks ----------------------------------------------
    cc_rows = [{"pid": id_map[row["pair_key"]], "verdict": row["verdict"],
                "reason": row["reason"]}
               for row in store.conn.execute("SELECT pair_key, verdict, reason FROM crosschecks")
               if row["pair_key"] in id_map]
    for chunk in [cc_rows[i:i+500] for i in range(0, len(cc_rows), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_crosschecks (pair_id, verdict, reason)
            VALUES (:pid, :verdict, :reason)
            ON CONFLICT (pair_id) DO UPDATE SET
                verdict = EXCLUDED.verdict, reason = EXCLUDED.reason,
                updated_at = now()
            """), chunk)
    counts["writes"]["kg_crosschecks"] = len(cc_rows)



def _pair_id_map(pg) -> dict:
    return {
        r[0]: r[1]
        for r in pg.execute(text("SELECT paper_oparl || '|' || meeting_oparl AS pk, pair_id FROM kg_pairs"))
    }


def _refresh_pair_delta(pg, store: SqliteStore, counts: dict) -> None:
    """Pairs added to SQLite after the main resolution snapshot get their
    kg_pairs row here (the live bulk keeps appending while we migrate)."""
    id_map = _pair_id_map(pg)
    missing = [
        dict(r) for r in store.conn.execute(
            "SELECT pair_key, paper_key, meeting_key, meeting_date, request_type, "
            "outcome, confidence, signal, pre_stage, status FROM pairs")
        if r["pair_key"] not in id_map
    ]
    if not missing:
        return 0
    pg.execute(text("DROP TABLE IF EXISTS kg_migrate_src_pairs CASCADE"))
    pg.execute(text(
        "CREATE TEMP TABLE source_pairs (pair_key TEXT PRIMARY KEY, paper_key TEXT, "
        "meeting_key TEXT, session_date TEXT, request_type TEXT, outcome TEXT, "
        "confidence REAL, signal TEXT, pre_stage INT, status TEXT)"))
    pg.execute(text(
        "INSERT INTO source_pairs VALUES (:pair_key, :paper_key, :meeting_key, "
        ":meeting_date, :request_type, :outcome, :confidence, :signal, :pre_stage, :status)"),
        missing)
    pg.execute(text(
        """
        INSERT INTO kg_pairs (paper_sid, meeting_sid, paper_oparl, meeting_oparl,
                              session_date, request_type, outcome,
                              outcome_confidence, outcome_signal,
                              pre_stage, status, pipeline_version)
        SELECT p.sid, m.sid, s.paper_key, s.meeting_key, NULLIF(s.session_date,'')::date,
               s.request_type, s.outcome, s.confidence, s.signal,
               COALESCE(s.pre_stage, 0) = 1, 'identified', :pv
        FROM source_pairs s
        JOIN "Paper" p   ON p."oparlId" = s.paper_key
        JOIN "Meeting" m ON m."oparlId" = s.meeting_key
        WHERE p.sid IS NOT NULL AND m.sid IS NOT NULL
        ON CONFLICT (paper_sid, meeting_sid) DO NOTHING
        """), {"pv": "bulk-2026-11"})
    pg.execute(text("DROP TABLE IF EXISTS kg_migrate_src_pairs CASCADE"))
    n = len([r for r in missing
             if pg.execute(text("SELECT 1 FROM kg_pairs WHERE paper_oparl || '|' || meeting_oparl = :k"),
                           {"k": r["pair_key"]}).scalar()])
    counts["pairs_added_delta"] = n
    pg.commit()
    return n


def import_statements(pg, store: SqliteStore, counts: dict, versions: dict) -> None:
    """Task 2.2: statements as JSONB (strict parse; rejects reported)."""
    _refresh_pair_delta(pg, store, counts)
    id_map = _pair_id_map(pg)
    stmt_rows = []
    rejects = []
    for st in store.conn.execute(
        "SELECT pair_key, stage, fields_json FROM statements"
        " GROUP BY pair_key, stage, COALESCE(doc_key, '')").fetchall():
        pid = id_map.get(st["pair_key"])
        if pid is None:
            continue
        try:
            fields = json.loads(st["fields_json"])
        except json.JSONDecodeError as exc:
            rejects.append((st["pair_key"], st["stage"], str(exc)))
            continue
        stmt_rows.append({"pid": pid, "stage": st["stage"],
                          "fields": json.dumps(fields, ensure_ascii=False)})
    for chunk in [stmt_rows[i:i+500] for i in range(0, len(stmt_rows), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_statements (pair_id, stage, fields_json)
            VALUES (:pid, :stage, CAST(:fields AS jsonb))
            ON CONFLICT (pair_id, stage, COALESCE(doc_sid, 0)) DO UPDATE SET
                fields_json = EXCLUDED.fields_json,
                updated_at  = now()
            """), chunk)
    counts["writes"]["kg_statements"] = len(stmt_rows)
    pg.commit()
    if rejects:
        counts["stmt_rejects"] = rejects[:20]
        log.warning("statement json rejects: %d (first %s)", len(rejects), rejects[:5])


def import_crosschecks(pg, store: SqliteStore, counts: dict, versions: dict) -> None:
    """Task 2.2: round-trip verdicts."""
    _refresh_pair_delta(pg, store, counts)
    id_map = {
        r[0]: r[1]
        for r in pg.execute(text("SELECT paper_oparl || '|' || meeting_oparl AS pk, pair_id FROM kg_pairs"))
    }
    cc_rows = [{"pid": id_map[row["pair_key"]], "verdict": row["verdict"],
                "reason": row["reason"]}
               for row in store.conn.execute("SELECT pair_key, verdict, reason FROM crosschecks")
               if row["pair_key"] in id_map]
    for chunk in [cc_rows[i:i+500] for i in range(0, len(cc_rows), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_crosschecks (pair_id, verdict, reason)
            VALUES (:pid, :verdict, :reason)
            ON CONFLICT (pair_id) DO UPDATE SET
                verdict = EXCLUDED.verdict, reason = EXCLUDED.reason,
                updated_at = now()
            """), chunk)
    counts["writes"]["kg_crosschecks"] = len(cc_rows)
    pg.commit()


def _store_filetags_rows(pg, item_table: str = "File") -> int:
    """Number of unified-store Tag rows under the file-tags scheme for the
    item table (uid prefix scope). Used for the new-rows delta report."""
    from src.update import tagAssignments as TA
    from src.schema import BASE_URI

    return pg.execute(
        text(f"SELECT COUNT(*) FROM {TA.STORE_TABLE} "
             "WHERE reltype = 'Tag' AND scheme_uri = :u AND from_uid LIKE :pfx"),
        {"u": f"{BASE_URI}/file-tags", "pfx": f"{item_table}_%"},
    ).scalar()


def import_tags(pg, store: SqliteStore, counts: dict, versions: dict,
                item_table: str = "File") -> None:
    """Task 2.3 + adopt-rismdl-tag-schema + kg-tuning-import: topic tags
    into the unified assignment store via TagManager (scheme ``file-tags``
    = registry scheme; qualifier grounding validated against the registry
    broader links on write — the registry is the pair authority, the
    SQLite ``qualifiers`` FK gate is extraction-time sanity only).

    Store writes are first-wins on the stable (item, concept, scheme)
    key — with ``refresh=True`` (the cutover backfill: the SQLite store
    is the source of truth) the staged values RE-PUBLISH in place on the
    same row (historical import confidences update to the source's). The
    former kg_* tag mirror writes are retired (mirror tables moved to
    schema ``tag_retired``); only ``kg_file_meta`` (pair/file metadata)
    remains.
    """
    from src.update.pgTagMgr import TagManager

    tm = TagManager(item_table, tags=[t["tag"] for t in store.tags()])
    entries = store.conn.execute(
        """
        SELECT ft.doc_key AS oparl_key, ft.tag, ft.confidence,
               ft.qualifier, ft.provenance
        FROM file_tags ft ORDER BY ft.doc_key
        """
    ).fetchall()
    rows_before = _store_filetags_rows(pg, item_table)
    N = 0
    REJ = 0
    UNRESOLVED = 0
    for e in entries:
        source = e["provenance"] or "sysone"
        # resolve before writing: unresolved documents are not published
        # (digest-uid orphan rows would linger in the global store); the
        # gate reports them separately
        sid = pg.execute(
            text(f'SELECT sid FROM "{item_table}" WHERE "oparlKey" = :k'),
            {"k": e["oparl_key"]}).scalar()
        if sid is None:
            UNRESOLVED += 1
            counts.setdefault("tag_unresolved", []).append(e["oparl_key"])
            continue
        try:
            tm.add_tags(
                e["oparl_key"], [e["tag"]],
                scheme="file-tags",
                source=("llm-kg" if source != "sysone" else "sysone"),
                confidence=e["confidence"],
                qualifier=e["qualifier"],
                store_only=True,
                refresh=True,  # source of truth: re-publish staged values
            )
            N += 1
        except Exception as exc:  # noqa: BLE001
            REJ += 1
            log.warning("tag associate failed for %s: %s",
                        e["oparl_key"], exc)
    rows_after = _store_filetags_rows(pg, item_table)
    counts["writes"]["kg_tags_assoc"] = N
    counts["writes"]["kg_tags_unresolved"] = UNRESOLVED
    counts["writes"]["kg_tags_new_rows"] = rows_after - rows_before
    counts["writes"]["kg_qualifiers_rejected"] = REJ
    pg.commit()

    # per-file meta
    meta_rows = store.conn.execute("SELECT doc_key, chunk_count FROM file_meta").fetchall()
    for m in meta_rows:
        fsid = pg.execute(
            text('SELECT sid FROM "File" WHERE "oparlKey" = :k'), {"k": m["doc_key"]}).scalar()
        if fsid is None:
            continue
        pg.execute(text(
            """
            INSERT INTO kg_file_meta (file_sid, chunk_count) VALUES (:f, :c)
            ON CONFLICT (file_sid) DO UPDATE SET chunk_count = EXCLUDED.chunk_count
            """), {"f": fsid, "c": m["chunk_count"]})


def verify_tag_counts(pg, store: SqliteStore, counts: dict, ticker,
                      item_table: str = "File") -> None:
    """Tag-phase gate (change kg-tuning-import): every publishable staged
    (doc_key, tag) key must exist in the unified assignment store under
    the file-tags scheme. Rejected (pair-invalid) attempts and unresolved
    documents are counted separately and excluded from the expectation;
    a coverage deficit fails verification.
    """
    from src.update import tagAssignments as TA
    from src.schema import BASE_URI

    profile = tag_source_profile(pg, store, item_table)
    rows = store.conn.execute(
        "SELECT ft.doc_key, ft.tag, ft.qualifier FROM file_tags ft "
        "GROUP BY ft.doc_key, ft.tag, ft.qualifier").fetchall()
    from src.schema import validate_pair

    expected_keys = set()
    doc_keys = set()
    for r in rows:
        if r["qualifier"]:
            try:
                validate_pair(r["tag"], r["qualifier"])
            except ValueError:
                continue
        expected_keys.add((r["doc_key"], r["tag"]))
        doc_keys.add(r["doc_key"])
    unresolved_keys = set()
    for k in sorted(doc_keys):
        sid = pg.execute(
            text(f'SELECT sid FROM "{item_table}" WHERE "oparlKey" = :k'), {"k": k}
        ).scalar()
        if sid is None:
            unresolved_keys.add(k)
    expected_keys = {(k, t) for k, t in expected_keys if k not in unresolved_keys}
    have_keys = pg.execute(
        text(
            f"SELECT a.from_oparl_key, l.label FROM {TA.STORE_TABLE} a "
            f"LEFT JOIN {TA.LABELS_TABLE} l ON l.uri = a.concept_uri "
            "WHERE a.reltype = 'Tag' AND a.scheme_uri = :u "
            "AND a.from_uid LIKE :pfx"),
        {"u": f"{BASE_URI}/file-tags", "pfx": f"{item_table}_%"},
    ).fetchall()
    have = len(expected_keys & {(r[0], r[1]) for r in have_keys})
    missing = expected_keys - {(r[0], r[1]) for r in have_keys}
    gate = {
        "source_rows": store.conn.execute("SELECT COUNT(*) FROM file_tags").fetchone()[0],
        "doc_qualifiers_source": store.conn.execute(
            "SELECT COUNT(*) FROM doc_qualifiers").fetchone()[0],
        "expected": len(expected_keys),
        "have": have,
        "missing_total": len(missing),
        "missing_first": sorted(missing)[:20],
        "pair_invalid": profile["pair_invalid"],
        "unresolved_docs": profile["unresolved_docs"],
        "new_rows": counts["writes"].get("kg_tags_new_rows", 0),
    }
    counts["tag_gate"] = gate
    if missing:
        counts["errors"] = counts.get("errors", 0) + 1
        raise RuntimeError(f"tag verification failed (missing store keys): {gate}")
    if ticker is not None:
        ticker.tick(f"tag gate ok: {gate}", force=True)


def import_groundings(pg, store: SqliteStore, counts: dict) -> None:
    """Change kg-tuning-import: materialize the validated per-pair
    grounding facts as ``kg_groundings`` records. One record per pair,
    anchored at the pair's response document (fallback: first attached
    document); when the anchor cannot resolve the record keeps the
    pair-only key. Facts are re-validated against the grounding-keys
    vocabulary (invented keys dropped with a log entry; empty bags are
    not imported and counted as failures).
    """
    from src.schema import validate_grounding_facts

    id_map = _pair_id_map(pg)
    anchors = {}
    for r in store.conn.execute(
        "SELECT pair_key, doc_key, role FROM pair_documents "
        "ORDER BY pair_key, CASE role WHEN 'response' THEN 0 ELSE 1 END, rowid"
    ).fetchall():
        anchors.setdefault(r["pair_key"], r["doc_key"])
    folded: dict[int, str] = {}
    failures = 0
    source_rows = 0
    for st in store.conn.execute(
        "SELECT pair_key, fields_json FROM statements WHERE stage = 'grounding'"
    ).fetchall():
        source_rows += 1
        pid = id_map.get(st["pair_key"])
        if pid is None:
            continue
        try:
            facts = json.loads(st["fields_json"])
        except json.JSONDecodeError as exc:
            failures += 1
            log.warning("grounding facts invalid json for %s: %s", st["pair_key"], exc)
            continue
        facts = validate_grounding_facts(facts, strict=False)
        if not facts:
            failures += 1
            log.warning("grounding facts empty after vocabulary validation: %s",
                        st["pair_key"])
            continue
        fsid = None
        anchor_doc = anchors.get(st["pair_key"])
        if anchor_doc:
            fsid = pg.execute(
                text('SELECT sid FROM "File" WHERE "oparlKey" = :k'), {"k": anchor_doc}
            ).scalar()
        folded[pid] = {"fsid": fsid, "fields": json.dumps(facts, ensure_ascii=False)}
    pair_only = sum(1 for v in folded.values() if v["fsid"] is None)
    row_values = [{"pid": pid, "fsid": v["fsid"], "fields": v["fields"]}
                  for pid, v in folded.items()]
    for chunk in [row_values[i:i+500] for i in range(0, len(row_values), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_groundings (pair_id, file_sid, facts_json)
            VALUES (:pid, :fsid, CAST(:fields AS jsonb))
            ON CONFLICT (pair_id) DO UPDATE SET
                file_sid = EXCLUDED.file_sid,
                facts_json = EXCLUDED.facts_json, updated_at = now()
            """), chunk)
    pg.commit()
    counts["writes"]["kg_groundings"] = len(row_values)
    counts["grounding_failures"] = failures
    counts["grounding_pair_only"] = pair_only
    counts["grounding_expected"] = len(row_values)
    counts["grounding_source_rows"] = source_rows


def verify_grounding_counts(pg, store: SqliteStore, counts: dict, ticker) -> None:
    """Grounding-phase gate: prepared (pair, anchor) records must all be
    imported; a deficit fails verification."""
    expected = counts.get("grounding_expected", 0)
    have = pg.execute(text("SELECT COUNT(*) FROM kg_groundings")).scalar()
    gate = {
        "source_rows": counts.get("grounding_source_rows", 0),
        "expected": expected,
        "have": have,
        "failures": counts.get("grounding_failures", 0),
        "pair_only": counts.get("grounding_pair_only", 0),
    }
    counts["grounding_gate"] = gate
    if have < expected:
        counts["errors"] = counts.get("errors", 0) + 1
        raise RuntimeError(f"grounding verification failed (deficit): {gate}")
    if ticker is not None:
        ticker.tick(f"grounding gate ok: {gate}", force=True)


def verify_counts(pg, store: SqliteStore, counts: dict, ticker) -> None:
    """Task 3.1: row-count gate — coverage of the BASELINE snapshot.

    Concurrency doctrine (spec "incremental ingestion contract"): the
    live bulk keeps appending to SQLite while the migrator runs. The
    gate therefore (a) captures the baseline BEFORE the in-gate delta
    import, (b) imports the delta, (c) asserts PG >= baseline and
    reports the post-baseline residue as 'pick-up-next-cycle' rather
    than failing.
    """
    sqlite_baseline = {
        "kg_statements": store.conn.execute(
            "SELECT COUNT(DISTINCT pair_key || '|' || stage || '|' || "
            "COALESCE(doc_key, '')) FROM statements").fetchone()[0],
        "kg_crosschecks": store.conn.execute(
            "SELECT COUNT(*) FROM crosschecks").fetchone()[0],
    }
    _refresh_pair_delta(pg, store, counts)
    import_statements(pg, store, counts, {})
    import_crosschecks(pg, store, counts, {})
    pg.commit()
    expected = {
        "kg_pairs": store.conn.execute("SELECT COUNT(*) FROM pairs").fetchone()[0],
        "kg_pair_documents": store.conn.execute("SELECT COUNT(*) FROM pair_documents").fetchone()[0],
        "kg_pair_links": store.conn.execute("SELECT COUNT(*) FROM pair_links").fetchone()[0],
        "kg_statements": sqlite_baseline["kg_statements"],
        "kg_crosschecks": sqlite_baseline["kg_crosschecks"],
    }
    have = {
        "kg_statements": pg.execute(text("SELECT COUNT(*) FROM kg_statements")).scalar(),
        "kg_crosschecks": pg.execute(text("SELECT COUNT(*) FROM kg_crosschecks")).scalar(),
        "kg_pairs": pg.execute(text("SELECT COUNT(*) FROM kg_pairs")).scalar(),
        "kg_pair_documents": pg.execute(text("SELECT COUNT(*) FROM kg_pair_documents")).scalar(),
        "kg_pair_links": pg.execute(text("SELECT COUNT(*) FROM kg_pair_links")).scalar(),
    }
    residue = {
        t: {"have": have[t], "baseline": want}
        for t, want in expected.items() if have[t] < want
    }
    counts["verification"] = {"expected": expected, "have": have, "residue": residue}
    if any(v["have"] < v["baseline"] for t, v in residue.items()
           if t in ("kg_statements", "kg_crosschecks")):
        counts["errors"] = counts.get("errors", 0) + 1
        raise RuntimeError(f"verification failed (below baseline): {residue}")
    if residue:
        log.warning("post-baseline residue picked up next apply: %s", residue)
    pg.execute(text(
        """
        INSERT INTO kg_ingestion_runs (stage, last_status, last_count)
        VALUES ('migrate', 'ok', :n)
        ON CONFLICT (stage) DO UPDATE SET
            last_synced_at = now(), last_status = 'ok', last_count = EXCLUDED.last_count
        """), {"n": expected["kg_pairs"]})
    pg.commit()
    ticker.tick(f"verification ok: {expected}", force=True)


def _finish(pg, store, ticker, counts: dict) -> None:
    store.commit()
    ticker.tick(f"done: writes={counts['writes']} resolution={counts['resolution_ok']}"
                f" misses={ {k: v for k, v in counts['resolution_misses'].items() if v} }",
                force=True)


# =============================================================================
# Legacy backfill (--import-sqlite) — change kg-store-postgres-cutover
#
# The retired SQLite store is the SOURCE OF TRUTH (import, never
# regenerate). Full fidelity relative to the shipped import path:
# real ``pairs.status`` + ``pre_stage`` (the resume ledger carries over),
# verbatim statement rows incl. doc-level rows resolved to ``file_sid``
# (deterministic last-wins), verify_note overwrite semantics, plus the
# verification gates: per-table counts, status distributions, and the
# frozen golden sample (approximately 10 statement-bearing pairs
# selected deterministically from the store BEFORE the apply, compared
# field-by-field with the landed pg rows afterwards).
# =============================================================================

GOLDEN_DEFAULT_PATH = "results/kg_backfill_golden_sample.json"


def _canon_field(value: Any) -> Any:
    """Canonical comparison value for statement fields (JSONB side
    arrive as dicts, SQLite side as strings)."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _canon_json(value: Any) -> str:
    obj = _canon_field(value)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)


def golden_sample_pairs(store: SqliteStore, n: int = 10,
                        seed: str = "kg-backfill") -> list[str]:
    """Deterministic, stratified selection of statement-bearing pairs.

    Buckets in fixed order (deduplicated; fill-up with a stable md5
    ranking over ALL pairs so the selection always reaches n when the
    store is big enough): request/response statement pairs, a
    grounding-stage pair, an author-row pair, a verify_note attachment,
    chain members (pair_links), a pending ('identified') pair, a failed
    crosscheck, then general ranked fill."""
    import hashlib

    def rank(key: str) -> str:
        return hashlib.md5(f"{seed}|{key}".encode()).hexdigest()

    by_key = {
        r["pair_key"]: r for r in store.conn.execute(
            "SELECT pair_key, status, pre_stage FROM pairs").fetchall()
    }
    sel: list[str] = []
    seen: set[str] = set()

    def add(pk: str) -> None:
        if pk in by_key and pk not in seen:
            seen.add(pk)
            sel.append(pk)

    def bucket(sql: str) -> list[str]:
        return sorted(
            [r[0] for r in store.conn.execute(sql).fetchall()], key=rank)

    pools = [
        "SELECT pair_key FROM statements WHERE stage IN ('request','response')",
        "SELECT pair_key FROM statements WHERE stage = 'grounding'",
        "SELECT pair_key FROM statements WHERE stage = 'author'",
        ("SELECT pair_key FROM pair_documents WHERE verify_note IS NOT NULL"),
        "SELECT prev_pair_key AS pair_key FROM pair_links",
        "SELECT pair_key FROM pairs WHERE status = 'identified'",
        "SELECT pair_key FROM crosschecks WHERE verdict = 'failed'",
    ]
    for sql in pools:
        for pk in bucket(sql):
            add(pk)
            if len(sel) >= n:
                return sel
    for pk in sorted(by_key, key=rank):  # general ranked fill
        add(pk)
        if len(sel) >= n:
            break
    return sel


def build_golden_manifest(store: SqliteStore, pair_keys: list[str]) -> dict:
    """Freeze the full content of the sampled pairs from the SQLite
    source (rows as-is; unchanged payload = the compare target)."""
    entries = []
    status_counts: dict[str, int] = {}
    counters: dict[str, int] = {}
    for t, sql in (
        ("pair_documents", "SELECT COUNT(*) FROM pair_documents"),
        ("pair_links", "SELECT COUNT(*) FROM pair_links"),
        ("statements", "SELECT COUNT(*) FROM statements"),
        ("crosschecks", "SELECT COUNT(*) FROM crosschecks"),
        ("file_tags", "SELECT COUNT(*) FROM file_tags"),
        ("doc_qualifiers", "SELECT COUNT(*) FROM doc_qualifiers"),
        ("file_meta", "SELECT COUNT(*) FROM file_meta"),
    ):
        counters[t] = store.conn.execute(sql).fetchone()[0]
    counters["pairs"] = len(store.conn.execute(
        "SELECT 1 FROM pairs").fetchall())
    for r in store.conn.execute(
            "SELECT status, COUNT(*) AS n FROM pairs GROUP BY status"):
        status_counts[r["status"]] = r["n"]
    for pk in pair_keys:
        pair = dict(store.conn.execute(
            "SELECT * FROM pairs WHERE pair_key = ?", (pk,)).fetchone())
        docs = [dict(r) for r in store.conn.execute(
            "SELECT pair_key, doc_key, doc_id, filename, name, role, "
            "verify_note FROM pair_documents WHERE pair_key = ? "
            "ORDER BY doc_key", (pk,)).fetchall()]
        statements = [
            {"stage": r["stage"], "doc_key": r["doc_key"] or "",
             "fields_json": r["fields_json"]}
            for r in store.conn.execute(
                "SELECT stage, doc_key, fields_json FROM statements "
                "WHERE pair_key = ? ORDER BY stage, doc_key, fields_json",
                (pk,)).fetchall()]
        cc = store.conn.execute(
            "SELECT verdict, reason FROM crosschecks WHERE pair_key = ?",
            (pk,)).fetchone()
        doc_keys = {d["doc_key"] for d in docs}
        tags = []
        qtags = []
        for dk in sorted(doc_keys):
            tags += [dict(r) for r in store.conn.execute(
                "SELECT doc_key, tag, confidence, qualifier, provenance "
                "FROM file_tags WHERE doc_key = ?", (dk,)).fetchall()]
            qtags += [dict(r) for r in store.conn.execute(
                "SELECT doc_key, tag, qualifier, confidence, provenance "
                "FROM doc_qualifiers WHERE doc_key = ?", (dk,)).fetchall()]
        links = [dict(r) for r in store.conn.execute(
            "SELECT prev_pair_key, next_pair_key, relation FROM pair_links "
            "WHERE prev_pair_key = ? OR next_pair_key = ?", (pk, pk)).fetchall()]
        entries.append({
            "pair_key": pk,
            "pair": pair,
            "documents": docs,
            "statements": statements,
            "crosscheck": (dict(cc) if cc else None),
            "file_tags": tags,
            "doc_qualifiers": qtags,
            "links": links,
        })
    return {
        "sample": entries,
        "counters": counters,
        "status": status_counts,
    }


def capture_pg_before(pg, pair_keys: list[str]) -> dict:
    """Freeze the CURRENT pg layer state for the sampled pairs (BEFORE
    any apply write) into the manifest — historical pre-cutover rows on
    the sampled pairs are then distinguishable from rows a failed run
    would add (surplus only matters for rows NOT in the before set)."""
    key_list = list(pair_keys)
    before: dict[str, dict] = {}
    if not key_list:
        return before
    stmts: dict[str, list] = {}
    for r in pg.execute(text(
            """
            SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key,
                   ks.stage, COALESCE(f."oparlKey", '') AS doc_key,
                   ks.fields_json
            FROM kg_statements ks
            JOIN kg_pairs sp ON sp.pair_id = ks.pair_id
            LEFT JOIN "File" f ON f.sid = ks.doc_sid
            WHERE sp.paper_oparl || '|' || sp.meeting_oparl = ANY(:keys)
            """), {"keys": key_list}).fetchall():
        stmts.setdefault(r[0], []).append(
            {"stage": r[1], "doc_key": r[2], "canon": _canon_json(r[3])})
    docs: dict[str, list] = {}
    for r in pg.execute(text(
            """
            SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key,
                   f."oparlKey" AS doc_key, pd.role
            FROM kg_pair_documents pd
            JOIN kg_pairs sp ON sp.pair_id = pd.pair_id
            JOIN "File" f ON f.sid = pd.file_sid
            WHERE sp.paper_oparl || '|' || sp.meeting_oparl = ANY(:keys)
            """), {"keys": key_list}).fetchall():
        docs.setdefault(r[0], []).append([r[2] or "attachment", r[1]])
    for pk in key_list:
        before[pk] = {
            "statements": {"%s|%s" % (s["stage"], s["doc_key"]): s["canon"]
                           for s in stmts.get(pk, [])},
            "docs": sorted({(role, dk) for role, dk in docs.get(pk, [])}),
        }
    return before


def _pg_cutover_map(pg) -> dict:
    """Post-render pg views used by the golden comparison."""
    pairs = {}
    for r in pg.execute(text(
            """
            SELECT paper_oparl || '|' || meeting_oparl AS pair_key,
                   pair_id, paper_oparl, meeting_oparl,
                   session_date::text AS meeting_date, request_type,
                   outcome, outcome_confidence, outcome_signal,
                   pre_stage, status
            FROM kg_pairs
            """)).fetchall():
        pairs[r[0]] = {
            "pair_id": r[1], "paper_key": r[2], "meeting_key": r[3],
            "meeting_date": r[4], "request_type": r[5], "outcome": r[6],
            "confidence": r[7], "signal": r[8], "pre_stage": r[9],
            "status": r[10],
        }
    docs: dict[str, dict[str, dict]] = {}
    for r in pg.execute(text(
            """
            SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key,
                   f."oparlKey" AS doc_key, pd.role,
                   COALESCE(pd.verify_note, '') AS verify_note
            FROM kg_pair_documents pd
            JOIN kg_pairs sp ON sp.pair_id = pd.pair_id
            JOIN "File" f ON f.sid = pd.file_sid
            """)).fetchall():
        docs.setdefault(r[0], {}).setdefault(r[2], {})[r[1]] = r[3]
    statements: dict[tuple, Any] = {}
    for r in pg.execute(text(
            """
            SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key,
                   ks.stage, COALESCE(f."oparlKey", '') AS doc_key,
                   ks.fields_json
            FROM kg_statements ks
            JOIN kg_pairs sp ON sp.pair_id = ks.pair_id
            LEFT JOIN "File" f ON f.sid = ks.doc_sid
            """)).fetchall():
        statements[(r[0], r[1], r[2])] = _canon_field(r[3])
    cc = {}
    for r in pg.execute(text(
            """
            SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key,
                   verdict, reason
            FROM kg_crosschecks cc
            JOIN kg_pairs sp ON sp.pair_id = cc.pair_id
            """)).fetchall():
        cc[r[0]] = (r[1], r[2])
    tags = {}
    for r in pg.execute(text(
            """
            SELECT oparl_key, tag, confidence, qualifier, source
            FROM file_tags_assoc_compat WHERE scheme = 'file-tags'
            """)).fetchall():
        tags[(r[0], r[1])] = (float(r[2]), r[3], r[4])
    return {"pairs": pairs, "docs": docs, "statements": statements,
            "cc": cc, "tags": tags}


def compare_golden_manifest(pg, manifest: dict, counts: dict) -> list[str]:
    """Field-by-field comparison of the landed pg rows against the frozen
    sample; returns a list of mismatches (empty = gate passed).

    Historical rows (present in the 'pg_before' freeze but not in the
    SQLite source) are tolerated as-is — they predate this run; a row
    that is NEITHER in the frozen source NOR in the before-freeze is a
    real regeneration and fails."""
    v = _pg_cutover_map(pg)
    raw_before = manifest.get("pg_before") or {}
    problems: list[str] = []
    surplus: list[str] = []
    for entry in manifest["sample"]:
        pk = entry["pair_key"]
        before_entry = raw_before.get(pk) or {"statements": {}, "docs": []}
        before_entry = {
            "statements": before_entry.get("statements") or {},
            "docs": {tuple(d) for d in before_entry.get("docs") or []},
        }
        src = entry["pair"]
        got = v["pairs"].get(pk)
        if got is None:
            problems.append(f"{pk}: pair row MISSING in pg")
            continue
        for f, want in (
            ("paper_key", src["paper_key"]),
            ("meeting_key", src["meeting_key"]),
            ("meeting_date", src["meeting_date"] or None),
            ("request_type", src["request_type"]),
            ("outcome", src["outcome"]),
            ("status", src["status"]),
            ("signal", src["signal"]),
        ):
            got_v = got[f]
            want_v = want
            # pg session_date is a DATE (day precision); the SQLite
            # ledger may carry an ISO timestamp — compare day strings
            if f == "meeting_date":
                got_v = (got_v or "")[:10]
                want_v = (want_v or "")[:10]
            if (got_v or None) != (want_v or None):
                problems.append(f"{pk}.{f[0]}: pg={got_v!r} != sqlite={want_v!r}")

        def _num_eq(a, b) -> bool:
            if a is None and b is None:
                return True
            if a is None or b is None:
                return False
            return abs(float(a) - float(b)) <= 5e-6

        if not _num_eq(got["confidence"], src["confidence"]):
            problems.append(
                f"{pk}.confidence: pg={got['confidence']!r} "
                f"!= sqlite={src['confidence']!r}")
        if bool(got["pre_stage"]) != bool(src.get("pre_stage")):
            problems.append(f"{pk}.pre_stage: pg={got['pre_stage']!r} "
                            f"!= sqlite={src.get('pre_stage')!r}")
        # documents: every source doc_key/role lands; pg-side extras are
        # tolerated ONLY when they were in the pre-run freeze
        want_docs: dict[str, set[str]] = {}
        for d in entry["documents"]:
            want_docs.setdefault(d["role"] or "attachment",
                                 set()).add(d["doc_key"])
        got_docs = v["docs"].get(pk, {})
        for role, dks in want_docs.items():
            for dk in dks:
                if dk not in (got_docs.get(role) or {}):
                    problems.append(f"{pk}.{role}:{dk}: document row MISSING")
        got_doc_keys = {(role, dk) for role, d in got_docs.items() for dk in d}
        extras_docs = got_doc_keys - {
            (role, dk) for role, dks in want_docs.items() for dk in dks}
        for role, dk in sorted(extras_docs):
            if (role, dk) in before_entry.get("docs", set()):
                surplus.append(f"{pk}.{role}:{dk}: historical document row")
            else:
                problems.append(
                    f"{pk}.{role}:{dk}: NEW pg document row (not in source, "
                    "not in pre-run freeze)")
        # statements: every source row verbatim (canonical JSON); extras
        # tolerated as historical ONLY from the before-freeze
        st_index = {(s["stage"], s["doc_key"]): s
                    for s in entry["statements"]}
        for (g_pk, g_stage, g_dk), fields in v["statements"].items():
            if g_pk != pk:
                continue
            src_st = st_index.get((g_stage, g_dk))
            if src_st is None:
                key = f"{g_stage}|{g_dk}"
                before_canon = before_entry.get("statements", {}).get(key)
                if before_canon is not None:
                    if _canon_json(fields) != before_canon:
                        problems.append(
                            f"{pk}.{g_stage}'{g_dk}': pre-existing pg "
                            "statement CHANGED by this run")
                    else:
                        surplus.append(
                            f"{pk}.{g_stage}'{g_dk}': "
                            "historical statement (kept)")
                else:
                    problems.append(
                        f"{pk}.{g_stage}'{g_dk}': EXTRA pg statement "
                        "(not in source, not in pre-run freeze)")
                continue
            if _canon_json(src_st["fields_json"]) != _canon_json(fields):
                problems.append(f"{pk}.{g_stage}'{g_dk}': fields differ")
        for (s_stage, s_dk), _s in st_index.items():
            if (pk, s_stage, s_dk) not in v["statements"]:
                problems.append(
                    f"{pk}.{s_stage}'{s_dk}': statement MISSING in pg")
        # crosscheck
        if entry["crosscheck"]:
            got_cc = v["cc"].get(pk)
            want_cc = (entry["crosscheck"]["verdict"],
                       entry["crosscheck"]["reason"])
            if got_cc is None:
                problems.append(f"{pk}: crosscheck MISSING in pg")
            elif (got_cc[0], got_cc[1]) != want_cc:
                problems.append(f"{pk}.crosscheck: pg={got_cc!r} "
                                f"!= sqlite={want_cc!r}")
        # tags: source rows must appear in the compat view as-is
        for t in entry["file_tags"]:
            got_t = v["tags"].get((t["doc_key"], t["tag"]))
            want_source = ("sysone" if (t["provenance"] or "sysone") in
                           (None, "sysone") else "llm-kg")
            if got_t is None:
                problems.append(
                    f"{pk}:{t['doc_key']}/{t['tag']}: tag assignment MISSING")
            else:
                if abs(got_t[0] - float(t["confidence"])) > 5e-6:
                    problems.append(
                        f"{pk}:{t['doc_key']}/{t['tag']}.confidence: "
                        f"pg={got_t[0]!r} != sqlite={t['confidence']!r}")
                if (got_t[1] or None) != (t["qualifier"] or None):
                    problems.append(
                        f"{pk}:{t['doc_key']}/{t['tag']}.qualifier: "
                        f"pg={got_t[1]!r} != sqlite={t['qualifier']!r}")
                elif got_t[2] != want_source:
                    problems.append(
                        f"{pk}:{t['doc_key']}/{t['tag']}.source: "
                        f"pg={got_t[2]!r} != mapped={want_source!r}")
    counts["count_surplus"] = surplus[:30]
    return problems


def verify_cutover(pg, store: SqliteStore, counts: dict, ticker,
                   manifest_path: str, landed: dict | None = None) -> None:
    """Cutover gates. Count semantics (deployment reality: the kg layer
    carries rows from historical pre-cutover imports which the current
    SQLite file no longer contains):
    - a DEFICIT (scoped pg < the run's landed distinct keys) fails:
      data loss;
    - a SURPLUS (scoped pg > landed) is reported as historical
      leftovers (rows this run did NOT create) and does NOT fail;
    - per-status distribution scoped to the source pair keys stays
      exact (the resume-ledger repair);
    - the golden-sample field comparison is strict (source rows
      verbatim; extras only tolerated from the pre-run freeze).
    Any remaining problem raises."""
    import json as _json

    with open(manifest_path, encoding="utf-8") as fh:
        manifest = _json.load(fh)
    src_counts = manifest["counters"]
    status_dist = manifest["status"]
    landed = landed or {}
    # SOURCE-SCOPED counts: scoped by the source pair keys (the kg layer
    # may carry historical extras beyond that scope)
    scoped_sql = (
        "SELECT COUNT(*) FROM {t} x JOIN kg_pairs sp ON sp.pair_id = "
        "x.pair_id JOIN source_pairs s ON s.pair_key = "
        "sp.paper_oparl || '|' || sp.meeting_oparl")
    have = {
        "pairs": pg.execute(text(
            "SELECT COUNT(*) FROM kg_pairs sp JOIN source_pairs s ON "
            "s.pair_key = sp.paper_oparl || '|' || sp.meeting_oparl"
        )).scalar(),
        "pair_documents": pg.execute(text(scoped_sql.format(
            t="kg_pair_documents"))).scalar(),
        "pair_links": pg.execute(text(
            """
            SELECT COUNT(*) FROM kg_pair_links x
            WHERE x.prev_pair_id IN (
                SELECT sp.pair_id FROM kg_pairs sp JOIN source_pairs s
                ON s.pair_key = sp.paper_oparl || '|' || sp.meeting_oparl)
               OR x.next_pair_id IN (
                SELECT sp.pair_id FROM kg_pairs sp JOIN source_pairs s
                ON s.pair_key = sp.paper_oparl || '|' || sp.meeting_oparl)
            """)).scalar(),
        "statements": pg.execute(text(scoped_sql.format(
            t="kg_statements"))).scalar(),
        "crosschecks": pg.execute(text(scoped_sql.format(
            t="kg_crosschecks"))).scalar(),
    }
    gate: dict = {"source": src_counts, "have": have,
                  "landed": {k: landed.get(k) for k in have}}
    problems: list[str] = []
    for t in ("pairs", "pair_documents", "pair_links", "statements",
              "crosschecks"):
        landed_n = landed.get(t)
        if landed_n is not None and have[t] < int(landed_n):
            problems.append(
                f"{t}: deficit — scoped pg={have[t]} < landed={landed_n}")
    pg_status = {r[0]: r[1] for r in pg.execute(text(
        "SELECT sp.status, COUNT(*) FROM kg_pairs sp JOIN source_pairs s "
        "ON s.pair_key = sp.paper_oparl || '|' || sp.meeting_oparl "
        "GROUP BY sp.status")).fetchall()}
    gate["source_status"] = status_dist
    gate["status_have"] = pg_status
    for st, want in status_dist.items():
        if pg_status.get(st, 0) != want:
            problems.append(
                f"status {st}: scoped pg={pg_status.get(st, 0)} != "
                f"sqlite={want}")
    golden_problems = compare_golden_manifest(pg, manifest, counts)
    gate["golden_problems"] = golden_problems[:20]
    gate["historical_surplus"] = {
        t: have[t] - int(landed.get(t) or have[t])
        for t in have if landed.get(t) is not None}
    counts["cutover_gate"] = gate
    if problems or golden_problems:
        counts["errors"] = counts.get("errors", 0) + 1
        raise RuntimeError(
            f"cutover verification failed: count-problems={problems[:5]}, "
            f"golden={len(golden_problems)}: {golden_problems[:5]}")
    pg.execute(text(
        """
        INSERT INTO kg_ingestion_runs (stage, last_status, last_count)
        VALUES ('backfill', 'ok', :n)
        ON CONFLICT (stage) DO UPDATE SET
            last_synced_at = now(), last_status = 'ok',
            last_count = EXCLUDED.last_count
        """), {"n": src_counts["pairs"]})
    pg.commit()
    ticker.tick(f"cutover gate ok: statuses={gate['status_have']} "
                f"historical-surplus={gate['historical_surplus']}",
                force=True)


def import_cutover_pairs(pg, store: SqliteStore, counts: dict,
                         versions: dict) -> None:
    """Verbatim pair import: real status/pre_stage carried; whole-row
    overwrite on conflict (the SQLite store is authoritative)."""
    upsert_pairs = text(
        """
        INSERT INTO kg_pairs (paper_sid, meeting_sid, paper_oparl, meeting_oparl,
                              session_date, request_type, outcome,
                              outcome_confidence, outcome_signal,
                              pre_stage, status, pipeline_version)
        SELECT p.sid, m.sid, s.paper_key, s.meeting_key, NULLIF(s.session_date,'')::date,
               s.request_type, s.outcome, s.confidence, s.signal,
               COALESCE(s.pre_stage, 0) = 1, COALESCE(s.status, 'identified'), :pv
        FROM source_pairs s
        JOIN "Paper" p      ON p."oparlId" = s.paper_key
        JOIN "Meeting" m    ON m."oparlId" = s.meeting_key
        WHERE p.sid IS NOT NULL AND m.sid IS NOT NULL
        ON CONFLICT (paper_sid, meeting_sid) DO UPDATE SET
            session_date       = EXCLUDED.session_date,
            request_type       = EXCLUDED.request_type,
            outcome            = EXCLUDED.outcome,
            outcome_confidence = EXCLUDED.outcome_confidence,
            outcome_signal     = EXCLUDED.outcome_signal,
            pre_stage          = EXCLUDED.pre_stage,
            status             = EXCLUDED.status,
            pipeline_version   = EXCLUDED.pipeline_version,
            updated_at         = now()
        """)
    pg.execute(upsert_pairs, {"pv": versions["pv"]})
    landed_n = pg.execute(text(
        "SELECT COUNT(*) FROM kg_pairs WHERE paper_oparl || '|' || meeting_oparl "
        "IN (SELECT pair_key FROM source_pairs)")).scalar()
    pg.commit()
    counts["writes"]["kg_pairs"] = landed_n


def import_cutover_statements(pg, store: SqliteStore, counts: dict) -> None:
    """Statements with doc-level resolution: every distinct (pair, stage,
    doc_key) row lands; doc_key resolved to file_sid, pair-level rows
    keep doc_sid NULL. Deterministic upstream ordering (pair, stage,
    doc_key, fields_json) so re-runs are stable."""
    id_map = _pair_id_map(pg)
    sid_cache: dict[str, int | None] = {}

    def doc_sid(doc_key: str | None):
        if not doc_key:
            return None
        if doc_key in sid_cache:
            return sid_cache[doc_key]
        sid = pg.execute(
            text('SELECT sid FROM "File" WHERE "oparlKey" = :k'),
            {"k": doc_key}).scalar()
        sid_cache[doc_key] = sid
        return sid

    rows = []
    misses_pair = 0
    misses_doc = 0
    for st in store.conn.execute(
            "SELECT pair_key, stage, doc_key, fields_json FROM statements "
            "ORDER BY pair_key, stage, doc_key, fields_json").fetchall():
        pid = id_map.get(st["pair_key"])
        if pid is None:
            misses_pair += 1
            continue
        ds = doc_sid(st["doc_key"] or "")
        if st["doc_key"] and ds is None:
            misses_doc += 1
            continue
        rows.append({"pid": pid, "stage": st["stage"], "ds": ds,
                     "fields": _canon_field(st["fields_json"])})
    for chunk in [rows[i:i + 500] for i in range(0, len(rows), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_statements (pair_id, stage, doc_sid, fields_json)
            VALUES (:pid, :stage, :ds, CAST(:fields_json AS jsonb))
            ON CONFLICT (pair_id, stage, COALESCE(doc_sid, 0)) DO UPDATE SET
                fields_json = EXCLUDED.fields_json,
                updated_at  = now()
            """), [{"pid": r["pid"], "stage": r["stage"], "ds": r["ds"],
                    "fields_json": json.dumps(
                        r["fields"], ensure_ascii=False)} for r in chunk])
    pg.commit()
    # landed = DISTINCT unique-key rows (multiple src doc-key variants can
    # collapse onto one (pair, stage, doc_sid) row — upsert semantics)
    landed_n = len({(r["pid"], r["stage"], r["ds"]) for r in rows})
    counts["writes"]["kg_statements"] = landed_n
    counts["stmt_pair_missing"] = misses_pair
    counts["stmt_doc_unresolved"] = misses_doc


def import_cutover_documents(pg, store: SqliteStore, counts: dict) -> None:
    """Pair documents with VERIFY NOTE overwrite semantics (the source
    is authoritative) + file_meta refresh."""
    id_map = _pair_id_map(pg)
    doc_rows = []
    unresolved = []
    for d in store.conn.execute(
            "SELECT pd.pair_key, pd.doc_key, pd.role, pd.verify_note "
            "FROM pair_documents pd").fetchall():
        pid = id_map.get(d["pair_key"])
        if pid is None:
            continue
        fsid = pg.execute(
            text('SELECT sid FROM "File" WHERE "oparlKey" = :k'),
            {"k": d["doc_key"]}).scalar()
        if fsid is None:
            unresolved.append(d["doc_key"])
            continue
        doc_rows.append({"pid": pid, "fsid": fsid, "role": d["role"],
                         "note": d["verify_note"]})
    for chunk in [doc_rows[i:i+500] for i in range(0, len(doc_rows), 500)]:
        pg.execute(text(
            """
            INSERT INTO kg_pair_documents (pair_id, file_sid, role, verify_note)
            VALUES (:pid, :fsid, :role, :note)
            ON CONFLICT (pair_id, file_sid, role) DO UPDATE SET
                verify_note = EXCLUDED.verify_note
            """), chunk)
    counts["writes"]["kg_pair_documents"] = len(
        {(d["pid"], d["fsid"], d["role"]) for d in doc_rows})
    if unresolved:
        counts["doc_sid_misses"] = unresolved[:20]
    # links
    links_raw = store.conn.execute(
        "SELECT prev_pair_key, next_pair_key, relation FROM pair_links").fetchall()
    link_rows = []
    for l in links_raw:
        prev_pid = id_map.get(l["prev_pair_key"])
        next_pid = id_map.get(l["next_pair_key"])
        if prev_pid and next_pid:
            link_rows.append({"p": prev_pid, "n": next_pid, "rel": l["relation"]})
    pg.execute(text(
        """
        INSERT INTO kg_pair_links (prev_pair_id, next_pair_id, relation)
        VALUES (:p, :n, :rel)
        ON CONFLICT (prev_pair_id, next_pair_id) DO UPDATE SET
            relation = EXCLUDED.relation
        """), link_rows)
    counts["writes"]["kg_pair_links"] = len(
        {(l["p"], l["n"]) for l in link_rows})
    # file meta refresh
    meta_rows = store.conn.execute(
        "SELECT doc_key, chunk_count FROM file_meta").fetchall()
    n_meta = 0
    for m in meta_rows:
        fsid = pg.execute(
            text('SELECT sid FROM "File" WHERE "oparlKey" = :k'),
            {"k": m["doc_key"]}).scalar()
        if fsid is None:
            continue
        pg.execute(text(
            """
            INSERT INTO kg_file_meta (file_sid, chunk_count) VALUES (:f, :c)
            ON CONFLICT (file_sid) DO UPDATE SET chunk_count = EXCLUDED.chunk_count
            """), {"f": fsid, "c": m["chunk_count"]})
        n_meta += 1
    counts["writes"]["kg_file_meta"] = n_meta
    pg.commit()


def run_import_sqlite(pg, engine: Any, store: SqliteStore, args,
                      ticker, counts: dict) -> None:
    """The cutover backfill. Dry-run freezes the golden-sample manifest
    (and prints the plan) WITHOUT any pg write; apply phases: pairs
    (real status) → documents/links/file_meta → statements (doc-level
    resolution) → crosschecks → tags (unless --skip-tags) → grounding
    (unless --skip-grounding) → gates (counts/status/golden with the
    pre-run pg freeze tolerating historical rows)."""
    versions = {"pv": f"cutover-{__import__('datetime').datetime.now():%Y-%m-%d}"}
    # source snapshot (same shape as the shipped import: temp table over
    # the SQLite pairs, verbatim)
    pg.execute(text("DROP TABLE IF EXISTS source_pairs"))
    pg.execute(text("CREATE TEMP TABLE source_pairs (pair_key TEXT PRIMARY KEY, "
                    "paper_key TEXT, meeting_key TEXT, session_date TEXT, "
                    "request_type TEXT, outcome TEXT, confidence REAL, "
                    "signal TEXT, pre_stage INT, status TEXT)"))
    src_rows = store.conn.execute(
        "SELECT pair_key, paper_key, meeting_key, meeting_date, request_type, "
        "outcome, confidence, signal, pre_stage, status FROM pairs").fetchall()
    pg.execute(
        text("INSERT INTO source_pairs (pair_key, paper_key, meeting_key, "
             "session_date, request_type, outcome, confidence, signal, "
             "pre_stage, status) VALUES (:pair_key, :paper_key, :meeting_key, "
             ":meeting_date, :request_type, :outcome, :confidence, :signal, "
             ":pre_stage, :status)"),
        [dict(r) for r in src_rows],
    )
    pg.commit()
    counts["planned"]["pairs"] = len(src_rows)

    # golden freeze (BOTH modes — same deterministic selection, since the
    # SQLite file is unchanged while the chain is idle). The pg_before
    # snapshot is captured BEFORE any pg write so historical pre-cutover
    # rows on the sampled pairs are distinguishable from rows a run
    # would add.
    pair_keys = golden_sample_pairs(store, n=args.golden_sample_size)
    manifest = build_golden_manifest(store, pair_keys)
    manifest["pg_before"] = capture_pg_before(pg, pair_keys)
    os.makedirs(os.path.dirname(args.golden_manifest) or ".", exist_ok=True)
    with open(args.golden_manifest, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    log.info("golden sample frozen: %d pairs -> %s (pg_before captured)",
             len(pair_keys), args.golden_manifest)

    if not args.apply:
        counts["planned"] = {
            "mode": "import-sqlite full-fidelity backfill (source of truth)",
            "source_pairs": len(src_rows),
            "manifest": args.golden_manifest,
            "golden_pairs": pair_keys,
        }
        ticker.tick(f"planned: {counts['planned']}", force=True)
        return

    import_cutover_pairs(pg, store, counts, versions)
    import_cutover_documents(pg, store, counts)
    import_cutover_statements(pg, store, counts)
    import_crosschecks(pg, store, counts, versions)
    if not args.skip_tags:
        import_tags(pg, store, counts, versions)
        verify_tag_counts(pg, store, counts, ticker)
    if not args.skip_grounding:
        import_groundings(pg, store, counts)
        verify_grounding_counts(pg, store, counts, ticker)
    landed = {
        "pairs": counts["writes"].get("kg_pairs"),
        "pair_documents": counts["writes"].get("kg_pair_documents"),
        "pair_links": counts["writes"].get("kg_pair_links"),
        "statements": counts["writes"].get("kg_statements"),
        "crosschecks": counts["writes"].get("kg_crosschecks"),
    }
    landed = {k: v for k, v in landed.items() if v is not None}
    verify_cutover(pg, store, counts, ticker, args.golden_manifest,
                   landed=landed)
    ticker.tick(f"import-sqlite done: writes={counts['writes']}", force=True)


if __name__ == "__main__":
    raise SystemExit(main())
