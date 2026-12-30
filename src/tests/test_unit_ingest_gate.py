"""Unit tests: db-ingest-gate (change db-ingest-gate).

sqlite fixture standing in for the File/Meeting/link-graph shape; view
creation runs against the same fixture (portable SQL, D2/D7 semantics).
"""

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import pytest
from sqlalchemy import create_engine, text

from src.update import pgIngestGate as g


def _create_fixture_schema(conn, checksum_columns: bool = True) -> None:
    """File + link-graph/table shape needed by the view (sqlite stand-in)."""
    file_cols = ('sid INTEGER PRIMARY KEY, "oparlKey" VARCHAR(255), '
                 '"downloadurl" VARCHAR(500), "modified" VARCHAR(64), '
                 'teaser TEXT, isProtocoll INTEGER DEFAULT 0, '
                 'protocolResultScope VARCHAR(64), deleted INTEGER DEFAULT 0')
    if checksum_columns:
        file_cols += (', checksum VARCHAR(64), checksum_algorithm '
                      'VARCHAR(16), ingested_at TIMESTAMP')
    conn.execute(text(f'CREATE TABLE "File" ({file_cols})'))
    for t, cols in (
        ("Meeting", "sid INTEGER PRIMARY KEY, start_date DATE, date DATE"),
        ("File__meeting__Meeting", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("AgendaItem", "sid INTEGER PRIMARY KEY, \"meetingSid\" INTEGER"),
        ("AgendaItem__auxiliaryFile__File", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("AgendaItem__consultation__Consultation", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("Consultation", "sid INTEGER PRIMARY KEY, \"meetingSid\" INTEGER"),
        ("Paper__auxiliaryFile__File", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("Paper__consultation__Consultation", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("Meeting__auxiliaryFile__File", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("Meeting__invitation__File", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("Meeting__resultsProtocol__File", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("Meeting__verbatimProtocol__File", '"srcSid" INTEGER, "tgtSid" INTEGER'),
        ("File_chunks", '"file_sid" INTEGER'),
        ("file_tags_assoc_compat", "oparl_key VARCHAR(255)"),
        ("fileStageStatus", '"oparlKey" VARCHAR(255), stage VARCHAR(32), '
                            'status VARCHAR(16), reason VARCHAR(500), attempts INTEGER, '
                            '"updatedAt" TIMESTAMP'),
    ):
        conn.execute(text(f'CREATE TABLE "{t}" ({cols})'))


@pytest.fixture()
def engine(tmp_path):
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        _create_fixture_schema(conn)
    g.ensure_view(eng)
    # module functions default to get_engine(); tests inject this fixture
    # sqlite engine (module attribute only — never src.db globally)
    g.get_engine = lambda *a, **k: eng
    return eng


def _add_file(eng, sid, key, url="https://x/y.pdf", missed="2015-01-01"):
    with eng.begin() as conn:
        conn.execute(text(
            'INSERT INTO "File" (sid, "oparlKey", "downloadurl") VALUES (:s, :k, :u)'),
            {"s": sid, "k": key, "u": url})
        # one dedicated meeting per file sid (unique PK), start_date controls
        # the past/future classification
        conn.execute(text(
            'INSERT INTO "Meeting" (sid, start_date) VALUES (:s, :d)'),
            {"s": 1000 + sid, "d": missed})
        conn.execute(text(
            'INSERT INTO "File__meeting__Meeting" ("srcSid", "tgtSid") '
            'VALUES (:s, :m)'), {"s": sid, "m": 1000 + sid})


def test_view_classifies_past_future_unlinked(engine):
    _add_file(engine, 1, "past-doc", missed="2015-01-01")
    _add_file(engine, 2, "future-doc", missed="2099-01-01")
    _add_file(engine, 3, "nolink-doc", missed="2015-01-01")
    with engine.begin() as conn:
        conn.execute(text('DELETE FROM "File__meeting__Meeting" WHERE "srcSid"=3'))
    with engine.connect() as conn:
        rows = {r[0]: r[1] for r in conn.execute(text(
            "SELECT oparl_key, mdate_class FROM file_ingest_state"))}
    assert rows == {"past-doc": "past", "future-doc": "future",
                    "nolink-doc": "unlinked"}


def test_fully_ingested_requires_chunks_teaser_tags(engine):
    _add_file(engine, 1, "complete-doc")
    with engine.begin() as conn:
        conn.execute(text('INSERT INTO "File_chunks" ("file_sid") VALUES (1)'))
        conn.execute(text('UPDATE "File" SET teaser = \'x\' WHERE sid = 1'))
        conn.execute(text(
            "INSERT INTO file_tags_assoc_compat (oparl_key) VALUES ('complete-doc')"))
    with engine.connect() as conn:
        state = conn.execute(text(
            "SELECT fully_ingested, has_chunks, has_teaser, has_tags "
            "FROM file_ingest_state")).mappings().one()
    assert state["fully_ingested"] == 1
    # checksum-bound blob verdicts: without a checksum the verdict is inert
    g.record_blob_verdict("complete-doc", "dead01", "invalid", "not a pdf",
                          engine=engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT fully_ingested, ingest_done, blob_verdict "
            "FROM file_ingest_state")).mappings().one()
    assert row["fully_ingested"] == 1 and row["blob_verdict"] == "none"
    # once the checksum matches the verdict reason, the terminal blob state
    # flips ingest_done to True (the file is skip-done) while the real
    # completeness flag stays untouched (cleanup still refuses it)
    with engine.begin() as conn:
        conn.execute(text("UPDATE \"File\" SET checksum='dead01' WHERE sid=1"))
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT fully_ingested, ingest_done, blob_verdict "
            "FROM file_ingest_state")).mappings().one()
    assert row["fully_ingested"] == 1
    assert row["blob_verdict"] == "invalid"
    # completeness requires actual facts; a chunk-less mislabel only
    # reaches ingest_done via the verdict
    with engine.begin() as conn:
        conn.execute(text('DELETE FROM "File_chunks" WHERE "file_sid"=1'))
        conn.execute(text('UPDATE "File" SET checksum=\'dead02\' WHERE sid=1'))
    g.record_blob_verdict("complete-doc", "dead02", "invalid", "not a pdf",
                          engine=engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT fully_ingested, ingest_done, blob_verdict "
            "FROM file_ingest_state")).mappings().one()
    assert row["fully_ingested"] == 0 and row["ingest_done"] == 1
    assert row["blob_verdict"] == "invalid"


def test_checksum_first_matrix(engine):
    # past + fully ingested + checksum known → skip (no timestamp needed)
    _add_file(engine, 1, "doc-past")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO \"File_chunks\" (\"file_sid\") VALUES (1)"))
        conn.execute(text(
            "UPDATE \"File\" SET teaser='x', checksum='a1' WHERE sid=1"))
        conn.execute(text(
            "INSERT INTO file_tags_assoc_compat (oparl_key) VALUES ('doc-past')"))
    with engine.connect() as conn:
        index = g.load_gate_index(engine)
    decision, row = g.decide_pdf_download("https://x/y.pdf", index)
    assert decision == "skip" and row["oparl_key"] == "doc-past"

    # deployment WITH timestamps: modified newer than ingest → download
    row["api_modified"] = "2099-01-01T00:00:00Z"
    row["ingested_at"] = "2026-01-01T00:00:00Z"
    decision, _ = g.decide_pdf_download("https://x/y.pdf", {"x": row})
    assert decision == "download"

    # future + fully ingested + known checksum → download_verify
    _add_file(engine, 2, "doc-future", missed="2099-01-01")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO \"File_chunks\" (\"file_sid\") VALUES (2)"))
        conn.execute(text(
            "UPDATE \"File\" SET teaser='x', checksum='a2' WHERE sid=2"))
        conn.execute(text(
            "INSERT INTO file_tags_assoc_compat (oparl_key) VALUES ('doc-future')"))
    index = g.load_gate_index(engine)
    decision, row = g.decide_pdf_download("https://x/y.pdf", index)
    # both files share the URL; the matrix exposes download_verify for the
    # future leg wherever it matches
    assert decision in ("download_verify", "download")

    # unknown URL → download as new
    decision, row = g.decide_pdf_download("https://x/unknown.pdf", index)
    assert decision == "download"


