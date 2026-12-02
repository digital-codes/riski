"""Integration tests for quoted-phrase recall (change:
quoted-phrase-search) — live read-only database; skips automatically when
credentials are unavailable. Live-corpus data is asserted corpus-relative:
the expected key sets are computed from the same ILIKE containment probe
the reported user case reproduced manually ("die Anstoß" lives embedded in
Paper/AgendaItem names), never as frozen absolute counts."""

from __future__ import annotations

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration

PROBE_PHRASE = "die Anstoß"
_NAME_TABLES = (("Paper", "name"), ("File", "name"),
                ("AgendaItem", "name"), ("Meeting", "name"))


@pytest.fixture(scope="module")
def engine():
    try:
        from src.db import get_engine
        engine = get_engine()
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except Exception:
        pytest.skip("database unavailable")
    return engine


@pytest.fixture(scope="module")
def expected(engine):
    """{table: set(oparlKey)} of names containing the probe phrase."""
    out = {}
    with engine.connect() as c:
        for table, name_col in _NAME_TABLES:
            keys = {r[0] for r in c.execute(
                text(f'SELECT "oparlKey" FROM "{table}" '
                     f'WHERE "{name_col}" ILIKE :pat'),
                {"pat": f"%{PROBE_PHRASE}%"}).fetchall()}
            if keys:
                out[table] = keys
    if not out:
        pytest.skip(f"corpus contains no '{PROBE_PHRASE}' names")
    return out


def _quoted_run(conn, query, monkeypatch):
    from src.search.pgHybridSearch import hybrid_candidates

    monkeypatch.delenv("RISKI_PHRASE_RECALL", raising=False)
    return hybrid_candidates(
        conn, query, [0.01] * 1024, top_k=10,
        signals={"lexical": True, "name_vectors": False,
                 "content_vectors": False})


class TestQuotedPhraseRecall:
    def test_phrase_recalls_names_containing_it(self, engine, expected, monkeypatch):
        with engine.connect() as conn:
            hyb = _quoted_run(conn, f'suche "{PROBE_PHRASE}"', monkeypatch)
        got = {(m["type"], m["oparlKey"]) for m in hyb["matched_entities"]}
        want = {(t, k) for t, keys in expected.items() for k in keys}
        assert got & want, "phrase candidates recall names containing the phrase"

    def test_phrase_provenance_on_recalled_keys(self, engine, expected, monkeypatch):
        with engine.connect() as conn:
            hyb = _quoted_run(conn, f'suche "{PROBE_PHRASE}"', monkeypatch)
        for m in hyb["matched_entities"]:
            if m["oparlKey"] in expected.get(m["type"], set()):
                sig = m["signals"]
                assert sig.get("lexical") is True
                assert sig.get("phrase_match") == PROBE_PHRASE
                assert sig.get("lexical_sim", 0) >= 0.5, \
                    "containment extent scores like a strong lexical hit"

    def test_kill_switch_restores_pre_change_recall(self, engine, expected, monkeypatch):
        from src.search.pgHybridSearch import hybrid_candidates

        monkeypatch.setenv("RISKI_PHRASE_RECALL", "0")
        with engine.connect() as conn:
            quoted = hybrid_candidates(
                conn, f'suche "{PROBE_PHRASE}"', [0.01] * 1024, top_k=10,
                signals={"lexical": True, "name_vectors": False,
                         "content_vectors": False})
            plain = hybrid_candidates(
                conn, f"suche {PROBE_PHRASE}", [0.01] * 1024, top_k=10,
                signals={"lexical": True, "name_vectors": False,
                         "content_vectors": False})
        # with the recall dead, quoting must not add candidates over the
        # plain-text behaviour (identical query text after quote removal)
        assert {m["id"] for m in quoted["matched_entities"]} == \
               {m["id"] for m in plain["matched_entities"]}
        assert all("phrase_match" not in m["signals"]
                   for m in quoted["matched_entities"])


@pytest.fixture(scope="module")
def chunk_hits(engine):
    """Files whose stored TEXT contains the probe phrase while their names
    do not (corpus-relative; the reported "die Anstoß" case: 19 files)."""
    with engine.connect() as c:
        keys = {r[0] for r in c.execute(
            text('SELECT f."oparlKey" FROM "File_chunks" fc '
                 'JOIN "File" f ON f.sid = fc.file_sid '
                 'WHERE fc.text ILIKE :pat '
                 'AND f.name NOT ILIKE :pat'),
            {"pat": f"%{PROBE_PHRASE}%"}).fetchall()}
    if len(keys) < 3:
        pytest.skip("corpus has too few body-text phrase hits")
    return keys


class TestQuotedPhraseBodyText:
    """change: phrase-recall-chunk-text — quoted phrases match File_chunks
    text containment and surface files whose names lack the phrase."""

    def test_body_text_hits_are_recalled(self, engine, chunk_hits, monkeypatch):
        with engine.connect() as conn:
            hyb = _quoted_run(conn, f'suche "{PROBE_PHRASE}"', monkeypatch)
        got = {m["oparlKey"] for m in hyb["matched_entities"]
               if m["type"] == "File"}
        assert chunk_hits & got, \
            "body-text phrase containment recalls the file answer set"

    def test_body_text_provenance_carries_chunk(self, engine, chunk_hits, monkeypatch):
        with engine.connect() as conn:
            hyb = _quoted_run(conn, f'suche "{PROBE_PHRASE}"', monkeypatch)
        fc = {c["oparlKey"]: c["signals"]
              for c in hyb["file_candidates"]
              if c["oparlKey"] in chunk_hits}
        assert fc, "chunk-text hits reach the File answer set"
        for key, sig in fc.items():
            assert sig.get("phrase_match") == PROBE_PHRASE
            assert isinstance(sig.get("phrase_chunk"), int)

    def test_kill_switch_covers_body_text(self, engine, chunk_hits, monkeypatch):
        from src.search.pgHybridSearch import hybrid_candidates

        monkeypatch.setenv("RISKI_PHRASE_RECALL", "0")
        with engine.connect() as conn:
            hyb = hybrid_candidates(
                conn, f'suche "{PROBE_PHRASE}"', [0.01] * 1024, top_k=10,
                signals={"lexical": True, "name_vectors": False,
                         "content_vectors": False})
        hits = {c["oparlKey"] for c in hyb["file_candidates"]} & chunk_hits
        assert not hits, "kill switch disables body-text phrase recall too"


class TestChunkTextIndex:
    """change: phrase-recall-chunk-text — the trigram index on
    File_chunks.text is created by both pgGen and the API self-heal, and
    accelerates (at least enables) the containment queries."""

    def _index_exists(self, c):
        return c.execute(text(
            "SELECT 1 FROM pg_indexes WHERE indexname = 'idx_file_chunks_text_trgm'"
        )).scalar() is not None

    def test_api_self_heal_creates_index(self, engine, monkeypatch):
        from src.search.apiServer import ensure_phrase_text_index

        with engine.begin() as c:
            c.execute(text("DROP INDEX IF EXISTS idx_file_chunks_text_trgm"))
        assert ensure_phrase_text_index(engine) is True
        with engine.connect() as c:
            assert self._index_exists(c)

    def test_pgGen_schema_creates_index(self, engine):
        from sqlalchemy import text as _t

        from src.pgGen import ensure_project_schema

        with engine.begin() as c:
            c.execute(_t("DROP INDEX IF EXISTS idx_file_chunks_text_trgm"))
        ensure_project_schema(engine)
        with engine.connect() as c:
            assert self._index_exists(c)
