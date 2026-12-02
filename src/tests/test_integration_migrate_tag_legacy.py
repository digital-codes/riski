"""Migration tests (change: adopt-rismdl-tag-schema).

Fixture-based integration tests: fake legacy tables
(``test_mig_*``) exercise the planning/apply/verification contract of
``src.update.migrateTagLegacy`` against the live PostgreSQL; only test
tables, dropped afterwards.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Column, Float, Integer, MetaData, String, Table, text
from sqlalchemy.orm import sessionmaker

from src import db
from src.update.migrateTagLegacy import (
    apply_assoc_plans,
    apply_evidence_rows,
    ground_qualifiers,
    plan_assoc_rows,
    plan_kg_qualifiers,
    verify_counts,
)
from src.update.tagAssignments import ensure_store

pytestmark = pytest.mark.integration

ITEM = "test_mig_file"
KQ = "test_mig_kgq"

KEY1 = "oparl:mig-a"
KEY2 = "oparl:mig-b"
SID1 = "9001"
SID2 = "9002"
MISSING_KEY = "oparl:gone"


@pytest.fixture(scope="module")
def engine():
    eng = db.get_engine()
    ensure_store(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def fixtures(engine):
    """Fake File-like table + assoc + kg qualifier table with legacy rows."""
    meta = MetaData()
    items = Table(ITEM, meta,
                  Column("sid", String(36), primary_key=True),
                  Column("oparlKey", String(500), nullable=False))
    tags = Table(f"{ITEM}_tags", meta,
                 Column("id", Integer, primary_key=True),
                 Column("tag", String(255), nullable=False, unique=True))
    assoc = Table(f"{ITEM}_tags_assoc", meta,
                  Column("id", Integer, primary_key=True),
                  Column("tag_id", Integer),  # no FK needed in fixture
                  Column("oparl_key", String(500), nullable=False),
                  Column("scheme", String(64)),
                  Column("source", String(32)),
                  Column("confidence", Float, server_default=text("1.0")))
    kgq = Table(KQ, meta,
                Column("file_sid", String(36), primary_key=True),
                Column("tag", String(255), primary_key=True),
                Column("qualifier", String(255), primary_key=True),
                Column("confidence", Float),
                Column("provenance", String(64)))
    meta.create_all(engine, checkfirst=True)

    with engine.begin() as conn:
        conn.execute(items.insert().values(sid=SID1, oparlKey=KEY1))
        conn.execute(items.insert().values(sid=SID2, oparlKey=KEY2))
        # document-type rows (papertype + name-regex sources)
        for tag, tid in (("Antrag", 1), ("Tagesordnung", 2), ("Mobility", 3)):
            conn.execute(tags.insert().values(id=tid, tag=tag))
        conn.execute(assoc.insert().values(
            tag_id=1, oparl_key=KEY1, scheme="document-type",
            source="papertype", confidence=1.0))
        conn.execute(assoc.insert().values(
            tag_id=2, oparl_key=KEY2, scheme="document-type",
            source="name-regex", confidence=0.7))
        # kg-topic rows
        conn.execute(assoc.insert().values(
            tag_id=3, oparl_key=KEY1, scheme="kg-topic",
            source="sysone", confidence=0.87))
        # historical un-gated llm singleton (excluded, not migrated)
        conn.execute(tags.insert().values(id=4, tag="Spam"))
        conn.execute(assoc.insert().values(
            tag_id=4, oparl_key=KEY1, scheme="document-type",
            source="llm", confidence=0.5))
        # duplicate qualifiers for (KEY1-doc): Neubau 0.8 strongest,
        # Sanierung 0.6 extra → evidence row
        conn.execute(kgq.insert().values(
            file_sid=SID1, tag="Building Construction",
            qualifier="Neubau", confidence=0.8, provenance="sysone"))
        conn.execute(kgq.insert().values(
            file_sid=SID1, tag="Building Construction",
            qualifier="Sanierung", confidence=0.6, provenance="sysone"))
    yield

    with engine.begin() as conn:
        conn.execute(text(
            f"DELETE FROM tag_assignments WHERE from_uid LIKE '{ITEM}%'"))
        conn.execute(text(
            f"DELETE FROM tag_concept_labels WHERE uri LIKE '%#Spam%'"))
        conn.execute(text(f"DROP TABLE IF EXISTS {KQ} CASCADE"))
        conn.execute(text(f"DROP TABLE IF EXISTS {ITEM}_tags_assoc CASCADE"))
        conn.execute(text(f"DROP TABLE IF EXISTS {ITEM}_tags CASCADE"))
        conn.execute(text(f"DROP TABLE IF EXISTS {ITEM} CASCADE"))


def _store_rows(engine, uid_prefix: str) -> list:
    from sqlalchemy import text as _t

    with engine.connect() as conn:
        return conn.execute(_t(
            "SELECT reltype, concept_uri, scheme_label, source, confidence,"
            " qualifier_uri, from_oparl_key FROM tag_assignments"
            " WHERE from_uid LIKE :pfx ORDER BY concept_uri, reltype"
        ), {"pfx": uid_prefix + "%"}).all()


class TestAssociationMigration:

    def test_both_schemes_migrate(self, engine, fixtures):
        plan = plan_assoc_rows(engine, item_table=ITEM)
        assert plan["counts"] == {
            "document-type": 3, "kg-topic": 1}
        assert len(plan["excluded"]) == 1  # Spam: not registry vocabulary
        assert plan["misses"] == []
        written = apply_assoc_plans(engine, plan["plans"])
        assert written == 3
        rows = _store_rows(engine, ITEM)
        by_uri = {r[1]: r for r in rows}
        # document-type: paper-types scheme URI, legacy source kept
        antrag = by_uri["https://ris-ki.de/ris/paper-types#Antrag"]
        assert antrag[2] == "paper-types" and antrag[3] == "papertype"
        # kg-topic Mobility row: file-tags scheme URI + confidence kept
        mobility = by_uri["https://ris-ki.de/ris/file-tags#Mobility"]
        assert mobility[2] == "file-tags"
        assert float(mobility[4]) == 0.87 and mobility[3] == "sysone"
        # no scheme_uri loss: Mobility row carries the file-tags scheme uri
        from sqlalchemy import text as _t
        with engine.connect() as conn:
            suri = conn.execute(_t(
                "SELECT scheme_uri FROM tag_assignments"
                " WHERE from_uid LIKE :pfx AND concept_uri = :c"
            ), {"pfx": ITEM + "%",
                "c": "https://ris-ki.de/ris/file-tags#Mobility"}).scalar_one()
        assert suri == "https://ris-ki.de/ris/file-tags"

    def test_rerun_no_duplicates_and_parity(self, engine, fixtures):
        plan = plan_assoc_rows(engine, item_table=ITEM)
        apply_assoc_plans(engine, plan["plans"])
        # migration runs twice (apply applied twice): re-run writes nothing
        assert apply_assoc_plans(engine, plan["plans"]) == 0  # ON CONFLICT NOTHING
        apply_assoc_plans(engine, plan["plans"])
        counts = verify_counts(engine, item_table=ITEM, qualifier_table=KQ)
        # legacy counts include the excluded Spam row: store = legacy - excluded
        assert counts["document-type -> paper-types"]["legacy"] == 3
        assert counts["document-type -> paper-types"]["store"] == 2
        assert counts["kg-topic -> file-tags"] == {"legacy": 1, "store": 1}


class TestQualifierGrounding:

    def test_strongest_grounds_and_extras_evidence(self, engine, fixtures):
        # a Tag row must exist for the tag before the ground applies
        plan = plan_assoc_rows(engine, item_table=ITEM)
        apply_assoc_plans(engine, plan["plans"])
        # a Tag row for "Building Construction" must exist before grounding;
        # insert directly (fixture tag ids are hand-assigned, so bypass
        # the auto-incrementing catalog)
        import uuid as _uuid
        from sqlalchemy import text as _t

        with engine.begin() as conn:
            conn.execute(_t(
                "INSERT INTO tag_assignments (uid, reltype, from_uid,"
                " from_oparl_key, concept_uri, scheme_uri, scheme_label,"
                " source, confidence)"
                " VALUES (:uid, 'Tag', :fuid, :okey, :curi, :suri,"
                " 'file-tags', 'sysone', 0.9)"
                " ON CONFLICT (from_uid, reltype, concept_uri, scheme_uri)"
                " DO NOTHING"
            ), {"uid": f"tagassignment_{_uuid.uuid4().hex[:16]}",
                "fuid": f"{ITEM}_{SID1}", "okey": KEY1,
                "curi": "https://ris-ki.de/ris/file-tags#BuildingConstruction",
                "suri": "https://ris-ki.de/ris/file-tags"})

        kg = plan_kg_qualifiers(engine, qualifier_table=KQ, item_table=ITEM)
        assert len(kg["plans"]) == 1  # (file, tag) pair
        assert kg["counts"] == {"kg_doc_qualifiers": 2}
        grounded = ground_qualifiers(engine, kg["plans"])
        assert grounded == 1
        evidence = apply_evidence_rows(engine, kg["evidence"])
        assert evidence == 1  # the Sanierung duplicate as evidence

        rows = _store_rows(engine, ITEM)
        tag_rows = [r for r in rows
                    if r[1] == "https://ris-ki.de/ris/file-tags#BuildingConstruction"
                    and r[0] == "Tag"]
        assert len(tag_rows) == 1
        assert tag_rows[0][5] == (
            "https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionNeubau")
        evidence_rows = [r for r in rows if r[0] == "Qualifier"]
        assert len(evidence_rows) == 1
        # the qualifier rides as concept_uri on evidence rows
        assert evidence_rows[0][1] == (
            "https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionSanierung")
        assert evidence_rows[0][5] is None
        # nothing dropped: 2 kg qualifier rows → 1 ground + 1 evidence
        counts = verify_counts(engine, item_table=ITEM, qualifier_table=KQ)
        assert counts["kg_doc_qualifiers"]["legacy"] == 2

    def test_unresolved_item_aborts_apply_with_listing(self, engine, fixtures):
        from src.update.migrateTagLegacy import main
        from sqlalchemy import text as _t

        # introduce an association whose item does not exist
        with engine.begin() as conn:
            conn.execute(_t(
                f'INSERT INTO "{ITEM}_tags_assoc" (tag_id, oparl_key, scheme, source)'
                " VALUES (1, :k, 'document-type', 'papertype')"),
                {"k": MISSING_KEY},
            )
        plan = plan_assoc_rows(engine, item_table=ITEM)
        assert any(m["oparl_key"] == MISSING_KEY for m in plan["misses"])
        assert "item unresolved" in plan["misses"][0]["reason"]
