"""Unit tests for the kgStatements extraction queue guard.

change: kg-grounding-priority (task 1.3) — informative pairs are
filtered from the extraction queue before any LLM call.
"""

import os
import sys

import pytest

pytestmark = pytest.mark.unit

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

from src.kg.kgStatements import _extractable_pairs  # noqa: E402


def _pair(key, request_type):
    return {"pair_key": key, "request_type": request_type}


class TestExtractablePairs:
    def test_informative_pair_skipped(self):
        eligible, skipped = _extractable_pairs([
            _pair("a", "informationsvorlage"),
            _pair("b", "beschlussvorlage"),
        ])
        assert [p["pair_key"] for p in eligible] == ["b"]
        assert skipped == 1

    def test_case_and_whitespace_insensitive(self):
        eligible, skipped = _extractable_pairs([
            _pair("a", "  Informationsvorlage "),
            _pair("b", "INFORMATIONSVORLAGE"),
        ])
        assert not eligible
        assert skipped == 2

    def test_modification_class_not_skipped(self):
        eligible, skipped = _extractable_pairs([
            _pair("a", "aenderungsantrag"),
            _pair("b", "antrag"),
            _pair("c", "anfrage"),
        ])
        assert [p["pair_key"] for p in eligible] == ["a", "b", "c"]
        assert skipped == 0

    def test_unknown_or_empty_stay_extractable(self):
        """Defensive: unknown and empty request types extract as today."""
        eligible, skipped = _extractable_pairs([
            _pair("a", None), _pair("b", ""), _pair("c", "ganzneuertyp"),
        ])
        assert [p["pair_key"] for p in eligible] == ["a", "b", "c"]
        assert skipped == 0

    def test_stats_counter_shape(self):
        """The queue report keeps the skipped_informative gauge."""
        eligible, skipped = _extractable_pairs([
            _pair("a", "informationsvorlage"),
            _pair("b", "informationsvorlage"),
            _pair("c", "antrag"),
        ])
        stats = {"pairs": len(eligible), "skipped_informative": skipped}
        assert stats == {"pairs": 1, "skipped_informative": 2}
