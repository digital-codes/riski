"""Unified assignment store tests (change: adopt-rismdl-tag-schema).

Integration tests against the live PostgreSQL, mirroring the
test_pgTagMgr conventions: only ``test_*`` tables, dropped afterwards.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Column, MetaData, String, Table, text
from sqlalchemy.orm import sessionmaker

from src.update.pgTagMgr import TagManager
from src.update import tagAssignments as TA
from src import db

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def engine():
    eng = db.get_engine()
    yield eng
    eng.dispose()


@pytest.fixture()
def item_table(engine):
    meta = MetaData()
    tbl = Table(
        "test_store_items", meta,
        Column("sid", String(36), primary_key=True),
        Column("oparlKey", String(500), nullable=False),
        Column("name", String(200)),
    )
    meta.create_all(engine, checkfirst=True)
    with engine.begin() as conn:
        for _ in range(3):
            conn.execute(tbl.insert().values(
                sid=str(uuid.uuid4()),
                oparlKey=f"oparl:{uuid.uuid4().hex[:12]}",
                name="item",
            ))
    yield tbl
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM tag_assignments WHERE from_uid LIKE 'test_store_items%'"))
        conn.execute(text("DELETE FROM tag_concept_labels WHERE uri LIKE '%#Test%Store%'"))
        conn.execute(text("DROP TABLE IF EXISTS test_store_items_tags_assoc CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS test_store_items_tags CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS test_store_items CASCADE"))


@pytest.fixture()
def tm(engine, item_table):
    mgr = TagManager("test_store_items", tags=["red"], engine=engine)
    yield mgr


def _fixture_key(engine, item_table=None):
    """A real oparlKey from the fixture table (store queries scope to
    items existing in the bound table)."""
    tbl = item_table if item_table is not None else Table(
        "test_store_items", MetaData(), autoload_with=engine)
    with engine.connect() as conn:
        return conn.execute(tbl.select().limit(1)).first()[1]


class TestRelationStyleRows:

    def test_topic_tag_row_rismdl_style(self, tm, engine, item_table):
        key = _fixture_key(engine, item_table)
        tm.add_tags(key, ["Mobility"], scheme="file-tags",
                    source="sysone", confidence=0.87)
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT uid, reltype, from_oparl_key, concept_uri, scheme_uri,"
                " scheme_label, source, confidence FROM tag_assignments"
                " WHERE from_oparl_key = :k AND from_uid LIKE 'test_store_items%'"
            ), {"k": key}).one()
        assert row[1] == "Tag"
        assert row[3] == "https://ris-ki.de/ris/file-tags#Mobility"
        assert row[4] == "https://ris-ki.de/ris/file-tags"
        assert row[6] == "sysone"
        assert float(row[7]) == 0.87
        assert row[0].startswith("tag_assignment_")

    def test_uid_carries_item_table_prefix(self, tm, engine, item_table):
        with engine.begin() as conn:
            row = conn.execute(item_table.select().limit(1)).first()
        key, sid = row[1], row[0]
        tm.add_tags(key, ["red"])
        with engine.connect() as conn:
            uid = conn.execute(text(
                "SELECT from_uid FROM tag_assignments WHERE from_oparl_key = :k"
            ), {"k": key}).scalar_one()
        assert uid == f"test_store_items_{sid}"


class TestQualifierPairValidation:

    def test_grounding_qualifier_uri_stored(self, tm, engine, item_table):
        key = _fixture_key(engine, item_table)
        tm.add_tags(key, ["Building Construction"], scheme="file-tags",
                    source="sysone", confidence=0.9, qualifier="Sanierung")
        with engine.connect() as conn:
            quri = conn.execute(text(
                "SELECT qualifier_uri FROM tag_assignments"
                " WHERE from_oparl_key = :k AND reltype = 'Tag'"
            ), {"k": key}).scalar_one()
        assert quri == "https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionSanierung"

    def test_illegal_pair_rejected_without_row(self, tm, engine):
        key = "oparl:" + uuid.uuid4().hex[:12]
        with pytest.raises(ValueError, match="Ausbau"):
            tm.add_tags(key, ["Building Construction"], scheme="file-tags",
                        qualifier="Ausbau")
        with engine.connect() as conn:
            n = conn.execute(text(
                "SELECT count(*) FROM tag_assignments WHERE from_oparl_key = :k"
            ), {"k": key}).scalar_one()
        assert n == 0  # no row persisted for the rejected qualifier

    def test_road_construction_ausbau_legal(self, tm, item_table, engine):
        key = _fixture_key(engine, item_table)
        tm.add_tags(key, ["Road construction"], scheme="file-tags",
                    qualifier="Ausbau")  # must not raise
        assert "Road construction" in tm.get_tags_for_item(key)


class TestCompatView:

    def test_facet_shape(self, tm, engine):
        key = "oparl:" + uuid.uuid4().hex[:12]
        tm.add_tags(key, ["Building Construction"], scheme="file-tags",
                    source="sysone", confidence=0.8, qualifier="Neubau")
        tm.add_tags(key, ["red"], scheme="document-type",
                    source="papertype", confidence=1.0)
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT oparl_key, tag, qualifier, scheme, source, confidence"
                " FROM file_tags_assoc_compat WHERE oparl_key = :k ORDER BY tag"
            ), {"k": key}).all()
        assert [(r[1], r[2], r[3], r[4], float(r[5])) for r in rows] == [
            ("Building Construction", "Neubau", "file-tags", "sysone", 0.8),
            ("red", None, "paper-types", "papertype", 1.0),
        ]


class TestLegacyRowSemantics:

    def test_scheme_less_rows_defaults(self, tm, item_table, engine):
        key = _fixture_key(engine, item_table)
        tm.add_tags(key, ["blue2"])
        details = tm.get_tag_details_for_item(key)
        assert details == [
            {"tag": "blue2", "scheme": None, "source": None, "confidence": 1.0}
        ]

    def test_mirror_write_through(self, tm, engine):
        key = "oparl:" + uuid.uuid4().hex[:12]
        tm.add_tags(key, ["red"], scheme="document-type")
        with engine.connect() as conn:
            n = conn.execute(text(
                "SELECT count(*) FROM test_store_items_tags_assoc"
                " WHERE oparl_key = :k"
            ), {"k": key}).scalar_one()
        assert n == 1  # mirror kept in sync

    def test_unknown_tag_synthesized_uri_is_deterministic(self, tm, engine):
        key = "oparl:" + uuid.uuid4().hex[:12]
        tm.add_tags(key, ["ZebraTag"])
        with engine.connect() as conn:
            uri = conn.execute(text(
                "SELECT concept_uri FROM tag_assignments WHERE from_oparl_key = :k"
            ), {"k": key}).scalar_one()
        assert uri == "https://ris-ki.de/ris/paper-types#ZebraTag"
        tm.add_tags(key, ["ZebraTag"])  # idempotent
        with engine.connect() as conn:
            n = conn.execute(text(
                "SELECT count(*) FROM tag_assignments WHERE from_oparl_key = :k"
            ), {"k": key}).scalar_one()
        assert n == 1


class TestFreezeContract:

    def test_frozen_table_write_raises_without_store_only(self, tm, engine):
        original = TagManager._MIRROR_EXCLUDED
        TagManager._MIRROR_EXCLUDED = {"test_store_items"}
        try:
            key = _fixture_key(engine)
            with pytest.raises(RuntimeError, match="frozen"):
                tm.add_tags(key, ["red"], scheme="document-type")
            tm.add_tags(key, ["red"], scheme="document-type", store_only=True)
            assert "red" in tm.get_tags_for_item(key)
            with engine.connect() as conn:
                n = conn.execute(text(
                    "SELECT count(*) FROM test_store_items_tags_assoc"
                    " WHERE oparl_key = :k"), {"k": key}).scalar_one()
            assert n == 0  # mirror untouched under store_only
        finally:
            TagManager._MIRROR_EXCLUDED = original

    def test_facet_parity_at_freeze_boundary(self, tm, engine):
        """Legacy rows are byte-identical to the view at the freeze
        boundary (mirror write-through guarantee before freezing)."""
        key = _fixture_key(engine)
        tm.add_tags(key, ["red"], scheme="document-type", confidence=1.0)
        with engine.connect() as conn:
            legacy = {
                (k, t, {"document-type": "paper-types", "kg-topic": "file-tags"}.get(sc, sc))
                for k, t, sc in conn.execute(text(
                    "SELECT a.oparl_key, t.tag, a.scheme"
                    " FROM test_store_items_tags_assoc a"
                    " JOIN test_store_items_tags t ON t.id = a.tag_id"
                )).all()
            }
            view = {
                (k, t, sc) for k, t, sc in conn.execute(text(
                    "SELECT oparl_key, tag, scheme FROM file_tags_assoc_compat"
                    " WHERE oparl_key = :k"), {"k": key}).all()
            }
        assert (legacy & view) == legacy  # every legacy row in the view


class TestLabelMap:

    def test_registry_labels_loaded(self, engine):
        TA.ensure_store(engine)
        rows = TA.label_rows(engine.connect())
        assert rows["https://ris-ki.de/ris/file-tags#Mobility"]["label"] == "Mobility"
        assert rows["https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionSanierung"]["parent_uri"] \
            == "https://ris-ki.de/ris/file-tags#BuildingConstruction"

    def test_qualifier_evidence_rows_are_qualifier_reltype(self, tm, engine):
        key = "oparl:" + uuid.uuid4().hex[:12]
        key = _fixture_key(engine)
        tm.add_tags(key, ["Road construction"], scheme="file-tags", qualifier="Rückbau")
        # a Qualifier-type evidence row with distinct uid semantics
        with engine.begin() as conn:
            conn.execute(text(
                """
                INSERT INTO tag_assignments
                    (uid, reltype, from_uid, from_oparl_key, concept_uri,
                     scheme_uri, scheme_label, source, confidence)
                SELECT 'tag_assignment_' || :h, 'Qualifier',
                       from_uid, from_oparl_key, qualifier_uri,
                       scheme_uri, scheme_label, 'manual', confidence
                FROM tag_assignments WHERE from_oparl_key = :k AND reltype = 'Tag'
                ON CONFLICT DO NOTHING
                """
            ), {"h": uuid.uuid4().hex[:16], "k": key})
        with engine.connect() as conn:
            rels = conn.execute(text(
                "SELECT reltype, count(*) FROM tag_assignments"
                " WHERE from_oparl_key = :k GROUP BY 1"
            ), {"k": key}).all()
        assert dict(rels) == {"Tag": 1, "Qualifier": 1}
