"""Unit tests for the protocol-aware result summarizer
(change: protocol-detection-handling, result-summarizer delta)."""

from __future__ import annotations

import pytest

import src.search.pgResultSummarizer as prs
from src.remote import has_prompt

pytestmark = pytest.mark.unit

TEXT = "Stadträtin XXXXXX (GRÜNE): Wir haben es hier mit einer gelungenen Planung"
RESULT = "Zugestimmt zu geändertem Beschlusstext"


# ------------------------------------------------ scenarios: context lines
def test_structured_result_verbatim():
    line = prs.protocol_context_line(RESULT, "SingleResult", TEXT, 500)
    assert line == (f"Inhalt (Protokoll — Abstimmungsergebnis): "
                    f"{RESULT}\n")
    assert "XXXXXX" not in line  # statement content never enters


def test_extraction_fallback_carries_masked_text_only():
    line = prs.protocol_context_line(None, "SingleResult", TEXT, 500)
    assert line.startswith("Inhalt (Protokoll): ")
    assert TEXT in line  # masked text; model is instructed not to
    # paraphrase statements by the registry instruction


def test_extraction_fallback_respects_cap():
    line = prs.protocol_context_line(None, "SingleResult", TEXT * 10, 30)
    assert len(line) <= len("Inhalt (Protokoll): ") + 30 + 1


def test_multi_topic_declarative():
    line = prs.protocol_context_line(None, "MultiResult", TEXT, 500)
    assert "Mehrere Abstimmungsergebnisse" in line
    assert TEXT not in line  # no statement content
    assert "referenzierten Dokument" in line


def test_unclear_declarative():
    line = prs.protocol_context_line(None, "Unklar", TEXT, 500)
    assert "Kein eindeutiges Abstimmungsergebnis" in line
    assert TEXT not in line


def test_no_text_fallback():
    line = prs.protocol_context_line(None, "SingleResult", None, 500)
    assert line == "Inhalt: Not available\n"


def test_null_scope_behaves_like_extraction_fallback():
    line = prs.protocol_context_line(None, None, TEXT, 500)
    assert line.startswith("Inhalt (Protokoll): ")


# ------------------------------------------------ catalog registration
def test_protocol_prompts_registered():
    assert has_prompt("protocol-result-summary")
    assert has_prompt("protocol-result-extract")
    text1 = __import__("src.remote", fromlist=["get_prompt"]) \
        .get_prompt("protocol-result-summary")
    # the instruction must forbid statement paraphrasing
    assert "NICHT" in text1
    extract = __import__("src.remote", fromlist=["get_prompt"]) \
        .get_prompt("protocol-result-extract")
    assert "Abstimmungsergebnis" in extract
    assert ("NICHT" in extract) or ("KEINE" in extract)


# ------------------------------------------------ lookup fail-open
class _BrokenSession:
    def execute(self, *a, **k):
        raise RuntimeError("db down")


def test_protocol_info_fail_open():
    s = prs.ResultSummarizer.__new__(prs.ResultSummarizer)
    s._session = _BrokenSession()
    assert s._protocol_info(["f1"]) == {}
    assert s._protocol_info([]) == {}
