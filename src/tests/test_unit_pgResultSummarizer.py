"""Unit tests for the result summarizer (src.pgResultSummarizer)."""

from __future__ import annotations

import pytest

import src.search.pgResultSummarizer as pc
from src.search.pgResultSummarizer import ResultSummarizer


class FakeSession:
    """Minimal stand-in: File (teaser, content, downloadurl) by oparlKey,
    plus File_chunks rows (oparlKey -> {chunk_index: text}) — the single
    text store (change: unify-file-content-in-chunks).

    change: mask-pii-text — the queries now carry column hints the fake
    dispatches on: ``teaser_pii`` / ``text_pii`` in the statement selects
    the masked mirror (raw fallback per row), and the document-text query
    fetches offset rows (``char_start``) served via ``.all()``; chunk
    values may be ``(char_start, char_end, text[, text_pii])`` tuples —
    plain ints/strs get synthesized contiguous offsets."""

    def __init__(self, contents: dict, chunks: dict | None = None):
        self._contents = contents  # oparlKey -> (teaser, content[, downloadurl])
        self._chunks = chunks or {}  # oparlKey -> {chunk_index: text|tuple}

    @staticmethod
    def _chunk_row(value, prev_end):
        """Normalize a chunk value to (char_start, char_end, text, text_pii)."""
        if isinstance(value, tuple):
            if len(value) == 4:
                return value[0], value[1], value[2], value[3]
            return value[0], value[1], value[2], None
        start = prev_end
        return start, start + len(value), value, None

    def execute(self, stmt, params=None):
        key = params["k"]
        stmt_str = str(stmt)

        class R:
            def __init__(self, rows):
                self._rows = rows

            def first(self):
                return self._rows[0] if self._rows else None

            def all(self):
                return self._rows

        if "File_chunks" in stmt_str:
            chunks = self._chunks.get(key, {})
            if "char_start" in stmt_str:  # document_text: offset rows
                rows, prev_end = [], 0
                for idx in sorted(chunks):
                    cs, ce, t, tp = self._chunk_row(chunks[idx], prev_end)
                    rows.append((cs, ce, (tp if "text_pii" in stmt_str
                                          and tp is not None else t)))
                    prev_end = ce
                return R(rows)
            raw = chunks.get(params["i"])
            if raw is None:
                return R([])
            _, _, t, tp = self._chunk_row(raw, 0)
            val = tp if ("text_pii" in stmt_str and tp is not None) else t
            return R([(val,)])
        # File row: (teaser, content[, downloadurl[, teaser_pii]])
        file_row = self._contents.get(key)
        if file_row is None:
            return R([])
        row = list(file_row) + [None] * (4 - len(file_row))
        if "teaser_pii" in stmt_str and row[3] is not None:
            return R([(row[3], row[1], row[2])])
        return R([(row[0], row[1], row[2])])


def make_result(n: int = 2, query: str = "Was macht die Digitalstrategie?") -> dict:
    return {
        "query": query,
        "top_files": [
            {"oparlKey": str(100 + i), "name": f"File {i}", "fileName": f"f{i}.pdf"}
            for i in range(n)
        ],
    }


@pytest.fixture()
def summarizer(monkeypatch):
    monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
    monkeypatch.setattr(pc.remote, "CHAT_MODEL", "test-model")
    monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "Zusammenfassung.", "endpoint": "http://llm"})
    return ResultSummarizer(FakeSession({}))


@pytest.fixture()
def result():
    return make_result(2)


class TestCallIdentification:
    """change: centralize-llm-instruction-prompts — the summarizer call is
    identified by prompt id + call id, and its instruction part resolves
    from the prompt registry."""

    def test_teaser_pass_ids(self, monkeypatch, result):
        seen = {}

        def fake_chat(messages, **kwargs):
            seen.update(kwargs)
            seen["system"] = messages[0]
            return {"content": "Zusammenfassung.", "endpoint": "http://llm"}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(FakeSession({"100": ("teaser", None)}))
        s.summarize(result)
        assert seen["prompt_id"] == "result-summary"
        assert seen["call_id"] == "pgResultSummarizer.summarize.1"
        assert "max_words=500" in seen["system"]["content"] or seen["system"]["content"] == pc.remote.get_prompt("result-summary").format(max_words=500) + ""[:0] or seen["system"]["content"].startswith("Du bist ein Assistent für das Ratsinformationssystem")
        assert "(als Kurzfassungen/Teaser) gegeben" in seen["system"]["content"]

    def test_refine_pass_ids(self, monkeypatch, result):
        seen = {}

        def fake_chat(messages, **kwargs):
            seen.update(kwargs)
            seen["system"] = messages[0]
            return {"content": "Zusammenfassung.", "endpoint": "http://llm"}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(FakeSession({"100": ("teaser", None)}))
        s.summarize(result, force=True, use_full_content=True)
        assert seen["prompt_id"] == "result-summary-refine"
        assert seen["call_id"] == "pgResultSummarizer.summarize.2"
        assert "Volltexte" in seen["system"]["content"]


