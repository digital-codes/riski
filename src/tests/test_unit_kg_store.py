"""Unit tests for the kg stores (change kg-store-postgres-cutover).

Two store classes live in ``src/kg/kgStore.py``:

* ``KgStore``      — PostgreSQL-backed (the DEFAULT; stages write the
                     ``kg_*`` layer directly). The pg test class runs
                     against the development database (same live-DB
                     convention as the other pipeline suites) and
                     cleans up its fixture rows in teardown.
* ``SqliteStore``  — the retired SQLite prototype store, kept as the
                     source reader for the legacy backfill; the local
                     fixture tests pin its upsert/resume semantics.
"""

import os
import sys
import uuid

import pytest

pytestmark = pytest.mark.unit

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from src.kg.kgStore import KgStore, SqliteStore  # noqa: E402
from src.kg.kgStatus import StatusTicker  # noqa: E402


@pytest.fixture
def store(tmp_path):
    s = SqliteStore(str(tmp_path / "kg.sqlite"))
    yield s
    s.close()


class TestSqliteStoreLegacy:
    """The retired prototype store (backfill source reader): the upsert /
    resume semantics the migrator relies on stay pinned."""

    def test_pair_upsert_and_resume(self, store):
        store.upsert_pair(
            pair_key="p1|m1",
            paper_key="p1",
            meeting_key="m1",
            meeting_date="2026-01-15",
            signal="db-column",
            confidence=1.0,
        )
        # identical + partial re-run must not duplicate or clobber
        store.upsert_pair(
            pair_key="p1|m1",
            paper_key="p1",
            meeting_key="m1",
            outcome="zugestimmt",
        )
        row = store.get_pair("p1|m1")
        assert row["meeting_date"] == "2026-01-15"  # preserved
        assert row["outcome"] == "zugestimmt"  # enriched
        assert row["status"] == "identified"
        assert store.pair_counts_by_status() == {"identified": 1}

    def test_status_transition_and_query(self, store):
        store.upsert_pair(pair_key="a|m", paper_key="a", meeting_key="m")
        store.set_pair_status("a|m", "statements")
        assert [r["pair_key"] for r in store.pairs_by_status("statements")] == ["a|m"]

    def test_documents_round_trip(self, store):
        store.upsert_pair(pair_key="p|m", paper_key="p", meeting_key="m")
        store.upsert_document(
            "p|m", {"doc_key": "f1", "doc_id": "42", "filename": "42.pdf", "role": "request"}
        )
        store.upsert_document(
            "p|m", {"doc_key": "f1", "filename": "42.pdf"}  # partial re-run
        )
        docs = store.documents_for_pair("p|m")
        assert len(docs) == 1
        assert docs[0]["doc_id"] == "42" and docs[0]["role"] == "request"
        assert docs[0]["name"] is None

    def test_file_meta_chunk_distribution(self, store):
        for i, cc in enumerate([1, 3, 5, 8, 12]):
            store.upsert_file_meta(f"p{i}|m", f"d{i}", cc)
        dist = store.chunk_distribution()
        assert dist == {"<=5": 3, ">5": 2}

    def test_tags_and_file_tags_upsert(self, store):
        store.upsert_tag("Mobility", "Verkehrs- und Mobilitätsthemen")
        store.upsert_tag("Mobility", "Neuformulierung")  # re-seed updates desc
        assert store.tags()[0]["description"] == "Neuformulierung"
        store.upsert_file_tag("d1", "Mobility", 0.9, None, "llm")
        store.upsert_file_tag("d1", "Mobility", 0.8, "Sanierung", "llm")
        rows = store.conn.execute("SELECT * FROM file_tags").fetchall()
        assert len(rows) == 1 and rows[0]["qualifier"] == "Sanierung"

    def test_statements_and_crosscheck(self, store):
        store.upsert_statement("p|m", "request", None, '{"topic": "x"}')
        store.upsert_statement("p|m", "request", None, '{"topic": "y"}')
        rows = store.conn.execute("SELECT * FROM statements").fetchall()
        assert len(rows) == 1 and '"y"' in rows[0]["fields_json"]
        store.upsert_crosscheck("p|m", "failed", "wrong executor")
        store.upsert_crosscheck("p|m", "passed", None)
        assert store.conn.execute("SELECT COUNT(*) FROM crosschecks").fetchone()[0] == 1

    def test_qualifier_grounding_gate(self, store):
        allowed = {"Building Construction": {"Neubau", "Sanierung"}}
        ok = store.upsert_doc_qualifier(
            "d1", "Building Construction", "Sanierung", 0.9, "sysone", allowed=allowed
        )
        assert ok is True
        ok2 = store.upsert_doc_qualifier(
            "d1", "Building Construction", "Ausbau", 0.9, "sysone", allowed=allowed
        )
        assert ok2 is False

    def test_verify_note_round_trip(self, store):
        store.ensure_verify_note()
        store.upsert_pair(pair_key="p|m", paper_key="p", meeting_key="m")
        store.upsert_document("p|m", {"doc_key": "d1", "filename": "1.pdf"})
        store.set_verify_note("p|m", "d1", "ok: OCR consistent (JA=45, NEIN=0)")
        row = store.documents_for_pair("p|m")[0]
        assert row["verify_note"].startswith("ok:")


