"""Integration tests for the kgMigrate tag + grounding phases
(change: kg-tuning-import).

Fixture-based: a temp ``KgStore`` (tmp_path) plus a synthetic
``test_kgmig_*`` item table exercise publish/gate/idempotency of the tag
phase and the grounding phase against the live PostgreSQL. The grounding
phase tests borrow one real ``kg_pairs`` row and are cleaned up (the
``kg_groundings`` table is new; deleted rows restore the empty state).
"""

from __future__ import annotations

import inspect
import json

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, text

from src import db
from src.kg.kgMigrate import (
    ensure_ddl,
    import_groundings,
    import_tags,
    tag_source_profile,
    verify_grounding_counts,
    verify_tag_counts,
)
from src.kg.kgStore import _DDL, SqliteStore as KgStore
from src.update import tagAssignments as TA
from src.update.pgTagMgr import TagManager

pytestmark = pytest.mark.integration

ITEM = "test_kgmig_file"
KEY1 = "oparl:kgmig-a"
KEY2 = "oparl:kgmig-b"
KEY3 = "oparl:kgmig-c"
KEY_MISSING = "oparl:kgmig-missing"
KEY_VOID = "oparl:kgmig-void"


@pytest.fixture(scope="module")
def engine():
    eng = db.get_engine()
    ensure_ddl(eng)  # kg_groundings must exist for the grounding tests
    yield eng
    eng.dispose()


@pytest.fixture()
def item_table(engine):
    """Synthetic File-like item table (created before TagManager)."""
    meta = MetaData()
    tbl = Table(
        ITEM, meta,
        Column("sid", Integer, primary_key=True),
        Column("oparlKey", String(500), nullable=False),
    )
    with engine.begin() as conn:
        # interrupted prior runs must not leak rows into this fixture
        conn.execute(text(
            f"DELETE FROM {TA.STORE_TABLE} WHERE from_uid LIKE :p"),
            {"p": f"{ITEM}%"})
    meta.drop_all(engine, checkfirst=True)
    meta.create_all(engine, checkfirst=True)
    with engine.begin() as conn:
        conn.execute(tbl.insert().values(sid=900001, oparlKey=KEY1))
        conn.execute(tbl.insert().values(sid=900002, oparlKey=KEY2))
        conn.execute(tbl.insert().values(sid=900003, oparlKey=KEY3))
    yield tbl
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM {TA.STORE_TABLE} WHERE from_uid LIKE :p"),
                     {"p": f"{ITEM}%"})
        for t in (f"{ITEM}_tags_assoc", f"{ITEM}_tags", ITEM):
            conn.execute(text(f'DROP TABLE IF EXISTS "{t}"'))


@pytest.fixture()
def store(tmp_path, item_table):
    kg = KgStore(str(tmp_path / "kg_fixtures.sqlite"))
    kg.upsert_tag("Mobility", "fixture")
    kg.upsert_tag("Building Construction", "fixture")
    kg.upsert_file_tag(KEY1, "Mobility", 0.9, None, "sysone")
    kg.upsert_file_tag(KEY1, "Building Construction", 0.8, "Sanierung", "sysone")
    kg.upsert_file_tag(KEY2, "Mobility", 0.7, None, "llm")
    # illegal pair (registry broader links) on its own doc_key row:
    # rejected at write time; file_tags PK is (doc_key, tag) so this must
    # not share the KEY1/Building-Construction row
    kg.upsert_file_tag(KEY3, "Building Construction", 0.99, "Ausbau", "sysone")
    # unresolved document: skipped, reported by the gate
    kg.upsert_file_tag(KEY_MISSING, "Mobility", 1.0, None, "sysone")
    yield kg
    kg.close()


def _store_rows(engine):
    with engine.connect() as conn:
        return conn.execute(text(
            f"SELECT from_oparl_key, l.label, a.qualifier_uri FROM {TA.STORE_TABLE} a"
            f" LEFT JOIN {TA.LABELS_TABLE} l ON l.uri = a.concept_uri"
            " WHERE a.reltype = 'Tag' AND a.from_uid LIKE :p ORDER BY 1, 2"
        ), {"p": f"{ITEM}%"}).all()


