"""kg store — typed access layer for the kg extraction pipeline.

The DEFAULT store is ``KgStore``: a **PostgreSQL-backed** typed store
over the ``kg_*`` tables of ``riski_agentic`` (change:
kg-store-postgres-cutover). The kg stages write it directly — there is
no second SQLite file and no trailing publication step. Composite
OParl keys (``pair_key = "<paper_oparlId>|<meeting_oparlId>"`` and
``doc_key = File.oparlKey``) are resolved to ``pair_id``/``file_sid``
per call through a per-instance cache; every write is an upsert so
re-running a stage is always safe and per-stage resume semantics
(``kg_pairs.status``) live in the database itself.

``SqliteStore`` keeps the local SQLite prototype store (pure reader —
used ONLY by the legacy backfill ``kgMigrate --import-sqlite``) so the
retired ``results/kg_statements.sqlite`` stays importable as-is.

The kg DDL (``kg_*`` families + the ``kg_signal_priority`` merge
function) is provisioned from this module — both the stage store and
``kgMigrate`` share the constants here; kg stages self-heal the schema
on first open (idempotent).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from typing import Any

from sqlalchemy import text

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# PostgreSQL kg layer DDL (moved verbatim from kgMigrate — single source;
# kgMigrate.ensure_ddl delegates here). Idempotent; additive-only.
# ----------------------------------------------------------------------

_SIGNAL_PRIORITY_SQL = text(
    """
    CREATE OR REPLACE FUNCTION kg_signal_priority(sig TEXT) RETURNS integer
    LANGUAGE sql IMMUTABLE AS $$
        SELECT CASE sig
            WHEN 'db-column' THEN 6
            WHEN 'column' THEN 6
            WHEN 'protocol' THEN 5
            WHEN 'regex' THEN 4
            WHEN 'vector' THEN 3
            WHEN 'db-partial' THEN 2
            ELSE 1
        END
    $$
    """
)

_DDL = [
    # pairwise outcomes / chains (review-corrected DDL)
    """
    CREATE TABLE IF NOT EXISTS kg_pairs (
        pair_id           BIGSERIAL PRIMARY KEY,
        paper_sid         INTEGER NOT NULL REFERENCES "Paper"(sid),
        meeting_sid       INTEGER NOT NULL REFERENCES "Meeting"(sid),
        paper_oparl       TEXT NOT NULL,
        meeting_oparl     TEXT NOT NULL,
        session_date      DATE,
        request_type      VARCHAR(64),
        outcome           VARCHAR(64),
        outcome_confidence REAL,
        outcome_signal    VARCHAR(32),
        pre_stage         BOOLEAN NOT NULL DEFAULT FALSE,
        status            VARCHAR(24) NOT NULL DEFAULT 'identified',
        pipeline_version  VARCHAR(32),
        updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (paper_sid, meeting_sid)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_pair_documents (
        pair_id     BIGINT NOT NULL REFERENCES kg_pairs(pair_id),
        file_sid    INTEGER NOT NULL REFERENCES "File"(sid),
        role        VARCHAR(24) NOT NULL,
        verify_note TEXT,
        PRIMARY KEY (pair_id, file_sid, role)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_pair_links (
        prev_pair_id BIGINT NOT NULL REFERENCES kg_pairs(pair_id),
        next_pair_id BIGINT NOT NULL REFERENCES kg_pairs(pair_id),
        relation     VARCHAR(16) NOT NULL DEFAULT 'next',
        PRIMARY KEY (prev_pair_id, next_pair_id)
    )
    """,
    # statements (review finding 3: surrogate id + expression unique index)
    """
    CREATE TABLE IF NOT EXISTS kg_statements (
        id          BIGSERIAL PRIMARY KEY,
        pair_id     BIGINT NOT NULL REFERENCES kg_pairs(pair_id),
        stage       VARCHAR(16) NOT NULL,
        doc_sid     INTEGER REFERENCES "File"(sid),
        fields_json JSONB NOT NULL,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS kg_statements_uq "
    "ON kg_statements (pair_id, stage, COALESCE(doc_sid, 0))",
    """
    CREATE TABLE IF NOT EXISTS kg_crosschecks (
        pair_id BIGINT PRIMARY KEY REFERENCES kg_pairs(pair_id),
        verdict VARCHAR(16) NOT NULL,
        reason  TEXT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_file_meta (
        file_sid    INTEGER PRIMARY KEY REFERENCES "File"(sid),
        chunk_count INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_groundings (
        pair_id     BIGINT PRIMARY KEY REFERENCES kg_pairs(pair_id),
        file_sid    INTEGER REFERENCES "File"(sid),
        facts_json  JSONB NOT NULL,
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    # cursor (design D3 of kg-migration-postgres-proposal)
    """
    CREATE TABLE IF NOT EXISTS kg_ingestion_runs (
        stage           VARCHAR(32) PRIMARY KEY,
        last_synced_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_status     VARCHAR(16) NOT NULL,
        last_count      INTEGER NOT NULL DEFAULT 0
    )
    """,
    # NOTE (changes adopt-rismdl-tag-schema + kg-tuning-import): DDL for the
    # tag mirror tables `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` and the
    # tag freshness ALTERs / partial unique indexes of the legacy tag tables
    # is retired (mirror tables moved to schema tag_retired after the
    # row-level mirror verification; the registry + unified tag_assignments
    # store are the tag authority). DDL for retired tables must not run.
]


def ensure_ddl(engine: Any) -> None:
    """Idempotent kg-layer DDL (kg stages self-provision at open; the
    legacy backfill uses the same constants via kgMigrate.ensure_ddl)."""
    with engine.connect() as conn:
        conn.execute(_SIGNAL_PRIORITY_SQL)
        for stmt in _DDL:
            conn.execute(text(stmt))
        conn.commit()


# ----------------------------------------------------------------------
# The PostgreSQL-backed kg store (default)
# ----------------------------------------------------------------------


class KgStore:
    """Typed PostgreSQL store over the ``kg_*`` tables.

    Concurrency contract: upsert-only writes, one connection per store
    instance (the process-wide engine), each write its own transaction
    with a bounded ``lock_timeout`` — an interrupted run resumes by
    re-running the stage instead of replicating rows.
    """

    _LOCK_TIMEOUT_MS = "10000"

    def __init__(self, path: str | None = None, engine: Any = None,
                 ensure_schema: bool = True):
        # Path-shaped instantiation remains API-compatible with the
        # SQLite era; the file argument is inert (appearance kept so
        # deployment cron commands do not break).
        if path:
            log.info("KgStore: PostgreSQL kg layer is the store; ignoring "
                     "deprecated path argument %s", path)
        from src.db import get_engine as _get_engine

        self.engine = engine or _get_engine()
        self._conn = self.engine.connect()
        # bounded blocking: fail loud instead of hanging (todo §21 lesson)
        self._conn.exec_driver_sql(
            f"SET lock_timeout = '{self._LOCK_TIMEOUT_MS}'")
        self._conn.commit()  # session-scoped SET survives via commit
        if ensure_schema:
            ensure_ddl(self.engine)
        # oparl-key resolution caches (pair_key -> pair_id, doc_key -> sid)
        self._pair_ids: dict[str, int] = {}
        self._file_sids: dict[str, int | None] = {}
        # unified-store tag publishing bookkeeping (stage counters)
        self.tag_rejects: list[str] = []
        self.tag_unresolved: list[str] = []

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001 - close is best-effort
            pass

    # -- raw passthrough (dialect ports of former store.conn SQL) ------
    def query(self, sql: str, params: Any | None = None,
              many: bool = False) -> list:
        """Materialized read: returns a list of RowMapping objects
        (named access — ``row["field"]``; convert with dict(row))."""
        res = self._conn.execute(text(sql),
                                 params if many else (params or {}))
        rows = res.mappings().fetchall()
        res.close()
        self._conn.commit()  # end autobegin; reads never hold a txn
        return rows

    def query_one(self, sql: str, params: Any | None = None):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def _write(self, sql: str, params: Any | None = None) -> None:
        with self._conn.begin():
            self._conn.execute(text(sql), params or {})

    def _write_many(self, sql: str, rows: list) -> None:
        if not rows:
            return
        with self._conn.begin():
            self._conn.execute(text(sql), rows)

    def commit(self) -> None:
        """Invoked by stage loops after batched writes — the pg store
        commits each write; this only flushes any open transaction."""
        if self._conn.in_transaction():
            self._conn.commit()

    # -- key resolution --------------------------------------------------
    def pair_id(self, pair_key: str) -> int:
        """Resolve ``paper_oparl|meeting_oparl`` to ``kg_pairs.pair_id``
        (cached); missing stores raise a named error — live stages must
        never fabricate unresolvable rows."""
        pid = self._pair_ids.get(pair_key)
        if pid is not None:
            return pid
        paper, meeting = _split_pair_key(pair_key)
        row = self.query_one(
            "SELECT pair_id FROM kg_pairs WHERE paper_oparl = :p "
            "AND meeting_oparl = :m", {"p": paper, "m": meeting})
        if row is None:
            raise RuntimeError(
                f"kg store: pair not resolvable (pair_key={pair_key!r})")
        pid = int(row["pair_id"])
        self._pair_ids[pair_key] = pid
        return pid

    def file_sid(self, doc_key: str) -> int:
        """Resolve ``File.oparlKey`` to ``sid`` (cached, misses raise —
        documents originate from PostgreSQL rows by construction)."""
        key = doc_key or ""
        if key in self._file_sids and self._file_sids[key] is not None:
            return self._file_sids[key]
        row = self.query_one(
            'SELECT sid FROM "File" WHERE "oparlKey" = :k', {"k": key})
        if row is None:
            raise RuntimeError(
                f"kg store: document not resolvable (doc_key={key!r})")
        sid = int(row["sid"])
        self._file_sids[key] = sid
        return sid

    def maybe_file_sid(self, doc_key: str | None) -> int | None:
        """Resolution that tolerates misses (legacy rows with pair-level
        doc_key); unresolved keys are cached as misses."""
        if not doc_key:
            return None
        if doc_key in self._file_sids:
            return self._file_sids[doc_key]
        row = self.query_one(
            'SELECT sid FROM "File" WHERE "oparlKey" = :k', {"k": doc_key})
        sid = int(row["sid"]) if row else None
        self._file_sids[doc_key] = sid
        return sid

    # ------------------------------------------------------------------
    # pairs
    # ------------------------------------------------------------------
    def upsert_pair(self, **kw: Any) -> None:
        """Insert or update a pair row keyed on ``paper_sid/meeting_sid``.

        Mirror of the shipped importer semantics: scalar fields keep the
        existing value when the incoming one is NULL; ``outcome`` merges
        by signal priority (a weaker signal never restores a weaker
        outcome) while ``outcome_confidence``/``outcome_signal`` take the
        incoming run's values; ``status``/``pre_stage`` are untouched
        (set via ``set_pair_status``/``set_pre_stage``)."""
        pair_key = kw["pair_key"]
        paper_key = kw.get("paper_key") or _split_pair_key(pair_key)[0]
        meeting_key = kw.get("meeting_key") or _split_pair_key(pair_key)[1]
        paper_sid = self._resolve_paper_sid(paper_key)
        meeting_sid = self._resolve_meeting_sid(meeting_key)
        values = {
            "psid": paper_sid, "msid": meeting_sid,
            "pop": paper_key, "mop": meeting_key,
            "mdate": kw.get("meeting_date"),
            "rtype": kw.get("request_type"),
            "outcome": kw.get("outcome"),
            "confidence": kw.get("confidence"),
            "signal": kw.get("signal"),
        }
        self._write(
            """
            INSERT INTO kg_pairs (paper_sid, meeting_sid, paper_oparl,
                                  meeting_oparl, session_date, request_type,
                                  outcome, outcome_confidence, outcome_signal)
            VALUES (:psid, :msid, :pop, :mop,
                    NULLIF(:mdate, '')::date, :rtype, :outcome,
                    :confidence, :signal)
            ON CONFLICT (paper_sid, meeting_sid) DO UPDATE SET
                session_date  = COALESCE(EXCLUDED.session_date, kg_pairs.session_date),
                request_type  = COALESCE(EXCLUDED.request_type, kg_pairs.request_type),
                outcome       = CASE
                    WHEN EXCLUDED.outcome IS NOT NULL
                         AND kg_signal_priority(COALESCE(EXCLUDED.outcome_signal, ''))
                             >= kg_signal_priority(COALESCE(kg_pairs.outcome_signal, ''))
                    THEN EXCLUDED.outcome ELSE kg_pairs.outcome END,
                outcome_confidence = CASE
                    WHEN EXCLUDED.outcome IS NOT NULL
                         AND kg_signal_priority(COALESCE(EXCLUDED.outcome_signal, ''))
                             >= kg_signal_priority(COALESCE(kg_pairs.outcome_signal, ''))
                    THEN EXCLUDED.outcome_confidence ELSE kg_pairs.outcome_confidence END,
                outcome_signal     = CASE
                    WHEN EXCLUDED.outcome IS NOT NULL
                         AND kg_signal_priority(COALESCE(EXCLUDED.outcome_signal, ''))
                             >= kg_signal_priority(COALESCE(kg_pairs.outcome_signal, ''))
                    THEN EXCLUDED.outcome_signal ELSE kg_pairs.outcome_signal END,
                updated_at         = now()
            """, values)
        returned = self._conn.execute(text(
            "SELECT pair_id FROM kg_pairs WHERE paper_oparl = :p "
            "AND meeting_oparl = :m"), {"p": paper_key, "m": meeting_key})
        self._pair_ids[pair_key] = int(returned.scalar())
        self._conn.commit()
        returned.close()

    def set_pair_status(self, pair_key: str, status: str) -> None:
        self._write(
            "UPDATE kg_pairs SET status = :s, updated_at = now() "
            "WHERE pair_id = :pid",
            {"s": status, "pid": self.pair_id(pair_key)})

    def get_pair(self, pair_key: str):
        return self.query_one(_PAIR_ROW_SQL + " WHERE paper_oparl = :p "
                              "AND meeting_oparl = :m",
                              {"p": _split_pair_key(pair_key)[0],
                               "m": _split_pair_key(pair_key)[1]})

    # additive-column migrations of the SQLite store (pre_stage,
    # pair_documents.verify_note) are native pg DDL here — no-ops kept
    # for caller compatibility.
    def ensure_pre_stage(self) -> None:
        pass

    def ensure_verify_note(self) -> None:
        pass

    def set_verify_note(self, pair_key: str, doc_key: str, note: str) -> None:
        """Per-attachment verification note; updates every role row of the
        (pair, document) combination (the pg PK carries role, the SQLite
        call contract does not supply one)."""
        self._write(
            "UPDATE kg_pair_documents SET verify_note = :n "
            "WHERE pair_id = :pid AND file_sid = :fsid",
            {"n": note, "pid": self.pair_id(pair_key),
             "fsid": self.file_sid(doc_key)})

    def set_pre_stage(self, pair_key: str) -> None:
        self._write("UPDATE kg_pairs SET pre_stage = TRUE "
                    "WHERE pair_id = :pid", {"pid": self.pair_id(pair_key)})

    def upsert_link(self, prev_key: str, next_key: str,
                    relation: str = "next") -> None:
        self._write(
            """
            INSERT INTO kg_pair_links (prev_pair_id, next_pair_id, relation)
            VALUES (:p, :n, :r)
            ON CONFLICT (prev_pair_id, next_pair_id) DO UPDATE SET
                relation = EXCLUDED.relation
            """,
            {"p": self.pair_id(prev_key), "n": self.pair_id(next_key),
             "r": relation})

    def paper_chains(self) -> list:
        """Papers (paper_key) with more than one pair."""
        return self.query(
            "SELECT paper_oparl AS paper_key, COUNT(*) AS n FROM kg_pairs "
            "GROUP BY paper_oparl HAVING COUNT(*) > 1")

    def paper_pairs(self, paper_key: str) -> list:
        return self.query(_PAIR_ROW_SQL + " WHERE paper_oparl = :k "
                          "ORDER BY session_date NULLS LAST, pair_id",
                          {"k": paper_key})

    def pairs_by_status(self, status: str) -> list:
        """The per-stage work set: pairs at ``status`` (the resume
        ledger), each row carrying the composite ``pair_key``."""
        return self.query(_PAIR_ROW_SQL + " WHERE status = :s "
                          "ORDER BY pair_id", {"s": status})

    def pair_counts_by_status(self) -> dict[str, int]:
        rows = self.query(
            "SELECT status, COUNT(*) AS n FROM kg_pairs GROUP BY status")
        return {r["status"]: r["n"] for r in rows}

    # ------------------------------------------------------------------
    # documents
    # ------------------------------------------------------------------
    def upsert_document(self, pair_key: str, doc: dict[str, Any]) -> None:
        """Insert or update the pair's document entry on
        ``(pair, doc_key)``.

        ``doc_id``/``filename``/``name`` are NOT persisted — the pg
        schema keeps only (pair, file, role, verify_note) and stages get
        document identity from the live ``File`` join in
        ``documents_for_pair`` (sqlite persisted them as a snapshot;
        File is the same authoritative source rows were derived from).
        ``verify_note`` is written via ``set_verify_note`` only."""
        doc_key = _norm_doc_key(doc.get("doc_key"))
        values = {
            "pid": self.pair_id(pair_key),
            "fsid": self.file_sid(doc_key),
            "role": doc.get("role") or "attachment",
        }
        self._write(
            """
            INSERT INTO kg_pair_documents (pair_id, file_sid, role)
            VALUES (:pid, :fsid, :role)
            ON CONFLICT (pair_id, file_sid, role) DO NOTHING
            """, values)

    def documents_for_pair(self, pair_key: str) -> list:
        return self.query(
            """
            SELECT pd.pair_id, pd.file_sid, pd.role, pd.verify_note,
                   f."oparlKey" AS doc_key, f."oparlId" AS doc_id,
                   f.filename AS filename, f.name AS name
            FROM kg_pair_documents pd
            JOIN "File" f ON f.sid = pd.file_sid
            WHERE pd.pair_id = :pid
            ORDER BY pd.role, f."oparlKey"
            """, {"pid": self.pair_id(pair_key)})

    def upsert_file_meta(self, pair_key: str, doc_key: str,
                         chunk_count: int) -> None:
        self._write(
            """
            INSERT INTO kg_file_meta (file_sid, chunk_count)
            VALUES (:fsid, :cc)
            ON CONFLICT (file_sid) DO UPDATE SET
                chunk_count = EXCLUDED.chunk_count
            """, {"fsid": self.file_sid(doc_key), "cc": int(chunk_count)})

    # ------------------------------------------------------------------
    # tags — routed to the unified assignment store (the tag authority;
    # the SQLite prototype tables carry no pg counterpart by design)
    # ------------------------------------------------------------------
    def _tag_manager(self, item_table: str = "File"):
        """Lazy TagManager on this store's engine (singleton per item
        table and store instance)."""
        cached = getattr(self, "_tagmanagers", None)
        if cached is None:
            cached = self._tagmanagers = {}
        tm = cached.get(item_table)
        if tm is None:
            from src.update.pgTagMgr import TagManager

            tm = TagManager(item_table, engine=self.engine)
            cached[item_table] = tm
        return tm

    def publish_file_tag(self, oparl_key: str, tag: str, confidence: float,
                         qualifier: str | None, provenance: str | None,
                         item_table: str = "File") -> bool:
        """Publish ONE file-tags scheme assignment into the unified store
        (registry pair validation applied; first-wins on the stable key).
        Unresolved documents and pair-invalid writes are recorded in the
        stage counters (``tag_unresolved``/``tag_rejects``) and are NOT
        published — mirroring the shipped ``kgMigrate.import_tags``."""
        tm = self._tag_manager(item_table)
        sid = self.maybe_file_sid(oparl_key)
        if sid is None:
            self.tag_unresolved.append(oparl_key)
            return False
        source = provenance or "sysone"
        try:
            tm.add_tags(
                oparl_key, [tag],
                scheme="file-tags",
                source=("llm-kg" if source != "sysone" else "sysone"),
                confidence=float(confidence),
                qualifier=qualifier,
                store_only=True,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            self.tag_rejects.append(f"{oparl_key}/{tag}: {exc}")
            log.warning("tag associate failed for %s: %s", oparl_key, exc)
            return False

    def upsert_tag(self, tag: str, description: str) -> None:
        """Vocabulary registration is registry-authoritative; concept rows
        are created on demand by ``add_tags``. Kept as a no-op so the
        stage call sites stay shaped like the SQLite era."""
        return None

    def upsert_qualifier(self, tag: str, qualifier: str,
                         description: str) -> None:
        """Qualifier vocabulary lives in the registry (``validate_pair``);
        nothing to store. Kept for call-site compatibility."""
        return None

    def tags(self) -> list:
        """No local tag table remains; consumers derive the vocabulary
        from the registry/spec (see kgVocab)."""
        return []

    def qualifiers(self) -> list:
        return []

    def upsert_file_tag(self, doc_key: str, tag: str, confidence: float,
                        qualifier: str | None, provenance: str | None,
                        item_table: str = "File") -> None:
        self.publish_file_tag(doc_key, tag, confidence, qualifier,
                              provenance, item_table)

    def upsert_doc_qualifier(self, doc_key: str, tag: str, qualifier: str,
                             confidence: float, provenance: str | None,
                             allowed: dict[str, set[str]] | None = None,
                             item_table: str = "File") -> bool:
        """Grounded qualifier write; with *allowed* (tag -> qualifiers)
        undefined pairs are dropped silently (stage reporting keeps the
        counters) — the unified store carries the qualifier on the
        assignment row."""
        if allowed is not None and qualifier not in allowed.get(tag, set()):
            return False
        ok = self.publish_file_tag(doc_key, tag, confidence, qualifier,
                                   provenance, item_table)
        return ok

    # ------------------------------------------------------------------
    # statements
    # ------------------------------------------------------------------
    def upsert_statement(self, pair_key: str, stage: str,
                         doc_key: str | None, fields_json: str) -> None:
        """Insert or update a statement row keyed
        ``(pair, stage, COALESCE(doc_sid, 0))``; the pair-level rows the
        stages emit keep ``doc_sid`` NULL (JSON payloads upstream stay
        bytes-compatible)."""
        doc_key = _norm_doc_key(doc_key)
        self._write(
            """
            INSERT INTO kg_statements (pair_id, stage, doc_sid, fields_json)
            VALUES (:pid, :stage, CAST(:doc_sid AS INTEGER),
                    CAST(:fields AS jsonb))
            ON CONFLICT (pair_id, stage, COALESCE(doc_sid, 0)) DO UPDATE SET
                fields_json = EXCLUDED.fields_json,
                updated_at  = now()
            """,
            {"pid": self.pair_id(pair_key), "stage": stage,
             "doc_sid": self.maybe_file_sid(doc_key),
             "fields": fields_json})

    def statements_for_pair(self, pair_key: str, stages: list[str]) -> list:
        marks = ", ".join(f":s{i}" for i in range(len(stages)))
        rows = self.query(
            "SELECT stage, doc_sid, fields_json FROM kg_statements "
            f"WHERE pair_id = :pid AND stage IN ({marks})",
            {"pid": self.pair_id(pair_key),
             **{f"s{i}": s for i, s in enumerate(stages)}})
        # caller-order preserved (first list entry = highest preference)
        order = {s: i for i, s in enumerate(stages)}
        out = [{"stage": r["stage"], "fields_json": r["fields_json"]}
               for r in rows if r["stage"] in order]
        out.sort(key=lambda r: order[r["stage"]])
        return out

    def all_statements(self, stages: list[str]) -> list:
        """All statement rows across pairs for the given stage list —
        pair_key composite, stage, fields (pg JSONB rows deserialize to
        dicts)."""
        marks = ", ".join(f":s{i}" for i in range(len(stages)))
        return self.query(
            f"""
            SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key,
                   ks.stage, ks.fields_json
            FROM kg_statements ks
            JOIN kg_pairs sp ON sp.pair_id = ks.pair_id
            WHERE ks.stage IN ({marks})
            ORDER BY ks.pair_id, ks.stage
            """,
            {f"s{i}": s for i, s in enumerate(stages)})

    def grounding_pair_keys(self) -> set[str]:
        return {
            r["pair_key"] for r in self.query(
                """
                SELECT sp.paper_oparl || '|' || sp.meeting_oparl AS pair_key
                FROM kg_statements ks
                JOIN kg_pairs sp ON sp.pair_id = ks.pair_id
                WHERE ks.stage = 'grounding'
                """)
        }

    def replace_statement_fields(self, pair_key: str, stage: str,
                                 fields: dict) -> None:
        """Rewrite the pair-level statement fields JSON in place (used by
        the failure-flagging stage: flagged values blanked)."""
        self._write(
            """
            UPDATE kg_statements SET fields_json = CAST(:fields AS jsonb),
                   updated_at = now()
            WHERE pair_id = :pid AND stage = :stage AND COALESCE(doc_sid, 0) = 0
            """, {"pid": self.pair_id(pair_key), "stage": stage,
                  "fields": json.dumps(fields, ensure_ascii=False)})

    def upsert_crosscheck(self, pair_key: str, verdict: str,
                          reason: str | None) -> None:
        self._write(
            """
            INSERT INTO kg_crosschecks (pair_id, verdict, reason)
            VALUES (:pid, :v, :r)
            ON CONFLICT (pair_id) DO UPDATE SET
                verdict = EXCLUDED.verdict, reason = EXCLUDED.reason,
                updated_at = now()
            """, {"pid": self.pair_id(pair_key), "v": verdict, "r": reason})

    # ------------------------------------------------------------------
    # grounding records (materialized in place by the extraction stage)
    # ------------------------------------------------------------------
    def grounding_anchor(self, pair_key: str) -> int | None:
        """Anchor resolution (response doc first, else first attached
        document) rendered from ``kg_pair_documents``."""
        rows = self.query(
            "SELECT f.sid, f.\"oparlKey\" FROM kg_pair_documents pd "
            'JOIN "File" f ON f.sid = pd.file_sid WHERE pd.pair_id = :pid '
            "ORDER BY CASE pd.role WHEN 'response' THEN 0 ELSE 1 END, "
            "pd.file_sid", {"pid": self.pair_id(pair_key)})
        return int(rows[0]["sid"]) if rows else None

    def upsert_grounding(self, pair_key: str, facts: dict,
                         file_sid: int | None = None) -> dict:
        """Validate + materialize one ``kg_groundings`` record for the
        pair (registry vocabulary; invented keys dropped with a log
        entry; an empty validated bag is rejected and counted)."""
        from src.schema import validate_grounding_facts

        checked = validate_grounding_facts(facts, strict=False)
        if not checked:
            raise ValueError(
                f"grounding facts empty after vocabulary validation "
                f"(pair={pair_key!r})")
        anchor = self.grounding_anchor(pair_key) \
            if file_sid is None else file_sid
        self._write(
            """
            INSERT INTO kg_groundings (pair_id, file_sid, facts_json)
            VALUES (:pid, :fsid, CAST(:facts AS jsonb))
            ON CONFLICT (pair_id) DO UPDATE SET
                file_sid = EXCLUDED.file_sid,
                facts_json = EXCLUDED.facts_json, updated_at = now()
            """, {"pid": self.pair_id(pair_key), "fsid": anchor,
                  "facts": json.dumps(checked, ensure_ascii=False)})
        return {"file_sid": anchor, "facts": checked}

    def has_grounding(self, pair_key: str) -> bool:
        return self.query_one(
            "SELECT 1 FROM kg_groundings WHERE pair_id = :pid",
            {"pid": self.pair_id(pair_key)}) is not None

    # ------------------------------------------------------------------
    # per-stage cursor (kg_ingestion_runs — written by the stages)
    # ------------------------------------------------------------------
    def record_stage_run(self, stage: str, status: str,
                         count: int) -> None:
        self._write(
            """
            INSERT INTO kg_ingestion_runs (stage, last_status, last_count)
            VALUES (:stage, :status, :count)
            ON CONFLICT (stage) DO UPDATE SET
                last_synced_at = now(), last_status = EXCLUDED.last_status,
                last_count = EXCLUDED.last_count
            """, {"stage": stage, "status": status, "count": int(count)})

    # ------------------------------------------------------------------
    # summary reporting
    # ------------------------------------------------------------------
    def chunk_distribution(self) -> dict[str, int]:
        """Histogram of chunk counts for the statistics report."""
        rows = self.query(
            """
            SELECT CASE WHEN chunk_count <= 5 THEN '<=5'
                        ELSE '>5' END AS bucket, COUNT(*) AS n
            FROM kg_file_meta GROUP BY bucket
            """)
        return {r["bucket"]: r["n"] for r in rows}

    # ------------------------------------------------------------------
    # internal sid resolvers (cached)
    # ------------------------------------------------------------------
    def _resolve_paper_sid(self, paper_key: str) -> int:
        row = self.query_one(
            'SELECT sid FROM "Paper" WHERE "oparlId" = :k', {"k": paper_key})
        if row is None:
            raise RuntimeError(
                f"kg store: paper not resolvable (paper_key={paper_key!r})")
        return int(row["sid"])

    def _resolve_meeting_sid(self, meeting_key: str) -> int:
        row = self.query_one(
            'SELECT sid FROM "Meeting" WHERE "oparlId" = :k',
            {"k": meeting_key})
        if row is None:
            raise RuntimeError(
                f"kg store: meeting not resolvable (meeting_key="
                f"{meeting_key!r})")
        return int(row["sid"])


_PAIR_ROW_SQL = (
    "SELECT pair_id, paper_oparl, meeting_oparl, "
    "paper_oparl || '|' || meeting_oparl AS pair_key, "
    "paper_oparl AS paper_key, meeting_oparl AS meeting_key, "
    "session_date::text AS meeting_date, request_type, outcome, "
    "outcome_confidence AS confidence, outcome_signal AS signal, "
    "pre_stage, status "
    "FROM kg_pairs ")


def _split_pair_key(pair_key: str) -> tuple[str, str]:
    paper, meeting = pair_key.split("|", 1)
    return paper, meeting


def _norm_doc_key(doc_key: str | None) -> str:
    """SQLite stores treated NULLs as distinct in PKs — normalize
    None/'' to the pair-level sentinel; pg carries doc_sid NULL."""
    return "" if doc_key in (None, "") else doc_key


# ----------------------------------------------------------------------
# Legacy SQLite prototype store (reader for kgMigrate --import-sqlite)
# ----------------------------------------------------------------------

_SQL_SCHEMA = """
CREATE TABLE IF NOT EXISTS pairs (
    pair_key     TEXT PRIMARY KEY,   -- <paper_oparl_id>|<meeting_oparl_id>
    paper_key    TEXT NOT NULL,
    meeting_key  TEXT NOT NULL,
    meeting_date TEXT,
    request_type TEXT,
    outcome      TEXT,
    confidence   REAL,
    signal       TEXT,               -- tier that decided: column|regex|vector|llm
    status       TEXT NOT NULL DEFAULT 'identified',
    UNIQUE (paper_key, meeting_key)
);

CREATE TABLE IF NOT EXISTS pair_documents (
    pair_key  TEXT NOT NULL,
    doc_key   TEXT NOT NULL,        -- oparl id
    doc_id    TEXT,
    filename  TEXT,
    name      TEXT,
    role      TEXT,                 -- request|modification|response|attachment
    PRIMARY KEY (pair_key, doc_key)
);

CREATE TABLE IF NOT EXISTS file_meta (
    pair_key   TEXT NOT NULL,
    doc_key    TEXT NOT NULL,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (pair_key, doc_key)
);

CREATE TABLE IF NOT EXISTS tags (
    tag         TEXT PRIMARY KEY,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_tags (
    doc_key    TEXT NOT NULL,
    tag        TEXT NOT NULL,
    confidence REAL NOT NULL,
    qualifier  TEXT,
    provenance TEXT,
    PRIMARY KEY (doc_key, tag)
);

CREATE TABLE IF NOT EXISTS qualifiers (
    tag        TEXT NOT NULL,
    qualifier  TEXT NOT NULL,
    description TEXT NOT NULL,
    PRIMARY KEY (tag, qualifier)
);

CREATE TABLE IF NOT EXISTS doc_qualifiers (
    doc_key    TEXT NOT NULL,
    tag        TEXT NOT NULL,
    qualifier  TEXT NOT NULL,
    confidence REAL NOT NULL,
    provenance TEXT,
    PRIMARY KEY (doc_key, tag, qualifier),
    FOREIGN KEY (tag, qualifier) REFERENCES qualifiers (tag, qualifier)
);

CREATE TABLE IF NOT EXISTS statements (
    pair_key      TEXT NOT NULL,
    stage         TEXT NOT NULL,    -- request|response
    doc_key       TEXT,
    fields_json   TEXT NOT NULL,
    PRIMARY KEY (pair_key, stage, doc_key)
);

CREATE TABLE IF NOT EXISTS crosschecks (
    pair_key TEXT PRIMARY KEY,
    verdict  TEXT NOT NULL,         -- passed|failed
    reason   TEXT
);

CREATE TABLE IF NOT EXISTS pair_links (
    prev_pair_key TEXT NOT NULL,
    next_pair_key TEXT NOT NULL,
    relation      TEXT NOT NULL,    -- 'next'
    PRIMARY KEY (prev_pair_key, next_pair_key)
);
"""


class SqliteStore:
    """The retired SQLite prototype store — source reader for the legacy
    backfill (``kgMigrate --import-sqlite``) and用力 test fixtures. Not used
    by the active kg pipeline anymore."""

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=120.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SQL_SCHEMA)
        self.conn.execute("PRAGMA busy_timeout = 300000")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.ensure_verify_note()

    def close(self) -> None:
        self.conn.close()

    def ensure_pre_stage(self) -> None:
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(pairs)")]
        if "pre_stage" not in cols:
            self.conn.execute(
                "ALTER TABLE pairs ADD COLUMN pre_stage INTEGER NOT NULL DEFAULT 0"
            )
            self.conn.commit()

    def ensure_verify_note(self) -> None:
        cols = [r[1] for r in self.conn.execute(
            "PRAGMA table_info(pair_documents)")]
        if "verify_note" not in cols:
            self.conn.execute(
                "ALTER TABLE pair_documents ADD COLUMN verify_note TEXT"
            )
            self.conn.commit()

    def upsert_pair(self, **kw: Any) -> None:
        values = {
            "pair_key": kw["pair_key"],
            "paper_key": kw["paper_key"],
            "meeting_key": kw["meeting_key"],
            "meeting_date": kw.get("meeting_date"),
            "request_type": kw.get("request_type"),
            "outcome": kw.get("outcome"),
            "confidence": kw.get("confidence"),
            "signal": kw.get("signal"),
            "status": kw.get("status"),
        }
        self.conn.execute(
            """
            INSERT INTO pairs (pair_key, paper_key, meeting_key, meeting_date,
                               request_type, outcome, confidence, signal, status)
            VALUES (:pair_key, :paper_key, :meeting_key, :meeting_date,
                    :request_type, :outcome, :confidence, :signal,
                    COALESCE(:status, 'identified'))
            ON CONFLICT (pair_key) DO UPDATE SET
                meeting_date = COALESCE(excluded.meeting_date, pairs.meeting_date),
                request_type = COALESCE(excluded.request_type, pairs.request_type),
                outcome      = COALESCE(excluded.outcome, pairs.outcome),
                confidence   = COALESCE(excluded.confidence, pairs.confidence),
                signal       = COALESCE(excluded.signal, pairs.signal)
            """,
            values,
        )

    def set_pair_status(self, pair_key: str, status: str) -> None:
        self.conn.execute(
            "UPDATE pairs SET status = ? WHERE pair_key = ?",
            (status, pair_key),
        )

    def get_pair(self, pair_key: str):
        return self.conn.execute(
            "SELECT * FROM pairs WHERE pair_key = ?", (pair_key,)
        ).fetchone()

    def set_verify_note(self, pair_key: str, doc_key: str, note: str) -> None:
        self.conn.execute(
            "UPDATE pair_documents SET verify_note = ? "
            "WHERE pair_key = ? AND doc_key = ?",
            (note, pair_key, doc_key),
        )

    def set_pre_stage(self, pair_key: str) -> None:
        self.conn.execute(
            "UPDATE pairs SET pre_stage = 1 WHERE pair_key = ?", (pair_key,)
        )

    def upsert_link(self, prev_key: str, next_key: str, relation: str = "next") -> None:
        self.conn.execute(
            """
            INSERT INTO pair_links (prev_pair_key, next_pair_key, relation)
            VALUES (?, ?, ?)
            ON CONFLICT (prev_pair_key, next_pair_key) DO UPDATE SET
                relation = excluded.relation
            """,
            (prev_key, next_key, relation),
        )

    def paper_chains(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT paper_key, COUNT(*) AS n FROM pairs
            GROUP BY paper_key HAVING n > 1
            """
        ).fetchall()

    def paper_pairs(self, paper_key: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM pairs WHERE paper_key = ? "
            "ORDER BY meeting_date, pair_key",
            (paper_key,),
        ).fetchall()

    def pairs_by_status(self, status: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM pairs WHERE status = ?", (status,)
        ).fetchall()

    def pair_counts_by_status(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM pairs GROUP BY status"
        ).fetchall()
        return {r["status"]: r["n"] for r in rows}

    def upsert_document(self, pair_key: str, doc: dict[str, Any]) -> None:
        values = {
            "pair_key": pair_key,
            "doc_key": doc.get("doc_key"),
            "doc_id": doc.get("doc_id"),
            "filename": doc.get("filename"),
            "name": doc.get("name"),
            "role": doc.get("role"),
        }
        self.conn.execute(
            """
            INSERT INTO pair_documents (pair_key, doc_key, doc_id, filename,
                                        name, role)
            VALUES (:pair_key, :doc_key, :doc_id, :filename, :name, :role)
            ON CONFLICT (pair_key, doc_key) DO UPDATE SET
                doc_id   = COALESCE(excluded.doc_id, pair_documents.doc_id),
                filename = COALESCE(excluded.filename, pair_documents.filename),
                name     = COALESCE(excluded.name, pair_documents.name),
                role     = COALESCE(excluded.role, pair_documents.role)
            """,
            values,
        )

    def documents_for_pair(self, pair_key: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM pair_documents WHERE pair_key = ? "
            "ORDER BY role, doc_key",
            (pair_key,),
        ).fetchall()

    def upsert_file_meta(self, pair_key: str, doc_key: str, chunk_count: int) -> None:
        self.conn.execute(
            """
            INSERT INTO file_meta (pair_key, doc_key, chunk_count)
            VALUES (?, ?, ?)
            ON CONFLICT (pair_key, doc_key) DO UPDATE SET
                chunk_count = excluded.chunk_count
            """,
            (pair_key, doc_key, chunk_count),
        )

    def upsert_tag(self, tag: str, description: str) -> None:
        self.conn.execute(
            "INSERT INTO tags (tag, description) VALUES (?, ?) "
            "ON CONFLICT (tag) DO UPDATE SET description = excluded.description",
            (tag, description),
        )

    def tags(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM tags ORDER BY tag").fetchall()

    def upsert_file_tag(self, doc_key: str, tag: str, confidence: float,
                        qualifier: str | None, provenance: str | None) -> None:
        self.conn.execute(
            """
            INSERT INTO file_tags (doc_key, tag, confidence, qualifier, provenance)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (doc_key, tag) DO UPDATE SET
                confidence = excluded.confidence,
                qualifier  = excluded.qualifier,
                provenance = excluded.provenance
            """,
            (doc_key, tag, confidence, qualifier, provenance),
        )

    def upsert_qualifier(self, tag: str, qualifier: str, description: str) -> None:
        self.conn.execute(
            """
            INSERT INTO qualifiers (tag, qualifier, description)
            VALUES (?, ?, ?)
            ON CONFLICT (tag, qualifier) DO UPDATE SET
                description = excluded.description
            """,
            (tag, qualifier, description),
        )

    def qualifiers(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM qualifiers ORDER BY tag, qualifier").fetchall()

    def upsert_doc_qualifier(self, doc_key: str, tag: str, qualifier: str,
                             confidence: float, provenance: str | None,
                             allowed: dict[str, set[str]] | None = None) -> bool:
        if allowed is not None and qualifier not in allowed.get(tag, set()):
            return False
        self.conn.execute(
            """
            INSERT INTO doc_qualifiers (doc_key, tag, qualifier, confidence, provenance)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (doc_key, tag, qualifier) DO UPDATE SET
                confidence = excluded.confidence,
                provenance = excluded.provenance
            """,
            (doc_key, tag, qualifier, confidence, provenance),
        )
        return True

    def upsert_statement(self, pair_key: str, stage: str,
                         doc_key: str | None, fields_json: str) -> None:
        doc_key = doc_key or ""
        self.conn.execute(
            """
            INSERT INTO statements (pair_key, stage, doc_key, fields_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (pair_key, stage, doc_key) DO UPDATE SET
                fields_json = excluded.fields_json
            """,
            (pair_key, stage, doc_key, fields_json),
        )

    def upsert_crosscheck(self, pair_key: str, verdict: str,
                          reason: str | None) -> None:
        self.conn.execute(
            """
            INSERT INTO crosschecks (pair_key, verdict, reason)
            VALUES (?, ?, ?)
            ON CONFLICT (pair_key) DO UPDATE SET
                verdict = excluded.verdict, reason = excluded.reason
            """,
            (pair_key, verdict, reason),
        )

    def all_statements(self, stages: list[str]) -> list:
        """Legacy reader for the grounding backfill: raw statement rows
        (fields_json carries the string — the caller normalizes)."""
        marks = ", ".join("?" for _ in stages)
        return self.conn.execute(
            f"SELECT pair_key, stage, fields_json FROM statements "
            f"WHERE stage IN ({marks}) ORDER BY pair_key, stage", stages
        ).fetchall()

    def grounding_pair_keys(self) -> set[str]:
        return {
            r[0] for r in self.conn.execute(
                "SELECT DISTINCT pair_key FROM statements "
                "WHERE stage = 'grounding'").fetchall()
        }

    def has_grounding(self, pair_key: str) -> bool:
        """Legacy surface used by the grounding backfill on a retired
        SQLite store: grounding rows exist as stage='grounding' rows."""
        return self.conn.execute(
            "SELECT 1 FROM statements WHERE pair_key = ? AND stage = 'grounding'",
            (pair_key,),
        ).fetchone() is not None

    def chunk_distribution(self) -> dict[str, int]:
        rows = self.conn.execute(
            """
            SELECT CASE WHEN chunk_count <= 5 THEN '<=5'
                        ELSE '>5' END AS bucket, COUNT(*) AS n
            FROM file_meta GROUP BY bucket
            """
        ).fetchall()
        return {r["bucket"]: r["n"] for r in rows}

    def commit(self) -> None:
        self.conn.commit()
