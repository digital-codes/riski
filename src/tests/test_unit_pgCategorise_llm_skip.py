"""Unit tests: pgCategorise store-backed llm skip (nemotron-import D9).

Uses an in-memory sqlite fixture standing in for the unified-store
compat view contract; no live database, no LLM calls.
"""

import sqlalchemy as sa
from sqlalchemy import text

import src.update.pgCategorise as pc


def _fixture_engine():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            'CREATE TABLE "File" ('
            "sid INTEGER PRIMARY KEY, "
            '"oparlKey" VARCHAR(255), name VARCHAR(255), teaser TEXT, '
            "ext_name VARCHAR(500), ext_url TEXT)"))
        conn.execute(text(
            "CREATE TABLE tag_assignments ("
            "id INTEGER PRIMARY KEY, oparl_key VARCHAR(255), "
            "source VARCHAR(32), reltype VARCHAR(16))"))
        conn.execute(text(
            "CREATE VIEW file_tags_assoc_compat AS "
            "SELECT id, oparl_key, source, reltype FROM tag_assignments"))
        # TagManager seeds a concept-label cache into this engine as well
        conn.execute(text(
            "CREATE TABLE tag_concept_labels ("
            "uri VARCHAR(300) PRIMARY KEY, label VARCHAR(255), "
            "kind VARCHAR(32), parent_uri VARCHAR(300))"))
        conn.execute(text(
            "CREATE TABLE File_tags (id INTEGER PRIMARY KEY, "
            "tag VARCHAR(255) UNIQUE)"))
        rows = [
            (1, "file-with-llm", "Beitrag der Verwaltung zur Vogelzählung", "teaser A"),
            (2, "file-no-llm", "Anregung zur Bebauung", "teaser B"),
        ]
        for sid, key, name, teaser in rows:
            conn.execute(text(
                'INSERT INTO "File" (sid, "oparlKey", name, teaser) '
                "VALUES (:sid, :k, :n, :t)"),
                {"sid": sid, "k": key, "n": name, "t": teaser})
        conn.execute(text(
            "INSERT INTO tag_assignments (oparl_key, source, reltype) "
            "VALUES ('file-with-llm', 'llm', 'Tag')"))
    return engine


def test_llm_pass_skips_store_llm_rows(monkeypatch):
    engine = _fixture_engine()
    seen = []

    monkeypatch.setattr(pc, "_llm_classify",
                        lambda teaser, vocab: (
                            seen.append("classify"), "Mobility")[1])
    monkeypatch.setattr(pc, "_allowlisted_tags", lambda: {"Mobility"})
    monkeypatch.setattr(pc, "_candidate_vocabulary", lambda: ["Mobility"])

    stats = pc.derive_llm_tags(engine, dry_run=True)
    # only the file without an llm row reaches classification
    assert seen == ["classify"]
    assert stats["scanned"] == 1
    assert stats["tagged_items"] == 1


def test_llm_pass_force_reclassifies(monkeypatch):
    engine = _fixture_engine()
    seen = []
    monkeypatch.setattr(pc, "_llm_classify", lambda t, v: (seen.append(t), None)[1])
    monkeypatch.setattr(pc, "_allowlisted_tags", lambda: set())
    monkeypatch.setattr(pc, "_candidate_vocabulary", lambda: [])
    pc.derive_llm_tags(engine, dry_run=True, force=True)
    assert len(seen) == 2  # force bypasses the store gate


def test_scheme_constant_matches_registry_scheme():
    # the legacy "document-type" label must not resurface (D9)
    assert pc.DOCUMENT_TYPE_SCHEME == "paper-types"
