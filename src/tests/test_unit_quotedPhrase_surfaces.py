"""Unit tests for the quoted-phrase query surfaces (change:
quoted-phrase-search) — LLM/embedding-facing stages receive the quote-free
bare query; recall keeps the raw form."""

import pytest


def _canned_chat(captured, content="Zusammenfassung: die Anstoß — Beschluss beigelegt."):
    import json as _json

    def fake_chat(messages, *a, **k):
        captured.append(messages)
        return {"content": content, "usage": {"total_tokens": 12}}
    return fake_chat


def _user_content(captured):
    return next(m["content"] for m in captured[0] if m["role"] == "user")


class TestSearchStageEmbedsBare:
    def test_vector_path_embeds_bare_and_echoes_raw(self, monkeypatch):
        import src.search.pgTimeline as tl

        recorded = []
        monkeypatch.setattr(tl, "call_embedding_model",
                            lambda text, *a, **k: (recorded.append(text) or [0.01] * 1024))
        monkeypatch.setattr(tl, "query_vector_similarity", lambda s, v, k: [])

        class FakeSes:
            pass

        res = tl.search_stage(FakeSes(), 'suche "die Anstoß"', top_k=3, hybrid=False)
        assert recorded == ["suche die Anstoß"]
        assert res["query"] == 'suche "die Anstoß"'  # raw echo preserved

    def test_hybrid_path_passes_raw_and_embeds_bare(self, monkeypatch):
        import src.search.pgHybridSearch as h
        import src.search.pgTimeline as tl

        hybrid_seen = {}
        monkeypatch.setattr(
            h, "hybrid_candidates",
            lambda conn, query, *a, **kw: (hybrid_seen.update(query=query)
                                           or {"matched_entities": [],
                                               "file_candidates": []}))
        monkeypatch.setattr(h, "facets", lambda conn: {})
        recorded = []
        monkeypatch.setattr(tl, "call_embedding_model",
                            lambda text, *a, **k: (recorded.append(text) or [0.01] * 1024))

        kg = pytest.importorskip("src.kg.kgQueries")
        monkeypatch.setattr(kg, "topic_focus_for_query", lambda q: None)

        class FakeConn:
            def execute(self, *a, **k):
                return []

        class FakeSes:
            def connection(self):
                return FakeConn()

        res = tl.search_stage(FakeSes(), 'suche "die Anstoß"', top_k=3)
        assert hybrid_seen["query"] == 'suche "die Anstoß"'  # raw for phrase parsing
        assert recorded and all('"' not in t for t in recorded)  # bare embeddings


class TestRerankPromptBare:
    def test_search_stage_rerank_calls_get_bare(self, monkeypatch):
        import src.search.pgHybridSearch as h
        import src.search.pgTimeline as tl

        monkeypatch.setattr(tl, "call_embedding_model",
                            lambda text, *a, **k: [0.01] * 1024)
        monkeypatch.setattr(
            h, "hybrid_candidates",
            lambda conn, *a, **kw: {
                "matched_entities": [{"id": "File_K1", "type": "File",
                                      "oparlKey": "K1", "name": "n",
                                      "score": 0.9,
                                      "signals": {"lexical": True,
                                                  "lexical_sim": 0.9}}],
                "file_candidates": [{"oparlKey": "K1", "score": 0.9,
                                     "signals": {"lexical": True,
                                                 "lexical_sim": 0.9}}]})
        monkeypatch.setattr(h, "facets", lambda conn: {})
        kg = pytest.importorskip("src.kg.kgQueries")
        monkeypatch.setattr(kg, "topic_focus_for_query", lambda q: None)

        listwise_seen, rerank_seen = {}, {}
        monkeypatch.setattr(tl, "listwise_rerank",
                            lambda query, *a, **kw:
                            (listwise_seen.update(query=query) or {}))
        monkeypatch.setattr(tl, "call_reranking_model",
                            lambda query, docs, top_n=0:
                            (rerank_seen.update(query=query) or [1.0] * len(docs)))
        monkeypatch.setattr(tl, "chunk_text", lambda s, k, c: "Inhaltstext")

        # sid resolution after the rerank calls: fake reflection + canned row
        from types import SimpleNamespace

        import sqlalchemy

        def fake_table(name, metadata, autoload_with=None):
            cols = SimpleNamespace(**{
                k: sqlalchemy.Column(k, sqlalchemy.String)
                for k in ("sid", "oparlKey", "name", "filename", "oparlId",
                          "downloadurl", "date")})
            return SimpleNamespace(name=name, c=cols)

        monkeypatch.setattr(tl, "Table", fake_table)

        class FakeRow:
            def __init__(self):
                self.sid = 1
                self.oparlKey = "K1"
                self.name = "Antrag betreffend die Anstoß"
                self.filename = "00000001.pdf"
                self.oparlId = "http://x"
                self.downloadurl = "http://x.pdf"
                self.date = "2026-01-10"

        class FetchConn:
            def execute(self, stmt, *a, **k):
                return SimpleNamespace(fetchall=lambda: [FakeRow()])

        class FetchEngine:
            def connect(self):
                import contextlib
                return contextlib.nullcontext(FetchConn())

        class FakeSes:
            def connection(self):
                return FetchConn()

            def get_bind(self):
                return FetchEngine()

        tl.search_stage(FakeSes(), 'suche "die Anstoß"', top_k=3)
        assert listwise_seen["query"] == "suche die Anstoß"
        assert rerank_seen["query"] == "suche die Anstoß"


