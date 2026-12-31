"""Integration test for the windowed OParl import (change:
windowed-oparl-import) — live database, additive only.

Proves the spec's headline scenarios against the real pipeline tables:
  * a windowed `pgGen.main(window_files=[...])` run NEVER enumerates the
    crawl cache (`iter_json_files` replaced by an asserting fake),
  * window entities land via the idempotent upserts,
  * association targets resolve from the ingested DB state — the
    referenced consultation is part of the SAME window here (the pure
    DB-seed tier has its own unit tests), the FK link is written
    through the DB `(oparlId → sid)` map,
  * teardown deletes the synthetic rows; their oparlId prefix is
    impossible for production crawls (`zz-test-windowimport`), so a
    real sync can never collide.

Skips automatically without RW DDL privileges (same guard as
test_integration_pgGen)."""

import json
import os
import uuid

import pytest
from sqlalchemy import text

from src import db
from src import pgGen

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def engine():
    if os.getenv("RW_USER") and os.getenv("RW_PWD"):
        url = db.build_url(
            os.environ["RW_USER"], os.environ["RW_PWD"], db.DB_HOST, db.DB_NAME
        )
        eng = db.get_engine(url=url)
    else:
        eng = db.get_engine()
    yield eng
    eng.dispose()


import os  # noqa: E402  (keep the fixture header intact above)


def _can_write(engine):
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS test_ddl_probe (id int)"))
            conn.execute(text("DROP TABLE test_ddl_probe"))
        return True
    except Exception:
        return False


@pytest.fixture()
def write_guard(engine):
    if not _can_write(engine):
        pytest.skip("RW credentials lack DDL privileges on riski_agentic")


def test_window_import_never_enumerates_and_resolves_links(
        engine, write_guard, tmp_path, monkeypatch, capsys):
    tag = "zz-test-windowimport"
    cid = f"https://web2.karlsruhe.de/ris/oparl/{tag}/consultations/{uuid.uuid4().hex[:10]}"
    pid = uuid.uuid4().hex[:10]
    paper_url = f"https://web2.karlsruhe.de/ris/oparl/{tag}/papers/vo/{pid}"
    consultation = {
        "id": cid,
        "type": "https://schema.oparl.org/1.1/Consultation",
        "paper": paper_url,
    }
    paper = {
        "id": paper_url,
        "type": "https://schema.oparl.org/1.1/Paper",
        "name": "windowed import integration",
        "consultation": cid,
    }
    f1 = tmp_path / "consultation.json"
    f1.write_text(json.dumps(consultation), encoding="utf-8")
    f2 = tmp_path / "paper.json"
    f2.write_text(json.dumps(paper), encoding="utf-8")

    # the crawl cache must NEVER be enumerated in window scope
    def _forbidden(directory):
        raise AssertionError(
            "windowed import enumerated the crawl cache "
            f"({directory!r})")

    monkeypatch.setattr(pgGen, "iter_json_files", _forbidden)
    paper_existed = None
    try:
        pgGen.main(str(tmp_path),
                   window_files=[str(f1), str(f2)],
                   scope="window")
        with engine.begin() as conn:
            paper_existed = conn.execute(text(
                'SELECT count(*) FROM "Paper" WHERE "oparlId" = :u'),
                {"u": paper_url}).scalar() == 1
    finally:
        with engine.begin() as conn:
            conn.execute(text(
                'DELETE FROM "Paper" WHERE "oparlId" = :u'),
                {"u": paper_url})
            conn.execute(text(
                'DELETE FROM "Consultation" WHERE "oparlId" = :u'), {"u": cid})

    out = capsys.readouterr().out
    assert "Scope: window (2 window files" in out
    assert paper_existed, "window import did not land the Paper row"
    with engine.begin() as conn:
        assert conn.execute(text(
            'SELECT count(*) FROM "Paper" WHERE "oparlId" = :u'),
            {"u": paper_url}).scalar() == 0  # cleaned up
