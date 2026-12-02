"""Sync tests (change: adopt-rismdl-tag-schema).

SQLite-backed fake of the four ``ris`` vocabulary tables verifies the
push/check contract without touching the shared database; the live run
against the real ``ris`` DB happens via the CLI commands.
"""

from __future__ import annotations

import json as jsonlib

import pytest
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.unit



@pytest.fixture()
def maybe_tables():
    """A fake of the vocabulary tables that optionally starts pre-seeded
    with rismdl-shaped rows (to prove riski never rewrites them)."""
    engines = []

    def make(rismdl_rows: dict | None = None):
        engine = create_engine("sqlite://")
        from src.schema.sync import _ensure_tables

        _ensure_tables(engine)
        if rismdl_rows:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO concept_schemes (uri, title, description, language)"
                    " VALUES ('https://ris-ki.de/ris/doc-types',"
                    " 'RIS Dokumententypen', 'Fachliche Typen von Ratsdokumenten', 'de')"
                ))
                conn.execute(text(
                    "INSERT INTO schema_mappings (source, target, note)"
                    " VALUES ('rel-types:Tag', 'dcterms:subject', 'content category')"
                ))
        engines.append(engine)
        return engine

    yield make
    for engine in engines:
        engine.dispose()


def test_push_adds_only_riski_rows(maybe_tables):
    from src.schema.sync import push

    engine = maybe_tables(rismdl_rows=True)
    report = push(engine)

    assert report["counts"]["schemes"] == 3
    assert report["counts"]["concepts"] == 23 + 9 + 34
    assert report["counts"]["ontologies"] == 5

    with engine.connect() as conn:
        # rismdl row untouched (title identical, mapping intact)
        title = conn.execute(text(
            "SELECT title FROM concept_schemes WHERE uri = "
            "'https://ris-ki.de/ris/doc-types'")).scalar_one()
        assert title == "RIS Dokumententypen"
        mapping = conn.execute(text(
            "SELECT note FROM schema_mappings WHERE source = 'rel-types:Tag'"
        )).scalar_one()
        assert mapping == "content category"

        # local rows now present, exactly 4 concept_schemes rows
        n = conn.execute(text("SELECT count(*) FROM concept_schemes")).scalar_one()
        assert n == 4  # 3 local + 1 pre-existing rismdl scheme

        mapping_count = conn.execute(
            text("SELECT count(*) FROM schema_mappings")).scalar_one()
        assert mapping_count == 1  # unchanged: riski writes no mappings

        # local concept content spot check
        row = conn.execute(text(
            "SELECT pref_label, broader_concept_id FROM concepts WHERE uri = "
            "'https://ris-ki.de/ris/file-tags#BuildingConstruction'"
        )).one()
        assert row[0] == "Building Construction" and row[1] is None
        assert conn.execute(text(
            "SELECT broader_concept_id FROM concepts WHERE uri = "
            "'https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionSanierung'"
        )).scalar_one() == "https://ris-ki.de/ris/file-tags#BuildingConstruction"


def test_push_rerun_idempotent(maybe_tables):
    from src.schema.sync import push

    engine = maybe_tables()
    push(engine)
    with engine.connect() as conn:
        before = conn.execute(text(
            "SELECT uri, pref_label, definition, broader_concept_id "
            "FROM concepts ORDER BY uri")).all()
        schemes_before = conn.execute(text(
            "SELECT uri, title, description FROM concept_schemes ORDER BY uri"
        )).all()
    push(engine)
    with engine.connect() as conn:
        after = conn.execute(text(
            "SELECT uri, pref_label, definition, broader_concept_id "
            "FROM concepts ORDER BY uri")).all()
        schemes_after = conn.execute(text(
            "SELECT uri, title, description FROM concept_schemes ORDER BY uri"
        )).all()
    assert before == after
    assert schemes_before == schemes_after


def test_check_clean_state_passes(maybe_tables):
    from src.schema.sync import check, push
    from src.schema.registry import EXTERNAL_SCHEMES

    engine = maybe_tables()
    push(engine)
    # the real ris DB carries rismdl's schemes; seed their URIs in the fake
    with engine.begin() as conn:
        for s in EXTERNAL_SCHEMES:
            conn.execute(text(
                "INSERT OR IGNORE INTO concept_schemes (uri, title, description)"
                " VALUES (:u, :t, 'rismdl-owned')"),
                {"u": s.uri, "t": s.title},
            )
    ok, report = check(engine)
    assert ok
    assert report["drift"] == []


def test_check_detects_external_drift(maybe_tables):
    from src.schema.sync import check, push

    engine = maybe_tables()
    push(engine)

    # simulate an external mutation: change a concept definition
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE concepts SET pref_label = 'Möbilität' "
            "WHERE uri = 'https://ris-ki.de/ris/file-tags#Mobility'"
        ))
    ok, report = check(engine)
    assert not ok
    problems = {(d["table"], d["problem"]) for d in report["drift"]}
    assert ("concepts", "differing definition") in problems
    drift_uris = {d["uri"] for d in report["drift"]}
    assert "https://ris-ki.de/ris/file-tags#Mobility" in drift_uris


def test_check_detects_pruned_local_row(maybe_tables):
    from src.schema.sync import check, push

    engine = maybe_tables()
    push(engine)
    with engine.begin() as conn:
        conn.execute(text(
            "DELETE FROM concepts WHERE uri = "
            "'https://ris-ki.de/ris/paper-types#Antrag'"
        ))
    ok, report = check(engine)
    assert not ok
    assert any(d["problem"] == "missing" and "paper-types#Antrag" in d["uri"]
               for d in report["drift"])


def test_check_reports_missing_external_scheme(maybe_tables):
    from src.schema.sync import check, push

    # with the fake ris DB lacking rismdl rows, external scheme absence
    # registers as drift (the real DB has them seeded)
    engine = maybe_tables()  # no rismdl rows: external scheme absent
    push(engine)
    ok, report = check(engine)
    assert not ok
    assert any(d["problem"] == "external scheme missing in ris DB"
               for d in report["drift"])


def test_sync_db_unreachable_fails_loudly(capsys):
    """No local behaviour may depend on the shared DB; the command fails
    with a clear error."""
    from src.schema.sync import main

    rc = main(["push", "--url", "sqlite:///nonexistent-parent/sub/dir.db",
               "--json"])
    assert rc == 1
    out = capsys.readouterr().err
    payload = jsonlib.loads(out)
    assert payload["ok"] is False
    assert payload["error"]


def test_cli_json_output(maybe_tables, capsys, tmp_path):
    from src.schema.sync import main

    url = f"sqlite:///{tmp_path}/vocab-mini.db"  # file-backed: rows survive
    rc = main(["push", "--url", url, "--json"])
    captured = jsonlib.loads(capsys.readouterr().out)
    assert rc == 0 and captured["counts"]["schemes"] == 3
    rc2 = main(["check", "--url", url, "--json"])
    captured2 = jsonlib.loads(capsys.readouterr().out)
    assert rc2 == 1 and captured2["ok"] is False  # external schemes absent
    del maybe_tables