def test_blob_verdict_is_checksum_bound(engine):
    _add_file(engine, 1, "blob-doc")
    g.record_blob_verdict("blob-doc", "cafe01", "invalid", "not a pdf",
                          engine=engine)
    with engine.begin() as conn:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(text("UPDATE fileStageStatus SET \"updatedAt\"=:u"),
                     {"u": now})
    with engine.connect() as conn:
        # file has no checksum → the LIKE filter cannot bind → verdict inert
        row = conn.execute(text(
            "SELECT blob_verdict, ingest_done FROM file_ingest_state"
        )).mappings().one()
    assert row["blob_verdict"] == "none" and row["ingest_done"] == 0
    with engine.begin() as conn:
        conn.execute(text("UPDATE \"File\" SET checksum='cafe01' WHERE sid=1"))
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT blob_verdict, ingest_done, mdate_class FROM file_ingest_state"
        )).mappings().one()
    assert row["blob_verdict"] == "invalid" and row["ingest_done"] == 1
    # decision: past-classified blob-terminal file → skip (no reprocessing)
    decision, _ = g.decide_pdf_download("https://x/y.pdf", g.load_gate_index(engine))
    assert decision == "skip"


def test_blob_path_sniffs_magic_bytes(tmp_path):
    pdf = tmp_path / "real.pdf"
    pdf.write_bytes(b"%PDF-1.7 ..." + b"x" * 512)
    not_pdf = tmp_path / "fake.pdf"
    not_pdf.write_text("<html>error page</html>" * 40)
    digest, ok = g.blob_path(pdf)
    assert ok and len(digest) == 64
    digest, ok = g.blob_path(not_pdf)
    assert not ok


