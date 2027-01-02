"""Integration test: the legacy backfill (`kgMigrate --import-sqlite`).

Change kg-store-postgres-cutover, task 7.1. The test builds a small
SQLite fixture store over REAL Paper/Meeting/File rows of the
development database (live-DB convention; rows are removed in
teardown), freezes the golden sample manifest in dry-run WITHOUT any
pg write, then applies the full-fidelity backfill and asserts:

* landed per-table counts equal the import report,
* status distributions match the source (real pairs.status carried),
* the golden-sample field-by-field comparison passes,
* a corrupted pg row (statement fields tampered AFTER the import) is
  caught by the frozen-manifest comparison.

Tags/grounding phases are exercised by their dedicated suites
(test_integration_kg_migrate_tags / kgMigrate grounding gates) — they
are skipped here via the flags to keep the fixture cleanup small.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from src import db  # noqa: E402
from src.kg.kgMigrate import (  # noqa: E402
    compare_golden_manifest,
    ensure_ddl,
    run_import_sqlite,
)
from src.kg.kgStore import SqliteStore  # noqa: E402
from src.kg.kgStatus import StatusTicker  # noqa: E402

pytestmark = pytest.mark.integration


def _pick_pg_rows(pg):
    """Free (paper, meeting) combinations + free files."""
    papers = pg.execute(text(
        'SELECT sid AS psid, "oparlId" AS pop FROM "Paper" '
        "ORDER BY sid DESC LIMIT 60")).fetchall()
    meetings = pg.execute(text(
        'SELECT sid AS msid, "oparlId" AS mop FROM "Meeting" '
        "ORDER BY sid DESC LIMIT 60")).fetchall()
    have = {(r[0], r[1]) for r in pg.execute(text(
        "SELECT paper_oparl, meeting_oparl FROM kg_pairs")).fetchall()}
    combos = []
    for p in papers:
        for m in meetings:
            if (p[1], m[1]) not in have:
                combos.append((p[1], m[1]))
                if len(combos) >= 3:
                    break
        if len(combos) >= 3:
            break
    assert len(combos) >= 3, "no free combinations"
    files = pg.execute(text(
        'SELECT f.sid, f."oparlKey" AS k, f.filename FROM "File" f '
        "LEFT JOIN kg_pair_documents pd ON pd.file_sid = f.sid "
        "LEFT JOIN kg_file_meta fm ON fm.file_sid = f.sid "
        "WHERE pd.file_sid IS NULL AND fm.file_sid IS NULL "
        "ORDER BY f.sid LIMIT 4")).fetchall()
    assert len(files) >= 3, "no free files"
    return combos, [(f[1], f[0]) for f in files]


@pytest.fixture(scope="module")
def pg():
    eng = db.get_engine()
    ensure_ddl(eng)
    conn = eng.connect()
    yield conn
    conn.close()
    eng.dispose()


@pytest.fixture()
def fixtures(pg, tmp_path):
    """SQLite fixture store over real pg rows + cleanup context."""
    (k1, m1), (k2, m2), (k3, m3) = _pick_pg_rows(pg)[0]
    (dk1, sid1), (dk2, sid2), (dk3, sid3) = _pick_pg_rows(pg)[1][:3]
    pair_keys = [
        f"{k1}|{m1}",   # statements pair (extracted)
        f"{k2}|{m2}",   # pending pair (identified)
        f"{k3}|{m3}",   # pending pair, chain-linked from k2
    ]
    # file_meta rows written by the fixture (EXPLICIT sids only — never
    # a chunk_count blanket!)
    fixture_file_sids = [sid1, sid2]

    def cleanup():
        try:
            pg.rollback()  # aborted prior txn must not block clean up
        except Exception:  # noqa: BLE001
            pass
        pair_select = ("SELECT pair_id FROM kg_pairs WHERE "
                       "paper_oparl = :k AND meeting_oparl = :m")
        for pk in pair_keys:
            k, m = pk.split("|")
            for tbl in ("kg_statements", "kg_pair_documents",
                        "kg_groundings", "kg_crosschecks"):
                pg.execute(text(
                    f"DELETE FROM {tbl} WHERE pair_id IN ({pair_select})"),
                    {"k": k, "m": m})
            pg.execute(text(
                f"DELETE FROM kg_pair_links WHERE prev_pair_id IN ({pair_select}) "
                f"OR next_pair_id IN ({pair_select})"), {"k": k, "m": m})
            pg.execute(text(
                "DELETE FROM kg_pairs WHERE paper_oparl = :k "
                "AND meeting_oparl = :m"), {"k": k, "m": m})
        if fixture_file_sids:
            pg.execute(text(
                "DELETE FROM kg_file_meta WHERE file_sid = ANY(:sids)"),
                {"sids": fixture_file_sids})
        pg.commit()
        # guard: leftovers are recoverable evidence only if the delete
        # actually happened; one silent counter-check up front
        n = pg.execute(text(
            "SELECT COUNT(*) FROM kg_pairs WHERE paper_oparl || '|' || "
            "meeting_oparl IN (:a, :b, :c)"),
            {"a": pair_keys[0], "b": pair_keys[1], "c": pair_keys[2]}).scalar()
        if n:
            raise RuntimeError(
                f"fixture teardown incomplete: {n} pair(s) still present")

    cleanup()  # interrupted prior runs don't leak into this fixture
    store = SqliteStore(str(tmp_path / "kg_backfill_fixture.sqlite"))
    store.ensure_pre_stage()
    store.ensure_verify_note()

    def sqlrs(sql, binds=()):
        store.conn.execute(sql, binds)
        store.conn.commit()

    # pairs with REAL statuses (the resume ledger); k1 extracted,
    # k2/k3 pending; k2→k3 chain link
    sqlrs("INSERT INTO pairs (pair_key, paper_key, meeting_key, meeting_date, "
          "request_type, outcome, confidence, signal, status, pre_stage) "
          "VALUES (?,?,?,?,?,?,?,?,?,?)",
          (pair_keys[0], k1, m1, "2026-03-01", "antrag", "zugestimmt",
           0.9, "db-column", "statements", 0))
    sqlrs("INSERT INTO pairs (pair_key, paper_key, meeting_key, status) "
          "VALUES (?,?,?,'identified')", (pair_keys[1], k2, m2))
    sqlrs("INSERT INTO pairs (pair_key, paper_key, meeting_key, status) "
          "VALUES (?,?,?,'identified')", (pair_keys[2], k3, m3))
    sqlrs("INSERT INTO pair_documents (pair_key, doc_key, doc_id, filename, "
          "role) VALUES (?,?,?,?,?)",
          (pair_keys[0], dk1, "oparl/1", "00000001.pdf", "request"))
    sqlrs("INSERT INTO pair_documents (pair_key, doc_key, doc_id, filename, "
          "role) VALUES (?,?,?,?,?)",
          (pair_keys[0], dk2, "oparl/2", "00000002.pdf", "response"))
    sqlrs("UPDATE pair_documents SET verify_note = ? "
          "WHERE pair_key=? AND doc_key=?",
          ("ok: OCR consistent (JA=22, NEIN=0)", pair_keys[0], dk2))
    fields_req = json.dumps({"topic": "fixture-Bau",
                             "meeting_date": "2026-03-01",
                             "extraction_meta": {"model": "fixture",
                                                 "endpoint": "deepinfra"}},
                            ensure_ascii=False)
    fields_resp = json.dumps({"response_type": "zugestimmt",
                              "outcome_db": "zugestimmt"}, ensure_ascii=False)
    sqlrs("INSERT INTO statements VALUES (?,?,?,?)",
          (pair_keys[0], "request", "", fields_req))
    sqlrs("INSERT INTO statements VALUES (?,?,?,?)",
          (pair_keys[0], "response", "", fields_resp))
    sqlrs("INSERT INTO statements VALUES (?,?,?,?)",
          (pair_keys[0], "grounding", "", json.dumps({"topic": "fixture-Bau"})))
    sqlrs("INSERT INTO crosschecks VALUES (?,?,?)",
          (pair_keys[0], "passed", "systemone noul=0.900"))
    sqlrs("INSERT INTO pair_links VALUES (?,?,?)",
          (pair_keys[1], pair_keys[2], "next"))
    sqlrs("INSERT INTO file_meta VALUES (?,?,?)", (pair_keys[0], dk1, 3))
    store.conn.commit()
    yield SimpleNamespace(
        store=store, pair_keys=pair_keys,
        doc_keys=(dk1, dk2, dk3), file_sids=(sid1, sid2, sid3),
        cleanup=cleanup)
    store.close()
    cleanup()


def _args(tmp_path, apply: bool) -> SimpleNamespace:
    return SimpleNamespace(
        apply=apply,
        golden_manifest=str(tmp_path / "golden.json"),
        golden_sample_size=10,
        skip_tags=True, skip_grounding=True, skip_statements=True,
        import_sqlite=True,
        store=str(uuid.uuid4()), source_only=False)


def test_backfill_freezes_then_lands(pg, fixtures, tmp_path):
    store, pair_keys = (fixtures.store, fixtures.pair_keys)
    args = _args(tmp_path, apply=False)
    counts = {"planned": {}, "writes": {}, "errors": 0}
    ticker = StatusTicker(stream=sys.stderr)
    run_import_sqlite(pg, db.get_engine(), store, args, ticker, counts)
    # dry run: manifest frozen, NOTHING in pg yet
    assert os.path.exists(args.golden_manifest)
    landed = pg.execute(text(
        "SELECT COUNT(*) FROM kg_pairs WHERE paper_oparl || '|' || "
        "meeting_oparl IN (:a, :b, :c)"),
        {"a": pair_keys[0], "b": pair_keys[1], "c": pair_keys[2]}).scalar()
    assert landed == 0, "dry run must not write"
    with open(args.golden_manifest, encoding="utf-8") as fh:
        manifest = json.load(fh)
    frozen_keys = [e["pair_key"] for e in manifest["sample"]]
    assert set(pair_keys) <= set(frozen_keys), \
        "all fixture pairs belong to the deterministic sample"
    # apply: full-fidelity landing + gates pass
    args2 = _args(tmp_path, apply=True)
    run_import_sqlite(pg, db.get_engine(), store, args2, ticker, counts)
    landed = pg.execute(text(
        "SELECT COUNT(*) FROM kg_pairs WHERE paper_oparl || '|' || "
        "meeting_oparl IN (:a, :b, :c)"),
        {"a": pair_keys[0], "b": pair_keys[1], "c": pair_keys[2]}).scalar()
    assert landed == 3
    # real statuses landed (not the legacy 'identified' hardcode)
    st = {r[0]: r[1] for r in pg.execute(text(
        "SELECT status, COUNT(*) FROM kg_pairs WHERE paper_oparl || '|' || "
        "meeting_oparl IN (:a,:b,:c) GROUP BY status"),
        {"a": pair_keys[0], "b": pair_keys[1],
         "c": pair_keys[2]}).fetchall()}
    assert st == {"statements": 1, "identified": 2}
    # statements land verbatim; grounding row present
    rows = pg.execute(text(
        "SELECT ks.stage, ks.fields_json->>'topic' AS topic "
        "FROM kg_statements ks "
        "JOIN kg_pairs sp ON sp.pair_id = ks.pair_id "
        "WHERE sp.paper_oparl || '|' || sp.meeting_oparl = :k"),
        {"k": pair_keys[0]}).fetchall()
    stages = {r[0]: r[1] for r in rows}
    assert stages.get("request") == "fixture-Bau"
    assert "grounding" in stages
    note = pg.execute(text(
        "SELECT COALESCE(pd.verify_note,'') FROM kg_pair_documents pd "
        "JOIN kg_pairs sp ON sp.pair_id = pd.pair_id "
        'JOIN "File" f ON f.sid = pd.file_sid '
        "WHERE sp.paper_oparl || '|' || sp.meeting_oparl = :k "
        "AND pd.role = 'response'"), {"k": pair_keys[0]}).scalar()
    assert note.startswith("ok: OCR consistent")
    # golden compare passes on the pristine state
    problems = compare_golden_manifest(pg, manifest, counts)
    assert problems == [], problems


def test_backfill_gate_catches_post_import_drift(pg, fixtures, tmp_path):
    """A pg-side mutation AFTER the import (regeneration simulation) must
    be caught by the frozen manifest comparison."""
    store, pair_keys = fixtures.store, fixtures.pair_keys
    args2 = _args(tmp_path, apply=True)
    counts = {"planned": {}, "writes": {}, "errors": 0}
    ticker = StatusTicker(stream=sys.stderr)
    run_import_sqlite(pg, db.get_engine(), store, args2, ticker, counts)
    with open(args2.golden_manifest, encoding="utf-8") as fh:
        manifest = json.load(fh)
    # tamper with one landed statement (the gate must flag the drift)
    k, m = pair_keys[0].split("|")
    pg.execute(text(
        """
        UPDATE kg_statements SET fields_json = jsonb_set(fields_json,
            '{topic}', '"REGRESSION"')
        WHERE pair_id = (SELECT pair_id FROM kg_pairs
            WHERE paper_oparl = :k AND meeting_oparl = :m)
          AND stage = 'request'
        """), {"k": k, "m": m})
    pg.commit()
    problems = compare_golden_manifest(pg, manifest, counts)
    assert problems, "gate must catch the tampered statement"
    assert any("fields differ" in p for p in problems)
    # restore: rerun import is IDEMPOTENT and re-verifies green (import,
    # never regenerate — the tamper was operator-side only)
    run_import_sqlite(pg, db.get_engine(), store, args2, ticker, counts)
    problems = compare_golden_manifest(pg, manifest, counts)
    assert problems == [], problems