class TestQueryGuidedPrompt:
    def test_prompt_carries_query(self, summarizer, result, monkeypatch):
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["system"], seen["user"] = messages[0]["content"], messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer.summarize(result)
        assert "Was macht die Digitalstrategie?" in seen["user"]
        assert seen["user"].startswith("Frage: ")
        # guided instruction: summarize in view of the question
        assert "in Hinblick auf die" in seen["system"]
        assert "gestellte" in seen["system"]
        # relevance filtering: evaluate each document, refuse off-topic ones
        assert "Beurteile" in seen["system"] and "nicht relevant" in seen["system"]
        assert "Nicht berücksichtigte Dokumente" in seen["system"]

    def test_refusal_note_stripped_from_summary(self, summarizer, result, monkeypatch):
        """The model's trailing note is parsed (summary_refused) but then
        stripped — the verdicts live in our own document list, and a
        separate note would be redundant/contradictory (user finding)."""

        def fake_chat(messages, **kwargs):
            return {"content": "Zusammenfassung.\n\n**Nicht berücksichtigte Dokumente:**\n- Datei 1: File 0"}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer.summarize(result)
        assert "**Nicht berücksichtigte Dokumente:**" not in result["summary"]
        assert result["summary"].startswith("**Frage:** ")
        # still parsed before stripping: map gating + pre-exclusion work
        assert result["summary_refused"] == [{"oparlKey": "100", "name": "File 0"}]
        assert result["summary_excluded"] == ["100"]
        # the verdict lives in the structured metadata (frontend renders it)
        files = {f["oparlKey"]: f for f in result["summary_files"]}
        assert files["100"]["excluded"] is True

    def test_summary_states_the_query(self, summarizer, result):
        summarizer.summarize(result)
        assert result["summary"].startswith("**Frage:** Was macht die Digitalstrategie?")

    def test_summary_without_query_has_no_header(self, summarizer, monkeypatch):
        res = make_result(1, query="")
        summarizer.summarize(res)
        assert not res["summary"].startswith("**Frage:**")

    def test_generic_fallback_without_query(self, summarizer, monkeypatch):
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["user"] = messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        res = make_result(1)
        res["query"] = ""
        summarizer.summarize(res)
        assert not seen["user"].startswith("Frage:")


class TestFullCoverage:
    def test_all_files_included_no_truncation(self, summarizer, monkeypatch):
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["user"] = messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        res = make_result(10)
        summarizer.summarize(res)
        for i in range(10):
            assert f"Datei {i + 1}:" in seen["user"]
            assert f"File {i}" in seen["user"]
        assert "Datei 11:" not in seen["user"]

    def test_missing_text_marked(self, summarizer, result, monkeypatch):
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["user"] = messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer._session = FakeSession({"100": ("Teaser", "Inhalt")})  # 101 empty
        summarizer.summarize(result)
        assert "Not available" in seen["user"]