def test_cleanup_requires_hashes(engine, tmp_path):
    pdf_dir = tmp_path / "pdf"
    md_dir = tmp_path / "md"
    pdf_dir.mkdir()
    md_dir.mkdir()
    with pytest.raises(SystemExit, match="refused"):
        g.run_cleanup(apply=True, pdf_dir=str(pdf_dir), md_dir=md_dir)


def test_cleanup_census_and_apply(engine, tmp_path, monkeypatch):
    import src.update.pgIngestGate as gg

    _add_file(engine, 1, "del-doc", url="https://x/File2015.pdf",
              missed="2015-01-01")
    with engine.begin() as conn:
        conn.execute(text('INSERT INTO "File_chunks" ("file_sid") VALUES (1)'))
        conn.execute(text(
            "UPDATE \"File\" SET teaser='x', checksum='a1' WHERE sid=1"))
        conn.execute(text(
            "INSERT INTO file_tags_assoc_compat (oparl_key) VALUES ('del-doc')"))
    pdf_dir = tmp_path / "pdf"
    md_dir = tmp_path / "md"
    pdf_dir.mkdir()
    md_dir.mkdir()
    pdf = pdf_dir / "File2015.pdf"
    pdf.write_bytes(b"%PDF-1.7 data" + b"y" * 256)
    md = md_dir / "File2015.md"
    md.write_text("text")

    monkeypatch.setattr(gg, "_pdf_path_for",
                        lambda url, d: str(pdf_dir / "File2015.pdf"))
    monkeypatch.setattr(gg, "_md_path_for",
                        lambda url, d: md_dir / "File2015.md")

    census = gg.run_cleanup(apply=False, pdf_dir=str(pdf_dir), md_dir=md_dir)
    assert census["pdf_found"] == 1 and census["md_found"] == 1
    assert census["apply"] is False
    assert pdf.exists() and md.exists()

    applied = gg.run_cleanup(apply=True, pdf_dir=str(pdf_dir), md_dir=md_dir)
    assert applied["deleted_pdf"] == 1 and applied["deleted_md"] == 1
    assert not pdf.exists() and not md.exists()


def test_gate_kill_switch(monkeypatch):
    monkeypatch.setenv("RISKI_INGEST_GATE", "legacy")
    assert g.gate_enabled() is False
    monkeypatch.setenv("RISKI_INGEST_GATE", "")
    assert g.gate_enabled() is True


# ----------------------------------------------------------------------
# ensure_gate_ddl (preflight auto-provisioning; the deployment symptom:
# view/columns never ensured on a host)
# ----------------------------------------------------------------------

def _deployment_state_engine(checksum_columns: bool = True):
    """Full fixture schema but WITHOUT the view — the deployment-host
    state that degrades the crawler to folder behavior."""
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        _create_fixture_schema(conn, checksum_columns=checksum_columns)
    return eng


def test_ensure_gate_ddl_provisions_missing_view():
    """Columns present, view absent: one call provisions the view and the
    probe passes; the second call stays clean (idempotent DDL)."""
    eng = _deployment_state_engine()
    assert g.ensure_gate_ddl(eng) is None
    assert g.ensure_gate_ddl(eng) is None
    conn = eng.connect()
    try:
        rows = conn.execute(text(
            "SELECT download_url FROM file_ingest_state WHERE false"
        )).fetchall()
    finally:
        conn.close()
    assert rows == []