class TestSummarizerPromptBare:
    def test_summary_prompt_excludes_quotes(self, monkeypatch):
        from src.search.pgResultSummarizer import ResultSummarizer

        captured = []
        monkeypatch.setattr(ResultSummarizer, "_model_available",
                            lambda self: True)
        monkeypatch.setattr(ResultSummarizer, "_protocol_info",
                            lambda self, keys: {})
        monkeypatch.setattr(ResultSummarizer, "_grounding_blocks",
                            lambda self, files: {})
        monkeypatch.setattr(ResultSummarizer, "_file_text",
                            lambda self, key, full=False, chunk_index=None:
                            ("Teasertext ohne Namen", None))

        import src.search.pgResultSummarizer as mod
        monkeypatch.setattr(mod.remote, "chat", _canned_chat(captured))

        class FakeSes:
            def execute(self, *a, **k):
                raise AssertionError("no DB in this unit test")

        result = {"query": 'suche "die Anstoß"',
                  "top_files": [{"oparlKey": "K1", "sid": 1,
                                 "name": "Antrag betreffend die Anstoß",
                                 "fileName": "00000001.pdf",
                                 "date": "2026-01-10", "distance": None,
                                 "match": {}}]}
        out = ResultSummarizer(FakeSes()).summarize(result)
        assert out.get("summary")
        msg = _user_content(captured)
        assert "Frage: suche die Anstoß" in msg
        assert '"' not in msg


class TestBlockExpandQueryTerms:
    def test_phrase_rides_as_one_term(self):
        from src.search.pgTimeline import _block_expand_query_terms
        terms = _block_expand_query_terms('suche "die Anstoß" im Rat', [])
        assert "die anstoß" in terms
        assert "die" not in terms  # word-splitting never cuts the phrase
        assert "rat" in terms

    def test_phrase_keeps_stop_terms_verbatim(self):
        from src.search.pgTimeline import _block_expand_query_terms
        stops = ["karlsruhe"]
        terms = _block_expand_query_terms('"Anstoß Karlsruhe" Bericht', stops)
        assert "anstoß karlsruhe" in terms          # phrase exempt
        assert "karlsruhe" not in terms             # not stripped inline
        assert "bericht" in terms                   # unquoted words as before

    def test_unquoted_behaviour_unchanged(self):
        from src.search.pgTimeline import _block_expand_query_terms
        terms = _block_expand_query_terms("Bericht Wasserstoff Karlsruhe",
                                          ["karlsruhe"])
        assert terms == ["bericht", "wasserstoff"]

    def test_short_phrases_fall_back_to_words(self):
        from src.search.pgTimeline import _block_expand_query_terms
        terms = _block_expand_query_terms('"a" "a b" Anstoß', [])
        assert "a" not in terms  # len < 3 — dropped
        assert "a b" in terms    # exactly at the threshold — kept
        assert "anstoß" in terms


class TestRefineChunkPrecedence:
    """phrase-recall-chunk-text — refine reads content_chunk first, then
    phrase_chunk from the match metadata."""

    def test_content_chunk_wins(self):
        match = {"content_chunk": 4, "phrase_chunk": 2}
        ci = match.get("content_chunk")
        if ci is None:
            ci = match.get("phrase_chunk")
        assert ci == 4

    def test_phrase_chunk_is_fallback(self):
        match = {"phrase_chunk": 2}
        ci = match.get("content_chunk")
        if ci is None:
            ci = match.get("phrase_chunk")
        assert ci == 2

    def test_selection_is_code_not_test_only(self):
        # guard against the expression drifting out of the summarizer
        import inspect

        from src.search.pgResultSummarizer import ResultSummarizer
        src = inspect.getsource(ResultSummarizer.summarize)
        assert "phrase_chunk" in src