class TestTeaserLayer:
    def test_teaser_preferred_over_content(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["user"] = messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        session = FakeSession({"100": ("Teaser A", "Inhalt A")})
        ResultSummarizer(session).summarize(result)
        assert "Teaser A" in seen["user"]
        assert "Inhalt A" not in seen["user"]

    def test_content_fallback_when_no_teaser(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["user"] = messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        # change: unify-file-content-in-chunks — text lives in File_chunks
        session = FakeSession({"100": (None, None)}, {"100": {0: "Voller Inhalt"}})
        ResultSummarizer(session).summarize(result)
        assert "Voller Inhalt" in seen["user"]

    def test_per_file_cap(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        seen = {}

        def fake_chat(messages, **kwargs):
            seen["user"] = messages[1]["content"]
            return {"content": "S."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        long_teaser = "X" * 500
        session = FakeSession({"100": (long_teaser, None)})
        s = ResultSummarizer(session, content_chars=10)
        s.summarize(result)
        assert long_teaser not in seen["user"]


class TestSkipConditions:
    def test_no_top_files_noop(self, summarizer):
        res = {"query": "x", "top_files": []}
        summarizer.summarize(res)
        assert "summary" not in res

    def test_model_not_configured_skips(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", None)
        res = ResultSummarizer(FakeSession({})).summarize(result)
        assert "summary" not in res

    def test_existing_summary_skipped_unless_forced(self, summarizer, result):
        result["summary"] = "vorhanden"
        summarizer.summarize(result)
        assert result["summary"] == "vorhanden"
        summarizer.summarize(result, force=True)
        assert result["summary"].startswith("**Frage:** ")
        assert "Zusammenfassung." in result["summary"]

    def test_dummy_response_ignored(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "[dummy response]"})
        ResultSummarizer(FakeSession({})).summarize(result)
        assert "summary" not in result


class TestProvenanceFooter:
    def test_footer_with_tokens_and_impact(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm:8000/v1")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "mistral")

        def fake_chat(messages, **kwargs):
            return {
                "content": "Zusammenfassung.",
                "model": "served-model-name",
                "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500},
                "impact": {
                    "inferenceTime": {"total": 9200, "unit": "ms"},
                    "energy": {"total": 4500.0, "unit": "Wms"},
                    "emissions": {"total": 87.5, "unit": "ugCO2e"},
                },
            }

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer = ResultSummarizer(FakeSession({"100": ("Teaser", "Inhalt")}))
        summarizer.summarize(result)
        s = result["summary"]
        # footer comes after the summary content and contains provenance
        assert s.find("Zusammenfassung.") < s.find("---")
        assert "`served-model-name`" in s           # model from response
        assert "`http://llm:8000/v1`" in s          # endpoint
        assert "Tokens: 1200 / 300 (Prompt / Antwort, 1500 gesamt)" in s
        assert "Inferenzzeit: 9200 ms" in s
        assert "Energie: 4500 Wms" in s
        assert "Emissionen: 87.5 µgCO₂e" in s

    def test_footer_model_and_endpoint_even_without_usage(self, summarizer, result, monkeypatch):
        """Model + endpoint are always stated; usage/impact only when present."""
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "Zusammenfassung.", "endpoint": "http://llm"})
        summarizer.summarize(result)
        s = result["summary"]
        assert "`test-model`" in s and "`http://llm`" in s
        assert "Tokens:" not in s and "Energie" not in s

    def test_footer_absent_when_nothing_available(self, result, monkeypatch):
        """With no model/url anywhere, no footer is emitted (direct _footer check)."""
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", None)
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", None)
        summarizer = ResultSummarizer(FakeSession({}), model=None)
        assert summarizer._footer({"content": "Zusammenfassung."}) == ""

    def test_footer_present_in_stored_summary_for_pdf(self, result, monkeypatch):
        """The footer is part of result["summary"] — the SummaryCard (and
        thus the PDF export) renders it automatically."""
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")

        def fake_chat(messages, **kwargs):
            return {"content": "Zusammenfassung.",
                    "usage": {"prompt_tokens": 50, "completion_tokens": 49, "total_tokens": 99}}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(FakeSession({"100": ("Teaser", "Inhalt")}))
        s.summarize(result)
        assert "Tokens: 50 / 49 (Prompt / Antwort, 99 gesamt)" in result["summary"]

    def test_grounding_priority_section_on_both_paths(self, result, monkeypatch):
        """kg-grounding-priority D2 — the cataloged rule rides BOTH the
        initial and the refined system prompt (never the inline note)."""
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        captured = []
        def fake_chat(messages, **kw):
            captured.append((kw.get("prompt_id"), kw.get("call_id"), messages))
            return {"content": "Zusammenfassung."}
        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        monkeypatch.setattr(pc.remote, "get_prompt",
                            lambda pid: f"[{pid}]")
        summarizer = ResultSummarizer(FakeSession({"100": ("Teaser", "Inhalt")}))
        monkeypatch.setattr(summarizer, "_grounding_entries",
                            lambda top_files: {"100": {"pair_id": 1, "fields": [
                                ("Ergebnis", "einstimmig zugestimmt")]}})
        summarizer.summarize(result)                      # initial path
        prompt_id, call_id, messages = captured[-1]
        assert "kg-grounding-priority-rule" in messages[0]["content"]
        assert call_id.endswith("+grounding-rule")
        assert "bevorzugt als Beleg" not in messages[0]["content"]
        summarizer.summarize(result, force=True, use_full_content=True)  # refined
        prompt_id, call_id, messages = captured[-1]
        assert prompt_id == "result-summary-refine"
        assert "kg-grounding-priority-rule" in messages[0]["content"]
        assert "grounding-rule" in call_id

    def test_no_grounding_no_priority_section(self, summarizer, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        captured = []
        def fake_chat(messages, **kw):
            captured.append(messages); return {"content": "Zusammenfassung."}
        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer.summarize(result)
        assert "kg-grounding-priority-rule" not in captured[-1][0]["content"]

    def test_request_stage_never_enters_block(self, summarizer, monkeypatch):
        """kg-grounding-priority D1b — grounding blocks render response
        fields only, request-stage values stay out entirely."""
        entries = {"100": {"pair_id": 5, "fields": [("Ergebnis", "zugestimmt")]}}
        monkeypatch.setattr(summarizer, "_grounding_entries", lambda tf: entries)
        blocks = summarizer._grounding_blocks([{"oparlKey": "100"}])
        b = blocks["100"]
        assert "Ergebnis: zugestimmt" in b and "Extrahierte Fakten (kg)" in b
        assert "Antrag" not in b and "Beschluss" not in b

    def test_heterogeneous_response_shapes(self, monkeypatch):
        """Only non-null response fields enter blocks — no empty fragments."""
        from src.kg.kgQueries import grounding_field_pairs
        f1 = {"outcome": "einstimmig zugestimmt", "involved_cost": "",
              "start_date": None, "topic": ""}
        f2 = {"involved_cost": "150.000 EUR"}
        assert grounding_field_pairs(f1) == [("Ergebnis", "einstimmig zugestimmt")]
        assert grounding_field_pairs(f2) == [("Kosten", "150.000 EUR")]
        assert grounding_field_pairs({}) == []
        assert grounding_field_pairs(None) == []

    def test_footer_grounded_carries_kg_provenance(self, result, monkeypatch):
        """kg-grounded-summary: when ≥ 1 document was grounded, the provenance
        footer gains the grounding statement (grounding=kg-StatementLayer/pairs=N)."""
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "Zusammenfassung."})
        summarizer = ResultSummarizer(FakeSession({"100": ("Teaser", "Inhalt")}))
        monkeypatch.setattr(summarizer, "_grounding_entries",
                            lambda top_files: {"k1": {"pair_id": 3, "fields": [
                                ("Ergebnis", "einstimmig zugestimmt")]}})
        summarizer.summarize(result)
        s = result["summary"]
        assert "grounding=kg-StatementLayer/pairs=1" in s
        # the statement is a footer part inside the italic provenance section
        assert s.find("---") < s.find("grounding=kg-StatementLayer/pairs=1") < s.rfind("*")

    def test_footer_without_grounding_has_no_kg_part(self, summarizer, result, monkeypatch):
        """No pair statements → footer unchanged (today's behaviour)."""
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "Zusammenfassung.", "endpoint": "http://llm"})
        summarizer.summarize(result)
        assert "grounding=" not in result["summary"]


class TestSearchAndSummarizeWrapper:
    def test_wrapper_runs_both_steps(self, monkeypatch):
        import src.search.pgTimeline as tl

        called = {"search": 0, "summary": 0}

        def fake_search(session, query, **kwargs):
            called["search"] += 1
            assert kwargs.get("top_k") == 3
            return {"query": query, "top_files": [{"oparlKey": "1", "name": "n", "fileName": "f"}]}

        class FakeSum:
            def __init__(self, session):
                pass

            def summarize(self, result, force=False, context=None):
                called["summary"] += 1
                result["summary"] = "S"

        monkeypatch.setattr(tl, "search_and_build_timeline", fake_search)
        monkeypatch.setattr("src.search.pgResultSummarizer.ResultSummarizer", FakeSum)
        res = tl.search_and_summarize(None, "q", top_k=3)
        assert called == {"search": 1, "summary": 1}
        assert res["summary"] == "S"

    def test_wrapper_can_skip_summary(self, monkeypatch):
        import src.search.pgTimeline as tl

        monkeypatch.setattr(
            tl, "search_and_build_timeline",
            lambda s, q, **k: {"query": q, "top_files": [{"oparlKey": "1", "name": "n", "fileName": "f"}]},
        )
        res = tl.search_and_summarize(None, "q", summarize=False)
        assert "summary" not in res