class TestTagPhase:

    def test_publish_gate_and_idempotency(self, engine, item_table, store):
        with engine.connect() as pg:
            versions = {}
            counts = {"writes": {}}
            import_tags(pg, store, counts, versions, item_table=ITEM)
            verify_tag_counts(pg, store, counts, None, item_table=ITEM)

            rows = _store_rows(engine)
            assert len(rows) == 3
            by_key = {(r[0], r[1]): r[2] for r in rows}
            assert by_key[(KEY1, "Building Construction")] == \
                "https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionSanierung"
            assert by_key[(KEY2, "Mobility")] is None
            w = counts["writes"]
            assert w["kg_tags_assoc"] == 3  # issued source rows
            assert w["kg_tags_new_rows"] == 3
            assert w["kg_tags_unresolved"] == 1
            assert w["kg_qualifiers_rejected"] == 1  # Ausbau rejected
            gate = counts["tag_gate"]
            assert gate["expected"] == 3 and gate["have"] == 3
            assert gate["missing_total"] == 0
            assert gate["source_rows"] == 5
            assert gate["pair_invalid"] == 1
            assert gate["unresolved_docs"] == 1

            # re-run: first-wins — no new store rows, gate stays green
            counts2 = {"writes": {}}
            import_tags(pg, store, counts2, versions, item_table=ITEM)
            verify_tag_counts(pg, store, counts2, None, item_table=ITEM)
            assert len(_store_rows(engine)) == 3
            assert counts2["writes"]["kg_tags_new_rows"] == 0
            assert counts2["tag_gate"]["missing_total"] == 0

    def test_gate_fails_on_deficit(self, engine, item_table, store):
        with engine.connect() as pg:
            counts = {"writes": {}}
            import_tags(pg, store, counts, {}, item_table=ITEM)
            with engine.begin() as conn:
                conn.execute(text(
                    f"DELETE FROM {TA.STORE_TABLE} WHERE from_uid LIKE :p "
                    'AND from_oparl_key = :k'), {"p": f"{ITEM}%", "k": KEY2})
            with pytest.raises(RuntimeError, match="tag verification failed"):
                verify_tag_counts(pg, store, counts, None, item_table=ITEM)

    def test_source_profile_counts_deferrals(self, engine, item_table, store):
        with engine.connect() as pg:
            profile = tag_source_profile(pg, store, item_table=ITEM)
        assert profile["pair_invalid"] == 1
        assert profile["unresolved_docs"] >= 1
        assert profile["distinct_keys"] == 4  # 3 resolvable + KEY_MISSING


class TestMirrorRetirement:

    def test_ddl_neither_creates_nor_mentions_active_mirrors(self):
        joined = "\n".join(_DDL).lower()
        for t in ("kg_tags", "kg_qualifiers", "kg_doc_qualifiers"):
            assert f"create table if not exists {t}" not in joined
        src_text = inspect.getsource(
            __import__("src.kg.kgMigrate", fromlist=["_DDL"]))
        assert "tag_retired" in src_text  # retirement note preserved


@pytest.fixture()
def ground_pair(engine):
    """One real (pair_id, pair_key) plus real file keys for anchors."""
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT pair_id, paper_oparl || '|' || meeting_oparl AS pk"
            " FROM kg_pairs LIMIT 1")).first()
        files = [r[0] for r in conn.execute(
            text('SELECT "oparlKey" FROM "File" LIMIT 2')).all()]
    yield {"pair_id": row[0], "pair_key": row[1], "file_a": files[0],
           "file_b": files[1]}
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM kg_groundings WHERE pair_id = :p"),
                     {"p": row[0]})


