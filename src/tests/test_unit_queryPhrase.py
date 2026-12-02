"""Unit tests for quoted-phrase parsing (change: quoted-phrase-search)."""

import pytest

from src.search.queryPhrase import (
    MAX_PHRASES,
    MAX_SPAN_CHARS,
    QuotedPhraseError,
    bare_query,
    split_quoted,
)


class TestSplitQuoted:
    def test_simple_phrase(self):
        s = split_quoted('suche "die Anstoß" bitte')
        assert s.phrases == ["die Anstoß"]
        assert len(s.spans) == 1
        start, end = s.spans[0]
        assert s.raw[start:end] == "die Anstoß"
        assert s.bare == "suche die Anstoß bitte"

    def test_no_quotes_passthrough(self):
        s = split_quoted("die Anstoß Verwaltung")
        assert s.phrases == []
        assert s.spans == []
        assert s.bare == "die Anstoß Verwaltung"

    def test_multiple_phrases(self):
        s = split_quoted('Bericht "die Anstoß" Vereinsarbeit "Sportplatz Nord"')
        assert s.phrases == ["die Anstoß", "Sportplatz Nord"]
        assert s.bare == "Bericht die Anstoß Vereinsarbeit Sportplatz Nord"

    def test_span_offsets_cover_all_spans(self):
        s = split_quoted('"a b" mitte "c d"')
        assert s.raw[s.spans[0][0]:s.spans[0][1]] == "a b"
        assert s.raw[s.spans[1][0]:s.spans[1][1]] == "c d"

    def test_whitespace_normalized_in_phrase(self):
        s = split_quoted('"Anstoß   und   Rat"')
        assert s.phrases == ["Anstoß und Rat"]

    def test_unbalanced_raises(self):
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted('suche "die Anstoß')
        assert e.value.kind == "unbalanced"

    def test_empty_span_raises(self):
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted("suche \"\" bitte")
        assert e.value.kind == "empty"

    def test_whitespace_only_span_raises(self):
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted('"   "')
        assert e.value.kind == "empty"

    def test_adjacent_quotes_are_empty_span(self):
        # '\"a\"\"\"' → pair (0,2) = 'a', pair (3,4) = '' → empty span error
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted('"a"""')
        assert e.value.kind == "empty"

    def test_odd_quote_count_comes_before_pairing(self):
        # '\"\"a\"' — odd quote count: unbalanced takes precedence over the
        # empty pair (both are 400; the message names the first failure)
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted('""a"')
        assert e.value.kind == "unbalanced"

    def test_oversized_span_raises(self):
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted('"' + "x" * (MAX_SPAN_CHARS + 1) + '"')
        assert e.value.kind == "too_long"

    def test_too_many_spans_raises(self):
        with pytest.raises(QuotedPhraseError) as e:
            split_quoted('"a" "b" "c" "d"')
        assert e.value.kind == "too_many"
        assert "maximal 3" in e.value.kind_message

    def test_apparent_nesting_parses_as_sequential_spans(self):
        # '\"a \"b\" c\"' — single quote scans as toggle: sequential spans
        s = split_quoted('"a "b" c"')
        assert s.phrases == ["a", "c"]

    def test_max_spans_accepted(self):
        s = split_quoted('"a" "b" "c"')
        assert s.phrases == ["a", "b", "c"]
        assert MAX_PHRASES == 3  # contract pinned by the sanitizer docs


class TestNonStrict:
    def test_unbalanced_degrades(self):
        s = split_quoted('suche "die Anstoß', strict=False)
        assert s.phrases == ["die Anstoß"]
        assert "Anstoß" in s.bare

    def test_empty_span_skipped(self):
        s = split_quoted('"" zwischen "a b"', strict=False)
        assert s.phrases == ["a b"]

    def test_oversized_span_kept(self):
        long = "x" * (MAX_SPAN_CHARS + 50)
        s = split_quoted(f'"{long}"', strict=False)
        assert s.phrases == [long]

    def test_span_count_capped_silently(self):
        s = split_quoted('"a" "b" "c" "d" "e"', strict=False)
        assert len(s.phrases) == MAX_PHRASES


class TestBareQuery:
    def test_bare_uses_nonstrict_parse(self):
        assert bare_query("x \"b\" y") == "x b y"

    def test_bare_never_raises(self):
        assert bare_query('"offen') == "offen"
        assert bare_query("") == ""
        assert bare_query(None) == ""

    def test_bare_normalizes_whitespace(self):
        assert bare_query("a  \"b\"   c") == "a b c"