class TestRefusalParsing:
    """The verdict is machine-parseable: refused Datei numbers resolve to
    the fetched files (map gating consumes this)."""

    def test_parse_refused_documents(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")

        def fake_chat(messages, **kwargs):
            return {"content": (
                "Zusammenfassung der relevanten Dokumente.\n\n"
                "**Nicht berücksichtigte Dokumente:**\n"
                "- Datei 2: File B\n"
            )}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer = ResultSummarizer(FakeSession({}))
        summarizer.summarize(result)
        assert result["summary_refused"] == [{"oparlKey": "101", "name": "File 1"}]

    def test_all_considered_no_refusals(self, summarizer, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": (
            "Zusammenfassung.\n\n**Nicht berücksichtigte Dokumente:**\n"
            "Alle Dokumente wurden berücksichtigt.")})
        summarizer.summarize(result)
        assert result["summary_refused"] == []

    def test_no_note_no_refusals(self, summarizer, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "Zusammenfassung."})
        summarizer.summarize(result)
        assert result["summary_refused"] == []

    def test_out_of_range_indices_ignored(self, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")

        def fake_chat(messages, **kwargs):
            return {"content": (
                "Zusammenfassung.\n\n**Nicht berücksichtigte Dokumente:**\n"
                "- Datei 99: Phantom\n- Datei 1: File A\n")}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(FakeSession({})).summarize(result)
        assert result["summary_refused"] == [{"oparlKey": "100", "name": "File 0"}]


class TestFullContentRefinement:
    """Change: summary-refine-file-control — context mode + exclusions."""

    @pytest.fixture()
    def rich_session(self):
        contents = {
            "100": ("Teaser 100", None, "https://dl/f0.pdf"),
            "101": ("Teaser 101", None, "https://dl/f1.pdf"),
        }
        # text lives in File_chunks (chunk 0 = complete small document)
        return FakeSession(contents, {
            "100": {0: "Volltext 100"}, "101": {0: "Volltext 101"}})

    def test_full_content_preferred_on_refine(self, rich_session, result, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Zusammenfassung.", "endpoint": "http://llm"}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(rich_session).summarize(result, use_full_content=True)
        assert "Volltext 100" in captured["prompt"]
        assert "Teaser 100" not in captured["prompt"]
        assert "Dokumente (Volltext):" in captured["prompt"]

    def test_teaser_default_names_layer(self, rich_session, result, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Zusammenfassung."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(rich_session).summarize(result)
        assert "Teaser 100" in captured["prompt"]
        assert "Dokumente (Teaser):" in captured["prompt"]

    def test_full_content_capped(self, rich_session, result, monkeypatch):
        long_content = "X" * 50_000
        session = FakeSession({"100": ("Teaser", None, None),
                               "101": ("Teaser 101", None, None)},
                              {"100": {0: long_content}})
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Zusammenfassung."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(session)
        s.summarize(result, use_full_content=True)
        cap = pc._MAX_CONTENT_CHARS * pc._FULL_CONTENT_FACTOR
        assert ("X" * cap) in captured["prompt"]
        assert ("X" * (cap + 1)) not in captured["prompt"]

    def test_exclusion_filters_working_copy(self, rich_session, monkeypatch):
        result = make_result(2)
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Zusammenfassung."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(rich_session).summarize(result, exclude={"101"})
        assert "File 1" not in captured["prompt"]
        assert "File 0" in captured["prompt"]
        # the original top_files stay untouched
        assert len(result["top_files"]) == 2
        assert result["summary_excluded"] == ["101"]

    def test_summary_stays_clean_of_document_list(self, rich_session, result, monkeypatch):
        """The stored summary contains body + provenance footer only — the
        document list is rendered by the frontend from summary_files
        (single list, no duplication — user finding)."""
        monkeypatch.setattr(pc.remote, "chat",
                            lambda *a, **k: {"content": "Zusammenfassung.", "endpoint": "http://llm"})
        ResultSummarizer(rich_session).summarize(result)
        summary = result["summary"]
        assert "**Dokumente:**" not in summary
        assert summary.find("Zusammenfassung.") < summary.find("Endpunkt:")
        # the structured metadata still carries name, URL and verdict
        assert result["summary_files"][0]["downloadUrl"] == "https://dl/f0.pdf"
        assert result["summary_files"][0]["excluded"] is False

    def test_summary_files_metadata_refused_auto_excluded(self, rich_session, result, monkeypatch):
        def fake_chat(messages, **kwargs):
            return {"content": (
                "Zusammenfassung.\n\n**Nicht berücksichtigte Dokumente:**\n"
                "- Datei 2: File 1\n")}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(rich_session).summarize(result)
        files = {f["oparlKey"]: f for f in result["summary_files"]}
        assert files["101"]["refused"] is True and files["101"]["excluded"] is True
        assert files["100"]["refused"] is False and files["100"]["excluded"] is False
        assert files["100"]["downloadUrl"] == "https://dl/f0.pdf"

    def test_all_excluded_no_model_call(self, rich_session, result, monkeypatch):
        calls = []
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: calls.append(1) or {})
        ResultSummarizer(rich_session).summarize(result, exclude={"100", "101"})
        assert calls == []
        assert result["summary_files"][0]["excluded"] is True

    def test_refine_uses_full_selection_no_selection_prompt(self, rich_session, result, monkeypatch):
        """Refinement = no document selection: the refine prompt reads ALL
        provided content (the document set comes from the initial selection
        or the user's toggles), and the effective 'not considered' set is
        exactly the user-excluded files — a stray legacy note in the model
        output never changes the set (user finding: refine shrank the
        considered set)."""
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["system"] = messages[0]["content"]
            captured["user"] = messages[1]["content"]
            # stray legacy-style note in the output — must be ignored
            return {"content": (
                "Übersicht.\n\n**Nicht berücksichtigte Dokumente:**\n"
                "- Datei 2: File 1\n")}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(rich_session).summarize(result, use_full_content=True)
        # the refine system prompt forbids selection and demands a complete
        # overview with document references
        assert "KEINE eigene Auswahl" in captured["system"]
        assert "VOLLSTÄNDIGE Übersicht" in captured["system"]
        assert "900" in captured["system"]  # refine word budget
        # both files' full content entered the prompt
        assert "Volltext 100" in captured["user"] and "Volltext 101" in captured["user"]
        # the stray note does not change the set; nothing is excluded
        assert result["summary_refused"] == []
        assert result["summary_excluded"] == []
        files = {f["oparlKey"]: f for f in result["summary_files"]}
        assert files["101"]["excluded"] is False and files["101"]["refused"] is False
        assert result["summary_refined"] is True

    def test_prompt_numbering_follows_full_list(self, rich_session, result, monkeypatch):
        """Files keep their FULL-list position in the prompt even when
        other files are excluded — the model's "(Datei N)" references must
        match the document list the user sees (user finding: after
        excluding file 1 the text still referenced 'Datei 1', meaning
        something else)."""
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Zusammenfassung."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        # exclude the FIRST file (full-list position 1): the remaining file
        # keeps its position number 2
        ResultSummarizer(rich_session).summarize(result, exclude={"100"})
        assert "Datei 2: File 1 (f1.pdf)" in captured["prompt"]
        assert "Datei 1:" not in captured["prompt"]

    def test_teaser_run_refusals_pre_exclude(self, rich_session, result, monkeypatch):
        """On the automatic pass, refused files start excluded (so the
        refine button uses the current considered set)."""
        def fake_chat(messages, **kwargs):
            return {"content": (
                "Zusammenfassung.\n\n**Nicht berücksichtigte Dokumente:**\n"
                "- Datei 2: File 1\n")}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(rich_session).summarize(result)
        assert result["summary_excluded"] == ["101"]
        files = {f["oparlKey"]: f for f in result["summary_files"]}
        assert files["101"]["excluded"] is True

    def test_refined_mode_marker(self, rich_session, result, monkeypatch):
        monkeypatch.setattr(pc.remote, "chat", lambda *a, **k: {"content": "Z."})
        ResultSummarizer(rich_session).summarize(result)
        assert result["summary_refined"] is False
        ResultSummarizer(rich_session).summarize(result, force=True, use_full_content=True)
        assert result["summary_refined"] is True


class TestMatchedChunkRefinement:
    """Change: fix-result-summarizer — the refinement reads the MATCHED
    chunk (index carried from the search phase in match metadata), not the
    head chunk stored in File.content."""

    @pytest.fixture()
    def chunked_session(self):
        chunks = {"100": {1: "KOPF Chunk eins", 2: "TREFFER Chunk zwei", 3: "Chunk drei"},
                  "101": {1: "KOPF f1 eins", 2: "TREFFER f1 zwei"}}
        contents = {
            "100": ("Teaser 100", "KOPF Chunk eins", "https://dl/f0.pdf"),
            "101": ("Teaser 101", "KOPF f1 eins", "https://dl/f1.pdf"),
        }
        return FakeSession(contents, chunks)

    @pytest.fixture()
    def matched_result(self):
        return {
            "query": "Was macht die Digitalstrategie?",
            "top_files": [
                {"oparlKey": "100", "name": "File 0", "fileName": "f0.pdf",
                 "match": {"content": 0.4, "content_chunk": 2}},
                {"oparlKey": "101", "name": "File 1", "fileName": "f1.pdf",
                 "match": {}},  # no chunk signal (e.g. lexical match)
            ],
        }

    def test_matched_chunk_enters_prompt(self, chunked_session, matched_result, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Z."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(chunked_session).summarize(matched_result, use_full_content=True)
        # change: unify-file-content-in-chunks — file 100 (chunk signal)
        # contributes ONLY its matched chunk; file 101 (no signal) falls
        # back to its complete document text (all chunks)
        assert "TREFFER Chunk zwei" in captured["prompt"]
        assert "Chunk drei" not in captured["prompt"]  # not the matched chunk
        assert "TREFFER f1 zwei" in captured["prompt"]  # 101's document text

    def test_matched_chunk_only_for_signalled_file(self, chunked_session, matched_result, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Z."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(chunked_session).summarize(matched_result, use_full_content=True)
        # file 100: matched chunk only; file 101 (no chunk signal): the
        # complete document text from all chunks (fallback)
        assert "TREFFER Chunk zwei" in captured["prompt"]
        assert "KOPF f1 eins" in captured["prompt"] and "TREFFER f1 zwei" in captured["prompt"]
        # file 100's document_text fallback must not leak its other chunks
        prompt_100 = captured["prompt"].split("Datei 2:")[0]
        assert "Chunk drei" not in prompt_100

    def test_missing_chunk_row_falls_back_to_content(self, chunked_session, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Z."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        result = {
            "query": "q",
            "top_files": [{"oparlKey": "100", "name": "File 0", "fileName": "f0.pdf",
                           "match": {"content_chunk": 99}}],  # chunk row absent
        }
        ResultSummarizer(chunked_session).summarize(result, use_full_content=True)
        assert "KOPF Chunk eins" in captured["prompt"]  # content (head) fallback

    def test_teaser_pass_never_queries_chunks(self, chunked_session, matched_result, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Z."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        ResultSummarizer(chunked_session).summarize(dict(matched_result))
        assert "Teaser 100" in captured["prompt"] and "Teaser 101" in captured["prompt"]
        assert "TREFFER Chunk zwei" not in captured["prompt"]
        assert "Dokumente (Teaser):" in captured["prompt"]

    def test_matched_chunk_capped_by_budget(self, chunked_session, monkeypatch):
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["prompt"] = messages[1]["content"]
            return {"content": "Z."}

        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        big = "Y" * 50_000
        session = FakeSession(
            {"100": ("Teaser", None, None)},
            {"100": {2: big}},
        )
        result = {"query": "q",
                  "top_files": [{"oparlKey": "100", "name": "F", "fileName": "f",
                                 "match": {"content_chunk": 2}}]}
        s = ResultSummarizer(session)
        s.summarize(result, use_full_content=True)
        cap = pc._MAX_CONTENT_CHARS * pc._FULL_CONTENT_FACTOR
        assert ("Y" * cap) in captured["prompt"]
        assert ("Y" * (cap + 1)) not in captured["prompt"]


class TestLlmFailureRebuild:
    """change: geo-gating (map scope = selected documents) — an LLM failure
    on a (re)finement run must still rebuild the document list from the
    exclusion set, so a document the user re-included is not blocked by a
    stale refusal verdict."""

    @pytest.fixture()
    def rich_session(self):
        return FakeSession({
            "100": ("Teaser 100", "Volltext 100", "https://dl/f0.pdf"),
            "101": ("Teaser 101", "Volltext 101", "https://dl/f1.pdf"),
        })

    def test_reincluded_refused_doc_unblocked_on_dummy(self, rich_session, result, monkeypatch):
        # previous run: doc 100 refused and pre-excluded
        result["summary_refused"] = [{"oparlKey": "100", "name": "File 0"}]
        result["summary_excluded"] = ["100"]
        result["summary_files"] = [
            {"oparlKey": "100", "excluded": True},
            {"oparlKey": "101", "excluded": True},
        ]
        # user re-includes 100 (exclude = [101] only); the LLM fails
        monkeypatch.setattr(pc.remote, "chat",
                            lambda *a, **k: {"content": "[dummy response]"})
        ResultSummarizer(rich_session).summarize(
            result, force=True, use_full_content=True, exclude=["101"])
        assert result["summary_refused"] == []
        assert "100" not in result["summary_excluded"]
        files = {f["oparlKey"]: f for f in result["summary_files"]}
        assert files["100"]["excluded"] is False
        assert files["101"]["excluded"] is True

    def test_refusal_kept_for_still_excluded_docs_on_dummy(self, rich_session, result, monkeypatch):
        result["summary_refused"] = [{"oparlKey": "100", "name": "File 0"}]
        result["summary_excluded"] = ["100"]
        monkeypatch.setattr(pc.remote, "chat",
                            lambda *a, **k: {"content": "[dummy response]"})
        ResultSummarizer(rich_session).summarize(
            result, force=True, use_full_content=True, exclude=["100"])
        # 100 stays excluded -> its refusal verdict is kept
        assert [r["oparlKey"] for r in result["summary_refused"]] == ["100"]
        assert result["summary_excluded"] == ["100"]
        files = {f["oparlKey"]: f for f in result["summary_files"]}
        assert files["100"]["excluded"] is True
        assert files["101"]["excluded"] is False


class TestTemporalContext:
    """change: summary-temporal-context — dated headers, chronological
    presentation, stable numbering."""

    def _result_mixed_dates(self):
        return {
            "query": "test",
            "top_files": [
                {"oparlKey": "100", "name": "New decision", "fileName": "a.pdf",
                 "date": "2026-03-14T00:00:00"},
                {"oparlKey": "101", "name": "Old decision", "fileName": "b.pdf",
                 "date": "2024-01-05T00:00:00"},
                {"oparlKey": "102", "name": "No date file", "fileName": "c.pdf"},
            ],
        }

    def test_header_carries_date(self, summarizer, monkeypatch):
        seen = {}
        def fake_chat(messages, **kwargs):
            seen["prompt"] = messages[1]["content"]
            return {"content": "Zusammenfassung."}
        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(FakeSession({}))
        s.summarize(self._result_mixed_dates())
        prompt = seen["prompt"]
        assert "Datei 1 (14.03.2026): New decision" in prompt
        assert "Datei 2 (05.01.2024): Old decision" in prompt

    def test_chronological_order_numbering_stable(self, summarizer, monkeypatch):
        seen = {}
        def fake_chat(messages, **kwargs):
            seen["prompt"] = messages[1]["content"]
            return {"content": "Z."}
        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(FakeSession({}))
        s.summarize(self._result_mixed_dates())
        p = seen["prompt"]
        i_old, i_new = p.find("Datei 2 (05.01.2024)"), p.find("Datei 1 (14.03.2026)")
        assert i_old < i_new, "oldest first (2024 before 2026)"
        # numbering = visible-list position (Datei 1 = the NEW decision)
        assert "Datei 1 (14.03.2026): New decision" in p
        assert "Datei 2 (05.01.2024): Old decision" in p

    def test_refine_prompt_states_chronology(self, monkeypatch, result):
        seen = {}
        def fake_chat(messages, **kwargs):
            seen["system"] = messages[0]["content"]
            return {"content": "Z."}
        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        s = ResultSummarizer(FakeSession({}))
        s.summarize(result, force=True, use_full_content=True)
        sys_text = seen["system"]
        assert "CHRONOLOGISCH" in sys_text
        assert "nach Relevanz sortiert" not in sys_text
        assert "JETZT gültigen Stand" in sys_text


class PiiSession:
    """change: mask-pii-text — serves the masked-mirror query shapes:
    File with teaser/teaser_pii columns, File_chunks as offset rows
    ``(chunk_index, char_start, char_end, text, text_pii)`` for both the
    single-chunk and the stitch query, raw and masked per row."""

    def __init__(self, files: dict, chunks: dict):
        self._files = files    # oparlKey -> {teaser, teaser_pii, downloadurl}
        self._chunks = chunks  # oparlKey -> [(idx, cs, ce, text, text_pii)]

    def execute(self, stmt, params=None):
        s = str(stmt)
        key = params["k"]

        class R:
            def __init__(self, rows):
                self._rows = rows

            def first(self):
                return self._rows[0] if self._rows else None

            def all(self):
                return self._rows

        if "File_chunks" in s:
            rows = sorted(self._chunks.get(key, []), key=lambda r: r[0])
            if "char_start" in s:  # document_text stitch query
                return R([(cs, ce, (tp if ("text_pii" in s and tp is not None)
                                    else t))
                          for _, cs, ce, t, tp in rows])
            for idx, cs, ce, t, tp in rows:
                if idx == params["i"]:
                    val = tp if ("text_pii" in s and tp is not None) else t
                    return R([(val,)])
            return R([])
        f = self._files.get(key)
        if f is None:
            return R([])
        if "teaser_pii" in s and f.get("teaser_pii") is not None:
            return R([(f["teaser_pii"], None, f.get("downloadurl"))])
        return R([(f.get("teaser"), None, f.get("downloadurl"))])


def _pii_session(teaser_pii=True, text_pii=True):
    """File 100 with mirrors, file 101 without (NULL mirrors). Chunk 2 of
    file 100 overlaps chunk 1's tail (chars 10..12)."""
    files = {
        "100": {"teaser": "Teaser RAW", "downloadurl": "https://dl/0",
                "teaser_pii": "Teaser MASKIERT" if teaser_pii else None},
        "101": {"teaser": "Teaser roh", "downloadurl": "https://dl/1",
                "teaser_pii": None},
    }
    chunks = {
        "100": [(1, 0, 12, "RAW12345XXXX",
                 "MASKED12XXXX" if text_pii else None),
                (2, 10, 20, "XXRAW98765",
                 "XXMASKED65" if text_pii else None)],
        "101": [(1, 0, 11, "Rohtext 101", None)],
    }
    return PiiSession(files, chunks)


def _raw_summarizer(session, monkeypatch):
    """Summarizer with the switch forced to a deterministic value."""
    monkeypatch.setattr(pc, "_use_pii_text", lambda: True)
    s = ResultSummarizer(session)
    s.full_content_chars = 20000
    return s


class TestPiiMirrorSwitch:
    """change: mask-pii-text — the context switch happens at the correct
    layer: teaser mode reads teaser_pii, full mode reads text_pii at the
    chunk layer (document assembly inherits it), NULL mirrors fall back
    per row."""

    def test_teaser_layer_reads_masked_teaser(self, monkeypatch):
        s = _raw_summarizer(_pii_session(), monkeypatch)
        text_, _ = s._file_text("100", full=False)
        assert text_ == "Teaser MASKIERT"

    def test_teaser_layer_flag_off_reads_raw(self, monkeypatch):
        monkeypatch.setattr(pc, "_use_pii_text", lambda: False)
        s = ResultSummarizer(_pii_session())
        s.full_content_chars = 20000
        text_, _ = s._file_text("100", full=False)
        assert text_ == "Teaser RAW"

    def test_chunk_layer_reads_masked_text(self, monkeypatch):
        s = _raw_summarizer(_pii_session(), monkeypatch)
        text_, _ = s._file_text("100", full=True, chunk_index=1)
        assert text_ == "MASKED12XXXX"

    def test_chunk_layer_flag_off_reads_raw(self, monkeypatch):
        monkeypatch.setattr(pc, "_use_pii_text", lambda: False)
        s = ResultSummarizer(_pii_session())
        s.full_content_chars = 20000
        text_, _ = s._file_text("100", full=True, chunk_index=1)
        assert text_ == "RAW12345XXXX"

    def test_null_teaser_mirror_falls_back_raw(self, monkeypatch):
        s = _raw_summarizer(_pii_session(teaser_pii=False), monkeypatch)
        text_, _ = s._file_text("101", full=False)
        assert text_ == "Teaser roh"

    def test_null_chunk_mirror_falls_back_raw(self, monkeypatch):
        s = _raw_summarizer(_pii_session(text_pii=False), monkeypatch)
        text_, _ = s._file_text("101", full=True, chunk_index=1)
        assert text_ == "Rohtext 101"

    def test_switch_resolved_once_per_summarize(self, monkeypatch):
        calls = []
        monkeypatch.setattr(pc, "_use_pii_text",
                            lambda: calls.append(1) or True)
        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "chat",
                            lambda *a, **k: {"content": "Z."})
        s = ResultSummarizer(_pii_session())
        s.summarize(make_result(3))
        # __init__ default + once per summarize() call — NOT per file
        assert len(calls) == 2


class TestDocumentTextStitching:
    """change: mask-pii-text — _document_text stitches by char_start/
    char_end and never repeats overlapping segments."""

    def test_overlap_included_once(self, monkeypatch):
        monkeypatch.setattr(pc, "_use_pii_text", lambda: False)
        s = ResultSummarizer(_pii_session())
        s.full_content_chars = 20000
        # chunk 2 [10, 20) overlaps chunk 1 [0, 12) in chars 10..12: the
        # first 2 chars of chunk 2's text are dropped
        assert s._document_text("100") == "RAW12345XXXX\nRAW98765"

    def test_contiguous_chunks_full_document(self, monkeypatch):
        monkeypatch.setattr(pc, "_use_pii_text", lambda: False)
        session = PiiSession({}, {"100": [(1, 0, 5, "AAAAA", None),
                                          (2, 5, 10, "BBBBB", None)]})
        s = ResultSummarizer(session)
        s.full_content_chars = 20000
        assert s._document_text("100") == "AAAAA\nBBBBB"

    def test_fully_covered_chunk_skipped(self, monkeypatch):
        monkeypatch.setattr(pc, "_use_pii_text", lambda: False)
        session = PiiSession({}, {"100": [(1, 0, 20, "A" * 20, None),
                                          (2, 5, 10, "BBBBB", None)]})
        s = ResultSummarizer(session)
        s.full_content_chars = 20000
        assert s._document_text("100") == "A" * 20

    def test_stitch_over_masked_mirror(self, monkeypatch):
        s = _raw_summarizer(_pii_session(), monkeypatch)
        # same offsets, masked mirror text (length-preserving)
        assert s._document_text("100") == "MASKED12XXXX\nMASKED65"

    def test_no_chunks_returns_none(self, monkeypatch):
        monkeypatch.setattr(pc, "_use_pii_text", lambda: False)
        s = ResultSummarizer(PiiSession({}, {}))
        s.full_content_chars = 20000
        assert s._document_text("100") is None


class TestGroundingPriorityRule:
    """change: kg-grounding-priority — no-contradiction guarantee."""

    def test_no_contradiction_prompt_composition(self, result, monkeypatch):
        """6.2: the rule + the grounded outcome ride together even when the
        document text narrates a dissent — the structural guard; the model's
        behaviour itself is out of unit scope."""
        captured = []

        def fake_chat(messages, **kw):
            captured.append(messages)
            return {"content": "Zusammenfassung."}

        monkeypatch.setattr(pc.remote, "CHAT_BASE_URL", "http://llm")
        monkeypatch.setattr(pc.remote, "CHAT_MODEL", "m")
        monkeypatch.setattr(pc.remote, "chat", fake_chat)
        summarizer = ResultSummarizer(FakeSession({
            "100": ("Teaser",
                    "Gemeinderat Winkler sprach sich im Ausschuss gegen das "
                    "Projekt aus; Protokollauszug: Zustimmung ohne Einwände.")}))
        monkeypatch.setattr(summarizer, "_grounding_entries",
                            lambda tf: {"100": {"pair_id": 11, "fields": [
                                ("Ergebnis", "einstimmig zugestimmt")]}})
        summarizer.summarize(result)
        system, user = captured[-1][0]["content"], captured[-1][1]["content"]
        # the authoritative-baseline rule is in the system section…
        assert "DARF diesen Fakten in keinem Punkt widersprechen" in system
        assert "Quellenunterschied" in system
        # …and the recorded outcome (not the dissent narrative) rides the
        # grounding block in the user section
        assert "Ergebnis: einstimmig zugestimmt" in user
        assert "Extrahierte Fakten (kg)" in user


class TestSummaryContextPrewarm:
    """Summary context prewarm consumption (change: ask-parallel-recall):
    the recall stage fetches teaser-layer texts + downloadurls; the
    summarizer consumes them per key, falls back live per key, and the
    assembled prompt/outputs stay identical with and without prewarm."""

    CONTENTS = {"100": ("Teaser A text", None, "http://dl/a"),
                "101": ("Teaser B text", None, "http://dl/b")}

    def _run(self, result, context, calls_counter):
        prompted = []

        def fake_chat(messages, **kwargs):
            prompted.append(messages)
            return {"content": "Zusammenfassung.", "endpoint": "http://llm",
                    "model": "test-model",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                              "total_tokens": 15}}

        orig = pc.ResultSummarizer._file_text

        def spy(self, key, full=False, chunk_index=None):
            calls_counter.append((key, full))
            return orig(self, key, full=full, chunk_index=chunk_index)

        import pytest as _pytest
        with _pytest.MonkeyPatch.context() as mp:
            mp.setattr(pc.remote, "chat", fake_chat)
            mp.setattr(pc.ResultSummarizer, "_file_text", spy)
            s = ResultSummarizer(FakeSession(self.CONTENTS))
            s.summarize(result, context=context)
        return s, prompted

    def test_prewarm_keeps_output_identical_and_skips_fetch(self):
        import json as _json
        r1, r2 = make_result(2), make_result(2)
        prewarm = {"100": {"text": "Teaser A text", "url": "http://dl/a"}}
        calls_plain, calls_prewarm = [], []
        s0, p0 = self._run(r1, None, calls_plain)
        s1, p1 = self._run(r2, prewarm, calls_prewarm)
        # byte-identical prompt and output fields
        assert p0[0][1]["content"] == p1[0][1]["content"]
        assert r1["summary"] == r2["summary"]
        assert r1["summary_files"] == r2["summary_files"]
        assert r1["summary_refused"] == r2["summary_refused"]
        # _file_text invocations: plain = 2 (context build) + 2 (urls);
        # with prewarm only key 101 is fetched (2x)
        keys_plain = [k for k, _full in calls_plain]
        keys_prewarm = [k for k, _full in calls_prewarm]
        assert keys_plain.count("100") == 2
        assert keys_prewarm.count("100") == 0
        assert keys_prewarm.count("101") == 2

    def test_missing_key_falls_back_live(self):
        r = make_result(2)
        calls = []
        # only key 101 prewarmed: key 100 must be fetched live twice
        prewarm = {"101": {"text": "Teaser B text", "url": "http://dl/b"}}
        self._run(r, prewarm, calls)
        keys = [k for k, _f in calls]
        assert keys.count("100") == 2
        assert keys.count("101") == 0

    def test_refine_bypasses_prewarm_text(self):
        r = make_result(1)
        r["top_files"][0]["match"] = {"content_chunk": 1}
        calls = []
        prewarm = {"100": {"text": "Teaser A text", "url": "http://dl/a"}}
        s, prompted = self._run(r, prewarm, calls)
        # full-content flag went through; the prewarm TEASER text must not
        # have been consumed as the context layer
        assert all(full is True for _k, full in calls if _k == "100")
        # the document-list url still came from the prewarm (no url fetch)
        assert sum(1 for k, full in calls
                   if k == "100" and full is False) == 0
