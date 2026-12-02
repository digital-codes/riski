"""Unit tests for the query person→institution rewrite
(change: query-person-rewrite, src.search.queryRewrite)."""

from __future__ import annotations

import pytest

import src.search.queryRewrite as qr
from src.search.queryRewrite import load_rules, rewrite_query

pytestmark = pytest.mark.unit

TARGET = "welches Gremium, Amt, Fraktion oder Partei"


def rules():
    return load_rules()  # production registry


# --------------------------------------------------------------- 1.1 patterns
def test_wer_rewritten():
    out, matches = rewrite_query("Wer ist für Klimaschutz zuständig?", rules())
    assert out == f"{TARGET} ist für Klimaschutz zuständig?"
    assert [m[0] for m in matches] == ["wer"]


def test_wer_case_and_position_insensitive():
    out, _ = rewrite_query("Und was beschlossen sie, wer war dabei?", rules())
    assert "wer war dabei" not in out
    assert TARGET in out


def test_welche_person_singular():
    out, _ = rewrite_query("welche Person ist zuständig?", rules())
    assert out == f"{TARGET} ist zuständig?"


def test_welche_personen_plural():
    out, _ = rewrite_query("welche Personen waren antragsberechtigt?", rules())
    assert out == f"{TARGET} waren antragsberechtigt?"


def test_welche_frau_und_frauen():
    out, _ = rewrite_query("welche Frau stellt den Antrag?", rules())
    assert out.startswith(TARGET)
    out, _ = rewrite_query("Welche Frauen waren im Ausschuss?", rules())
    assert out.startswith(TARGET)


def test_welcher_herr_variants():
    for q in ("welcher Herr antwortet?",
              "welcher Herrn Antrag liegt vor?",
              "Welche Herren wurden berufen?"):
        out, _ = rewrite_query(q, rules())
        assert out.startswith(TARGET), q


def test_welcher_mann_und_maenner():
    out, _ = rewrite_query("welcher Mann leitet die Einrichtung?", rules())
    assert out.startswith(TARGET)
    out, _ = rewrite_query("welche Männer kandidieren?", rules())
    assert out.startswith(TARGET)


# --------------------------------------------------- 1.2 whitespace tolerance
def test_whitespace_variations_match():
    for q in ("welche\n  Personen waren beteiligt?",
              "welche   Personen waren beteiligt?",
              "welche\tPersonen waren beteiligt?"):
        out, matches = rewrite_query(q, rules())
        assert TARGET in out, q
        assert matches


def test_surrounding_spacing_preserved():
    out, _ = rewrite_query("Bitte klären:  welche Person  ist zuständig",
                           rules())
    assert out == f"Bitte klären:  {TARGET}  ist zuständig"


# --------------------------------------------------- pass-through / no cascade
def test_nonmatching_query_unchanged():
    q = "Welches Gremium beschloss den Haushalt?"
    out, matches = rewrite_query(q, rules())
    assert out == q
    assert not matches


def test_no_cascade_single_appication():
    # the replacement phrase must not trigger any rule
    rules_list = rules()
    out, _ = rewrite_query(TARGET + " beschloss den Haushalt?", rules_list)
    assert out == TARGET + " beschloss den Haushalt?"
    out2, _ = rewrite_query(out, rules_list)
    assert out2 == out


def test_idempotent():
    out, _ = rewrite_query("Wer war anwesend?", rules())
    out2, matches = rewrite_query(out, rules())
    assert out2 == out
    assert not matches


# --------------------------------------------------------------- registry
def test_registry_replacements_never_match():
    rules_list = load_rules()
    joined = " ".join(r.replacement for r in rules_list)
    for r in rules_list:
        assert not r.rx.search(joined)


def test_off_offsets_reference_original_spans():
    text = "Wer war da?"
    out, matches = rewrite_query(text, rules())
    rid, s, e = matches[0]
    assert out[s:e] == TARGET
    # the offset span in the ORIGINAL text maps to the removed pattern
    assert text[:s] == out[:s]


def test_broken_registry_fails_open(monkeypatch, capsys):
    bad = qr.load_rules.__wrapped__ if hasattr(qr.load_rules, "__wrapped__") \
        else None
    # simulate a registry that throws at load time
    monkeypatch.setattr(qr, "DEFAULT_REGISTRY",
                        qr.Path("/nonexistent/queryRewrites.yaml"))
    qr._RULES = None
    qr._LOAD_ERROR = None
    out, matches = rewrite_query("Wer war da?")
    assert out == "Wer war da?"
    assert not matches
    qr._RULES = None
    qr._LOAD_ERROR = None


def test_quoted_span_survives_rewrite():
    """quoted-phrase-search — patterns never splice into a quoted phrase."""
    out, matches = rewrite_query('welche Person trägt "die Anstoß"?')
    assert '"die Anstoß"' in out
    assert "welches Gremium" not in '"die Anstoß"'


def test_quoted_prefix_untouched_followup_rewritten():
    out, matches = rewrite_query('"Anstoß" wer leitet das')
    assert out.startswith('"Anstoß"')
    assert "welches Gremium" in out
    assert matches and matches[0][0] == "wer"


def test_rewrite_inside_prefix_segment_only():
    out, _m = rewrite_query('Wer leitet "die Anstoß"')
    assert out.startswith("welches Gremium")
    assert out.endswith('"die Anstoß"')


def test_position_preserving_example():
    out, _m = rewrite_query('welche Person ("die Anstoß")')
    # the span sits between the rewritten prefix and the tail punctuation
    assert out == "welches Gremium, Amt, Fraktion oder Partei (\"die Anstoß\")"


def test_nonmatching_quotes_pass_through():
    out, matches = rewrite_query('einfach "irgendwas" hier')
    assert out == 'einfach "irgendwas" hier'
    assert matches == []