class TestKgStorePg:
    """The PostgreSQL-backed default store, against the development
    database (live-DB convention of the pipeline suites; every test
    creates exactly one fixture pair and removes it + its children in
    teardown — no cascade in the DDL)."""

    @pytest.fixture
    def store(self):
        try:
            s = KgStore()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"kg pg store unavailable on this host: {exc}")
        yield s
        s.close()

    @pytest.fixture
    def pair_ctx(self, store):
        """A NEW pair over real Paper/Meeting sids — free combination
        (no kg_pairs row), cheap sampled candidate slices, child rows +
        pair removed after the test."""
        ctx = _pick_pg(store)
        pair_key = f"{ctx['pop']}|{ctx['mop']}"
        yield store, ctx, pair_key
        _delete_pair_tree(store, pair_key)

    def test_upsert_pair_resolution_and_merge(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"], meeting_date="2026-02-01",
                      request_type="antrag", signal="db-column",
                      confidence=0.9, outcome="zugestimmt")
        row = s.get_pair(pair_key)
        assert int(row["pair_id"]) > 0
        assert row["pair_key"] == pair_key  # composite key preserved
        assert row["meeting_date"] == "2026-02-01"
        assert row["request_type"] == "antrag"
        assert row["status"] == "identified"
        # partial re-run must not clobber non-NULL scalars (incl. signal)
        s.upsert_pair(pair_key=pair_key)
        row = s.get_pair(pair_key)
        assert row["request_type"] == "antrag"
        assert row["outcome"] == "zugestimmt"
        assert row["signal"] == "db-column"
        assert row["confidence"] == 0.9
        # weaker signal never downgrades outcome/signal/confidence
        s.upsert_pair(pair_key=pair_key, outcome="vertagt",
                      signal="db-partial", confidence=0.4)
        row = s.get_pair(pair_key)
        assert row["outcome"] == "zugestimmt"   # priority gated
        assert row["signal"] == "db-column"
        assert row["confidence"] == 0.9
        # equal-priority signal upgrades (6 >= 6: column tier); a stronger
        # tier would be db-column/'column' only — protocol(5) cannot
        s.upsert_pair(pair_key=pair_key, outcome="kenntnisnahme",
                      signal="column", confidence=0.99)
        row = s.get_pair(pair_key)
        assert row["outcome"] == "kenntnisnahme"
        assert row["signal"] == "column"
        assert row["confidence"] == 0.99

    def test_status_resume_and_counts(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        s.set_pair_status(pair_key, "statements")
        keys = {r["pair_key"] for r in s.pairs_by_status("statements")}
        assert pair_key in keys  # member of the pg resume set
        counts = s.pair_counts_by_status()
        assert counts.get("statements", 0) >= 1

    def test_documents_and_verify_note(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        frow = _pick_free_file(s)
        dk = frow["k"]
        s.upsert_document(pair_key, {"doc_key": dk, "role": "request"})
        s.upsert_document(pair_key, {"doc_key": dk, "role": "response"})
        docs = s.documents_for_pair(pair_key)
        assert {d["role"] for d in docs} == {"request", "response"}
        assert all(d["doc_key"] == dk and d["filename"] for d in docs)
        s.set_verify_note(pair_key, dk, "ok: OCR consistent (JA=45, NEIN=0)")
        docs2 = s.documents_for_pair(pair_key)
        assert all(d["verify_note"].startswith("ok:") for d in docs2)

    def test_statements_crosscheck_cursor(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        s.upsert_statement(pair_key, "request", None,
                           '{"topic": "x", "meeting_date": "2026-03-01"}')
        s.upsert_statement(pair_key, "request", None, '{"topic": "y"}')
        rows = s.statements_for_pair(pair_key, ["request"])
        assert len(rows) == 1
        assert rows[0]["fields_json"]["topic"] == "y"  # upserted in place
        s.upsert_crosscheck(pair_key, "failed", "wrong executor")
        s.upsert_crosscheck(pair_key, "passed", None)
        cc = s.query_one(
            "SELECT verdict, reason FROM kg_crosschecks WHERE pair_id = :pid",
            {"pid": s.pair_id(pair_key)})
        assert cc["verdict"] == "passed" and cc["reason"] is None
        # per-stage cursor: stage row written by the stage itself
        s.record_stage_run("statements", "ok", 123)
        cur = s.query_one("SELECT last_status, last_count FROM "
                          "kg_ingestion_runs WHERE stage = 'statements'")
        assert cur["last_status"] == "ok" and cur["last_count"] == 123
        s.record_stage_run("statements", "ok", 7)  # upsert, no duplicate
        assert s.query_one("SELECT last_count FROM kg_ingestion_runs "
                           "WHERE stage = 'statements'")["last_count"] == 7

    def test_links_and_pre_stage(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        s.set_pre_stage(pair_key)
        assert s.get_pair(pair_key)["pre_stage"] is True
        # chains read path: paper_pairs synthesizes the composite key
        pairs = s.paper_pairs(ctx["pop"])
        assert any(r["pair_key"] == pair_key for r in pairs)

    def test_grounding_materialization_in_place(self, store, pair_ctx):
        from src.kg.kgStatements import grounding_facts_from_stages

        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        frow = _pick_free_file(s)
        s.upsert_document(pair_key,
                          {"doc_key": frow["k"], "role": "response"})
        facts = grounding_facts_from_stages(
            {"topic": "Rahmenplan.fixture",
             "requested_action": "Aufstellung des Bebauungsplans",
             "source_refs": ["2019/0382"]},
            {"response_type": "zugestimmt",
             "action_executor": "Stadt Karlsruhe"},
            confidence=0.9,
        )
        out = s.upsert_grounding(pair_key, facts)
        assert out["file_sid"] == int(frow["sid"])  # response-anchored
        assert s.has_grounding(pair_key)
        got = s.query_one(
            "SELECT facts_json FROM kg_groundings WHERE pair_id = :pid",
            {"pid": s.pair_id(pair_key)})
        assert got["facts_json"]["outcome"] == "zugestimmt"
        # empty-after-validation bags rejected loudly
        with pytest.raises(ValueError):
            s.upsert_grounding(pair_key, {"invented_key": 1})

    def test_file_meta_distribution(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        frow = _pick_free_file(s)
        s.upsert_file_meta(pair_key, frow["k"], 3)
        got = s.query_one(
            "SELECT chunk_count FROM kg_file_meta WHERE file_sid = :fs",
            {"fs": int(frow["sid"])})
        assert got["chunk_count"] == 3

    def test_tag_publish_rejects_and_unresolved(self, store, pair_ctx):
        s, ctx, pair_key = pair_ctx
        s.upsert_pair(pair_key=pair_key, paper_key=ctx["pop"],
                      meeting_key=ctx["mop"])
        ok = s.publish_file_tag("definitely-no-such-key-000",
                                "Testtag", 0.5, None, "sysone")
        assert ok is False
        assert "definitely-no-such-key-000" in s.tag_unresolved
        # allowed-gate still rejects undefined qualifiers without a write
        ok2 = s.upsert_doc_qualifier(
            "definitely-no-such-key-000", "Testtag", "Ausbau", 0.9,
            "sysone", allowed={"Testtag": {"Neubau"}})
        assert ok2 is False


def _pick_pg(store: KgStore):
    """A NEW pair over real Paper/Meeting sids — free combination (no
    kg_pairs row), cheap sampled candidate slices."""
    papers = store.query(
        'SELECT sid AS psid, "oparlId" AS pop FROM "Paper" '
        "ORDER BY sid DESC LIMIT 60")
    meetings = store.query(
        'SELECT sid AS msid, "oparlId" AS mop FROM "Meeting" '
        "ORDER BY sid DESC LIMIT 60")
    have = {(r["paper_oparl"], r["meeting_oparl"]) for r in store.query(
        "SELECT paper_oparl, meeting_oparl FROM kg_pairs")}
    offset = int(uuid.uuid4().hex[:4], 16)
    span = len(papers) * len(meetings)
    for i in range(span):
        p = papers[(i + offset) % len(papers)]
        m = meetings[(i + offset) % len(meetings)]
        if (p["pop"], m["mop"]) not in have:
            return {"psid": int(p["psid"]), "msid": int(m["msid"]),
                    "pop": p["pop"], "mop": m["mop"]}
    raise AssertionError("no free (paper, meeting) combination found")


def _pick_free_file(store: KgStore):
    """A File row without pair-document / file-meta rows (plain anti-join
    probes over the small kg tables — cheap, full File range)."""
    rows = store.query(
        'SELECT f.sid, f."oparlKey" AS k, f."oparlId" AS doc_id, '
        "f.filename FROM \"File\" f "
        "LEFT JOIN kg_pair_documents pd ON pd.file_sid = f.sid "
        "LEFT JOIN kg_file_meta fm ON fm.file_sid = f.sid "
        "WHERE pd.file_sid IS NULL AND fm.file_sid IS NULL "
        "ORDER BY f.sid LIMIT 1")
    assert rows, "no free File row"
    return dict(rows[0])


def _delete_pair_tree(store: KgStore, pair_key: str) -> None:
    """Remove the fixture pair + its children (FKs without cascade)."""
    try:
        pid = store.pair_id(pair_key)
    except RuntimeError:
        return  # never created / already gone
    for sql in (
        "DELETE FROM kg_statements WHERE pair_id = :pid",
        "DELETE FROM kg_pair_documents WHERE pair_id = :pid",
        "DELETE FROM kg_pair_links WHERE prev_pair_id = :pid "
        "OR next_pair_id = :pid",
        "DELETE FROM kg_groundings WHERE pair_id = :pid",
        "DELETE FROM kg_crosschecks WHERE pair_id = :pid",
        "DELETE FROM kg_pairs WHERE pair_id = :pid",
    ):
        store._write(sql, {"pid": pid})


class TestPipelineModuleHygiene:
    """sqlite3 stays OUT of the active pipeline: only the store module
    itself (legacy SqliteStore reader + prototype fixtures) may import
    it."""

    def test_only_kg_store_imports_sqlite3(self):
        root = os.path.join(os.path.dirname(__file__), "..", "kg")
        offenders = []
        for name in sorted(os.listdir(root)):
            if not name.endswith(".py") or name == "kgStore.py":
                continue
            with open(os.path.join(root, name), encoding="utf-8") as fh:
                src = fh.read()
            if "import sqlite3" in src:
                offenders.append(name)
        assert offenders == [], \
            f"sqlite3 leaked into active kg modules: {offenders}"


class TestStatusTicker:
    def test_force_and_interval(self, tmp_path):
        import time

        path = tmp_path / "out.txt"
        with open(path, "w") as fh:
            t = StatusTicker(interval=10.0, stream=fh)
            assert t.tick("one") is True  # fresh ticker prints immediately
            assert t.tick("two") is False  # immediately after
            t2 = StatusTicker(interval=0.01, stream=fh)
            t2.section("identify")  # forces next tick even so
            assert t2.tick("three") is True
            assert t2.tick("three") is False
            time.sleep(0.02)
            assert t2.tick("four") is True
            t.section("identify")
        content = path.read_text()
        assert "one" in content
        assert "two" not in content
        assert "four" in content and "identify" in content

