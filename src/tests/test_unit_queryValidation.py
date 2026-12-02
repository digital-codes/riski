"""Unit tests for query sanitation quote rules (change:
quoted-phrase-search) — direct validation, no API client, no database."""

import pytest
from fastapi import HTTPException

from src.search.apiServer import validate_user_query


class TestQuotedPhraseValidation:
    def test_quoted_phrase_accepted(self):
        q = 'suche "die Anstoß" bitte'
        assert validate_user_query(q) == q

    def test_multiple_phrases_accepted(self):
        q = 'Bericht "die Anstoß" und "Sportplatz Nord"'
        assert validate_user_query(q) == q

    def test_german_text_with_quotes(self):
        q = 'Digitales "Beteiligungsplattform Karlsruhe" 2024'
        assert validate_user_query(q) == q

    def test_unbalanced_quote_rejected(self):
        with pytest.raises(HTTPException) as e:
            validate_user_query('suche "die Anstoß')
        assert e.value.status_code == 400
        assert "nicht geschlossenes" in e.value.detail

    def test_empty_span_rejected(self):
        with pytest.raises(HTTPException) as e:
            validate_user_query('suche "" bitte')
        assert e.value.status_code == 400
        assert "leere Anführungszeichen" in e.value.detail

    def test_oversized_span_rejected(self):
        with pytest.raises(HTTPException) as e:
            validate_user_query('"' + "x" * 151 + '"')
        assert e.value.status_code == 400
        assert "zu lang" in e.value.detail

    def test_too_many_spans_rejected(self):
        with pytest.raises(HTTPException) as e:
            validate_user_query('"a" "b" "c" "d"')
        assert e.value.status_code == 400
        assert "maximal 3" in e.value.detail

    def test_unbalanced_overrides_earlier_pair_message(self):
        # 3 quotes: one pair + one dangling → unbalanced
        with pytest.raises(HTTPException) as e:
            validate_user_query('"a" b"')
        assert "nicht geschlossenes" in e.value.detail

    def test_quotes_only_query_rejected_as_empty(self):
        with pytest.raises(HTTPException) as e:
            validate_user_query('"   "')
        assert e.value.status_code == 400

    @pytest.mark.parametrize("bad", [
        "suche 'die Anstoß'",      # single quotes stay blocked
        'typografisch „die Anstoß“',  # typographic quotes stay blocked
        "backtick `x`",
    ])
    def test_other_quote_characters_stay_rejected(self, bad):
        with pytest.raises(HTTPException) as e:
            validate_user_query(bad)
        assert e.value.status_code == 400
        assert "unzulässige Zeichen" in e.value.detail

    def test_no_quotes_behaviour_unchanged(self):
        assert validate_user_query("die Anstoß Verwaltung") == "die Anstoß Verwaltung"

    def test_boundary_lengths_unchanged(self):
        assert validate_user_query("A" * 250) == "A" * 250
        with pytest.raises(HTTPException):
            validate_user_query("A" * 251)

    def test_forbidden_sequences_still_rejected(self):
        with pytest.raises(HTTPException):
            validate_user_query("a -- b")