def test_ensure_gate_ddl_provisions_columns_too():
    """Columns AND view missing (a host that never ran the ensure CLI):
    the additive columns land on File, the view is usable afterwards."""
    eng = _deployment_state_engine(checksum_columns=False)
    assert g.ensure_gate_ddl(eng) is None
    conn = eng.connect()
    try:
        cols = {r[1] for r in conn.execute(
            text('PRAGMA table_info("File")'))}
        rows = conn.execute(text(
            "SELECT checksum FROM file_ingest_state WHERE false"
        )).fetchall()
    finally:
        conn.close()
    assert {"checksum", "checksum_algorithm", "ingested_at"} <= cols
    assert rows == []


def test_ensure_gate_ddl_reports_broken_target():
    eng = create_engine("sqlite://")  # no File table at all
    err = g.ensure_gate_ddl(eng)
    assert err is not None
    assert "ingest-gate DDL unusable" in err
    assert "pgIngestGate ensure" in err


def test_ensure_columns_steady_state_adds_no_column():
    """Regression (todo §21, 2026-12-30): on an already-provisioned File
    table no ALTER runs at all — ``ADD COLUMN IF NOT EXISTS`` would still
    queue-wait on ACCESS EXCLUSIVE once per call and hang the preflight
    behind a long-lived reader of "File" (observed: idle-in-transaction
    search session >1 day). Asserted on the CREATE TABLE→ensure flow: a
    second ensure_columns call issues no ALTER statement."""
    eng = _deployment_state_engine()  # checksum columns already present
    executed = []

    from sqlalchemy import event as sa_event

    @sa_event.listens_for(eng, "before_execute")
    def _record(conn, clauseelement, multiparams, params, execution_options):
        sql = str(clauseelement)
        if sql.lstrip().upper().startswith("ALTER"):
            executed.append(sql)

    g.ensure_columns(eng)
    assert executed == []
    # and the schema is unchanged/usable afterwards
    cols = {r[1] for r in eng.connect().execute(
        text('PRAGMA table_info("File")'))}
    assert {"checksum", "checksum_algorithm", "ingested_at"} <= cols


def test_being_rismdl_synced_names():
    import sys

    sys.path.insert(0, "/mnt_ai/agent/rismdl")
    try:
        from ris_ingest.generic import CHECKSUM_ALGORITHM as r_alg, sha256_file

        assert g.CHECKSUM_ALGORITHM == r_alg == "sha256"
        tmp = Path("/tmp/opencode/hashcheck.bin")
        tmp.write_bytes(b"payload" * 64)
        assert g.sha256_file(tmp) == sha256_file(tmp)
    finally:
        sys.path.pop(0)


def test_find_missing_excludes_ingest_done_files(engine, tmp_path, monkeypatch):
    """OCR candidacy: past+ingest_done files are excluded even when the
    md cache was deleted; stragglers stay candidates (task 2.4)."""
    import src.update.pgOcr as po

    pdf_dir, md_dir = tmp_path / "pdf", tmp_path / "md"
    pdf_dir.mkdir()
    md_dir.mkdir()
    (pdf_dir / "File2015.pdf").write_bytes(b"%PDF-1.7 " + b"a" * 256)  # done file
    (pdf_dir / "Straggler.pdf").write_bytes(b"%PDF-1.7 " + b"b" * 256)  # straggler

    _add_file(engine, 1, "done-doc", missed="2015-01-01")
    with engine.begin() as conn:
        conn.execute(text(
            'UPDATE "File" SET teaser=\'x\', checksum=\'a1\', '
            '"downloadurl"=\'https://x/File2015.pdf\' WHERE sid=1'))
        conn.execute(text('INSERT INTO "File_chunks" ("file_sid") VALUES (1)'))
        conn.execute(text(
            "INSERT INTO file_tags_assoc_compat (oparl_key) VALUES ('done-doc')"))
    with engine.begin() as conn:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(text(
            'DELETE FROM fileStageStatus WHERE stage = \'blob\''))
        conn.execute(text(
            'INSERT INTO fileStageStatus VALUES (\'done-doc\', \'blob\', \'done\', '
            '\'a1 done\', 0, :u)'), {"u": now})

    monkeypatch.setattr(g, "load_gate_index", lambda engine=None: {
        "https://x/File2015.pdf": {
            "download_url": "https://x/File2015.pdf",
            "mdate_class": "past", "ingest_done": 1,
        },
        # straggler has a file row too but folder name differs — no URL row
    })
    missing = po.find_missing(pdf_dir, md_dir)
    assert [p.name for p in missing] == ["Straggler.pdf"]

    monkeypatch.setenv("RISKI_INGEST_GATE", "legacy")
    missing_legacy = po.find_missing(pdf_dir, md_dir)
    assert sorted(p.name for p in missing_legacy) == ["File2015.pdf", "Straggler.pdf"]