@pytest.fixture()
def ground_store(store, ground_pair):
    """Stage one grounding fact bag + a response-role anchor document."""
    store.conn.execute(
        "INSERT OR REPLACE INTO pair_documents (pair_key, doc_key, role)"
        " VALUES (?, ?, 'response')", (ground_pair["pair_key"], ground_pair["file_a"]))
    store.upsert_statement(
        ground_pair["pair_key"], "grounding", None,
        json.dumps({"topic": "fixture topic", "author": "fixture author",
                    "budget_line": "invented",
                    "provenance": {"stage": "kg-statements",
                                   "method": "kg-grounding-fold-v1",
                                   "confidence": 0.7, "updated_at": "2026-12-02"}}))
    return store


def _groundings(engine, pair_id):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT file_sid, facts_json FROM kg_groundings WHERE pair_id = :p"),
            {"p": pair_id}).all()


class TestGroundingPhase:

    def test_fold_anchor_idempotency(self, engine, item_table, store,
                                     ground_pair, ground_store):
        with engine.connect() as pg:
            counts = {"writes": {}}
            import_groundings(pg, store, counts)
            verify_grounding_counts(pg, store, counts, None)
            rows = _groundings(engine, ground_pair["pair_id"])
            assert len(rows) == 1
            fsid, facts = rows[0]
            with engine.connect() as conn:
                expected_sid = conn.execute(
                    text('SELECT sid FROM "File" WHERE "oparlKey" = :k'),
                    {"k": ground_pair["file_a"]}).scalar()
            assert fsid == expected_sid  # response document anchor
            facts = rows[0][1]
            if isinstance(facts, str):  # psycopg2 returns JSONB as dict
                facts = json.loads(facts)
            assert facts["topic"] == "fixture topic"
            assert "budget_line" not in facts  # invented key dropped
            assert facts["provenance"]["method"] == "kg-grounding-fold-v1"
            assert counts["grounding_failures"] == 0

            # re-run: same single record, refreshed in place
            counts2 = {"writes": {}}
            import_groundings(pg, store, counts2)
            verify_grounding_counts(pg, store, counts2, None)
            assert len(_groundings(engine, ground_pair["pair_id"])) == 1

    def test_fallback_and_pair_only_anchor(self, engine, item_table, store,
                                           ground_pair, ground_store):
        with engine.connect() as pg:
            store.conn.execute(
                "UPDATE pair_documents SET role = 'request' WHERE pair_key = ?"
                " AND doc_key = ?", (ground_pair["pair_key"], ground_pair["file_a"]))
            store.conn.execute(
                "INSERT OR REPLACE INTO pair_documents (pair_key, doc_key, role)"
                " VALUES (?, ?, 'response')",
                (ground_pair["pair_key"], ground_pair["file_b"]))
            counts = {"writes": {}}
            import_groundings(pg, store, counts)
            rows = _groundings(engine, ground_pair["pair_id"])
            assert len(rows) == 1  # moved onto the new response anchor
            with engine.connect() as conn:
                sid_b = conn.execute(
                    text('SELECT sid FROM "File" WHERE "oparlKey" = :k'),
                    {"k": ground_pair["file_b"]}).scalar()
            assert rows[0][0] == sid_b

            # unresolvable anchor: record keeps the pair-only key
            store.conn.execute(
                "UPDATE pair_documents SET doc_key = ? WHERE pair_key = ?"
                " AND role = 'response'", (KEY_VOID, ground_pair["pair_key"]))
            counts2 = {"writes": {}}
            import_groundings(pg, store, counts2)
            rows = _groundings(engine, ground_pair["pair_id"])
            assert len(rows) == 1 and rows[0][0] is None
            assert counts2["grounding_pair_only"] == 1

    def test_invalid_bag_not_imported(self, engine, item_table, store,
                                      ground_pair, ground_store):
        with engine.connect() as pg:
            store.upsert_statement(
                ground_pair["pair_key"], "grounding", None,
                json.dumps({"budget_line": "invented"}))  # nothing valid remains
            counts = {"writes": {}}
            import_groundings(pg, store, counts)
            assert counts["grounding_failures"] == 1
            assert counts["grounding_expected"] == 0
            assert _groundings(engine, ground_pair["pair_id"]) == []
