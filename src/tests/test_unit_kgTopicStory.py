"""Unit tests for scripts/kgTopicStory.py (change: grounded-topic-stories).

Pure-function and mocked-chat tests: orthographic variant expansion,
SQL/newsletter collection against fake objects, LLM orchestration with a
stubbed remote_chat, story budget gate and writers. Live-DB runs are the
smoke task in the change's task list, not here.
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "kgTopicStory.py"
_spec = importlib.util.spec_from_file_location("kgTopicStory", _SCRIPT)
kgTopicStory = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(kgTopicStory)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _zero_llm_sleep(monkeypatch):
    monkeypatch.setattr(kgTopicStory, "LLM_SLEEP", 0)
    monkeypatch.setattr(kgTopicStory, "LLM_RETRY_SLEEP", 0)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def first(self):
        return self._rows[0]

    def all(self):
        return self._rows

    def __iter__(self):
        return iter(self._rows)


class _FakeConn:
    def __init__(self, rows, capture=None):
        self._rows = rows
        self.capture = [] if capture is None else capture

    def execute(self, query, params=None):
        self.capture.append((str(query), params))
        return _Result(self._rows)


def test_variants_ascii_finds_umlaut_spelling():
    got = kgTopicStory.build_term_variants("kaiserstrasse")
    assert got[0] == "kaiserstrasse"
    assert "kaiserstraße" in got


def test_variants_umlaut_finds_ascii_spelling():
    got = kgTopicStory.build_term_variants("kaiserstraße")
    assert "kaiserstrasse" in got


def test_variants_sharp_s_and_umlaut_vowels():
    assert "groß" in kgTopicStory.build_term_variants("gross")
    assert "tür" in kgTopicStory.build_term_variants("tuer")
    assert "uebung" in kgTopicStory.build_term_variants("übung")


def test_variants_unicode_forms_dedupe_and_noexpand():
    got = kgTopicStory.build_term_variants("kultur")
    assert got == ["kultur"]
    assert kgTopicStory.build_term_variants("strasse", expand=False) == \
        ["strasse"]


def test_token_predicates_or_within_token():
    preds = kgTopicStory._token_predicates([["a_b", "ä"]])
    assert len(preds) == 1
    assert "facts_json::text ILIKE :t0v0 ESCAPE '\\'" in preds[0]
    assert "ILIKE :t0v1" in preds[0] and " OR " in preds[0]


def test_collect_groundings_sql_and_params():
    capture = []
    counts = {"scanned": 8314, "matched": 14, "tok0": 348, "tok1": 104}
    conn = _FakeConn([counts], capture=capture)
    kgTopicStory.collect_groundings(
        conn, [["sanierung"], ["kaiserstrasse", "kaiserstraße"]], 80)
    count_sql, count_params = capture[0]
    assert "COUNT(*) FILTER (WHERE" in count_sql
    assert "tok0" in count_sql and "tok1" in count_sql
    assert count_sql.count(") AND (") >= 1  # tokens AND-combined
    assert count_params["t0v0"] == "%sanierung%"
    assert count_params["t1v0"] == "%kaiserstrasse%"
    assert count_params["t1v1"] == "%kaiserstraße%"
    assert "LIMIT 81" in capture[1][0]


def test_collect_statements_groups_by_pair():
    rows = [{"pair_id": 1, "stage": "request", "doc_sid": None,
             "fields_json": {"topic": "t"}},
            {"pair_id": 1, "stage": "grounding", "doc_sid": 7,
             "fields_json": {"meeting_date": "2021-07-27"}},
            {"pair_id": 2, "stage": "request", "doc_sid": None,
             "fields_json": {}}]
    conn = _FakeConn(rows)
    out = kgTopicStory.collect_statements(conn, [1, 2])
    assert len(out[1]) == 2 and out[2][0]["stage"] == "request"
    assert out[1][1]["doc_sid"] == 7


def test_collect_newsletter_matches_variants(tmp_path, capsys):
    (tmp_path / "2021-07-27").mkdir()
    (tmp_path / "2021-07-27" / "Turmbergbahn.md").write_text(
        "Die Turmbergbahn fährt bis spät.", encoding="utf-8")
    (tmp_path / "2021-07-28").mkdir()
    (tmp_path / "2021-07-28" / "Strasse_SPERRUNG.md").write_text(
        "Vollsperrung der Kaiserstraße am Wochenende.", encoding="utf-8")
    (tmp_path / "2021-07-28" / "Beides.md").write_text(
        "Sanierungsgebiet Kaiserstraße-West im Städtebauprogramm.",
        encoding="utf-8")
    (tmp_path / "2021-07-28" / "Anderes.md").write_text(
        "Sanierung woanders.", encoding="utf-8")
    arts = kgTopicStory.collect_newsletter(
        str(tmp_path), [kgTopicStory.build_term_variants("kaiserstrasse")])
    assert len(arts) == 2  # Kaiserstraße spelled in Umlaut or ASCII
    assert [a["title"] for a in arts] == ["Beides", "Strasse SPERRUNG"]
    assert "Kaiserstraße" in arts[1]["excerpt"]
    both = kgTopicStory.collect_newsletter(
        str(tmp_path), [kgTopicStory.build_term_variants("sanierung"),
                        kgTopicStory.build_term_variants("kaiserstrasse")])
    assert [a["title"] for a in both] == ["Beides"]
    turb = kgTopicStory.collect_newsletter(
        str(tmp_path), [kgTopicStory.build_term_variants("turmbergbahn")])
    assert [a["date"] for a in turb] == ["2021-07-27"]
    assert kgTopicStory.collect_newsletter(
        str(tmp_path / "missing"), [["x"]]) == []
    assert "warning" in capsys.readouterr().err


def test_newsletter_timespan_filters_by_dir_date(tmp_path):
    (tmp_path / "2020-01-01").mkdir()
    (tmp_path / "2020-01-01" / "Alt.md").write_text("Kultur heute",
                                                    encoding="utf-8")
    (tmp_path / "2024-06-01").mkdir()
    (tmp_path / "2024-06-01" / "Neu.md").write_text("Kultur morgen",
                                                    encoding="utf-8")
    arts = kgTopicStory.collect_newsletter(
        str(tmp_path), [["kultur"]], from_date="2024-01-01")
    assert [a["title"] for a in arts] == ["Neu"]


def test_parse_llm_json_fenced_and_garbage():
    fenced = '```json\n{"a": 1}\n```'
    assert kgTopicStory.parse_llm_json(fenced) == {"a": 1}
    assert kgTopicStory.parse_llm_json("nope") is None
    assert kgTopicStory.parse_llm_json('x ["k"] y') == ["k"]


def _patch_chat(monkeypatch, responses):
    calls = []

    def fake_chat(messages, model=None, temperature=0.0,
                  prompt_id=None, call_id=None):
        calls.append({"prompt_id": prompt_id, "call_id": call_id,
                      "content": messages[-1]["content"]})
        return responses.pop(0)

    monkeypatch.setattr(kgTopicStory, "remote_chat", fake_chat)
    return calls


def test_call_llm_retries_once_on_bad_json(monkeypatch):
    calls = _patch_chat(monkeypatch, [
        {"content": "kein json", "model": "m"},
        {"content": '{"views": ["Kosten"]}', "model": "m"},
    ])
    parsed, model = kgTopicStory.call_llm(
        "views", "story-views", "Bewerte zu {term}: wer passt?", term="t")
    assert parsed == {"views": ["Kosten"]} and model == "m"
    assert [c["call_id"] for c in calls] == ["kgTopicStory.views.1",
                                             "kgTopicStory.views.2"]
    assert all(c["prompt_id"] == "story-views" for c in calls)


def test_call_llm_throttle_constants_wired(monkeypatch):
    sleeps = []
    monkeypatch.setattr(kgTopicStory.time, "sleep", sleeps.append)
    monkeypatch.setattr(kgTopicStory, "LLM_SLEEP", 1.5)
    monkeypatch.setattr(kgTopicStory, "LLM_RETRY_SLEEP", 20.0)
    _patch_chat(monkeypatch, [
        {"content": "kaputt", "model": "m"},
        {"content": '{"key": []}', "model": "m"},
    ])
    kgTopicStory.call_llm("filter", "story-relevance-filter",
                          "Bewerte {term}.", term="x")
    assert sleeps == [1.5, 20.0]


class _StubOlc:
    _chat_model = "gpt-oss:20b-cloud"

    def __init__(self, content):
        self._content = content

    def chat(self, messages, model=None, temperature=0.0,
             prompt_id=None, call_id=None):
        return self._content


def test_call_llm_olc_fallback_on_dummy(monkeypatch):
    _patch_chat(monkeypatch, [
        {"content": "[dummy response]", "model": "m"},
        {"content": "[dummy response]", "model": "m"},
    ])
    olc_calls = []
    monkeypatch.setattr(kgTopicStory, "OLC_FALLBACK", True)
    stub = _StubOlc('{"views": ["Kosten"]}')
    monkeypatch.setattr(kgTopicStory, "_olc_client", lambda: stub)
    real_chat = stub.chat
    monkeypatch.setattr(stub, "chat",
                        lambda *a, **kw: (olc_calls.append(kw) or real_chat(*a, **kw)))
    parsed, model = kgTopicStory.call_llm(
        "views", "story-views", "Bewerte zu {term}?", term="t")
    assert parsed == {"views": ["Kosten"]}
    assert model == "olc:gpt-oss:20b-cloud"
    assert olc_calls[0]["call_id"] == "kgTopicStory.views.olc"
    assert olc_calls[0]["prompt_id"] == "story-views"


def test_call_llm_di_fallback_after_olc(monkeypatch):
    _patch_chat(monkeypatch, [
        {"content": "[dummy response]", "model": "m"},
        {"content": "[dummy response]", "model": "m"},
    ])
    stub_olc = _StubOlc("garbage not json")
    monkeypatch.setattr(kgTopicStory, "OLC_FALLBACK", True)
    monkeypatch.setattr(kgTopicStory, "_olc_client", lambda: stub_olc)
    di_calls = []

    class StubDI:
        _chat_model = "mistralai/Mistral-Small-3.2-24B-Instruct-2506"

        def chat(self, messages, **kw):
            di_calls.append(kw)
            return '{"views": ["Kosten", "Haushalt"]}'

    stub_di = StubDI()
    monkeypatch.setattr(kgTopicStory, "DI_FALLBACK", True)
    monkeypatch.setattr(kgTopicStory, "_di_client", lambda: stub_di)
    parsed, model = kgTopicStory.call_llm(
        "views", "story-views", "Bewerte zu {term}?", term="t")
    assert parsed == {"views": ["Kosten", "Haushalt"]}
    assert model == "deepinfra:mistralai/Mistral-Small-3.2-24B-Instruct-2506"
    assert di_calls[0]["call_id"] == "kgTopicStory.views.di"


def test_call_llm_di_disabled(monkeypatch):
    _patch_chat(monkeypatch, [
        {"content": "[dummy response]", "model": "m"},
        {"content": "[dummy response]", "model": "m"},
    ])
    monkeypatch.setattr(kgTopicStory, "OLC_FALLBACK", True)
    monkeypatch.setattr(kgTopicStory, "_olc_client",
                        lambda: _StubOlc("kein json"))
    monkeypatch.setattr(kgTopicStory, "DI_FALLBACK", False)
    monkeypatch.setattr(kgTopicStory, "_di_client",
                        lambda: pytest.fail("di fallback must not run"))
    parsed, model = kgTopicStory.call_llm(
        "views", "story-views", "Bewerte zu {term}?", term="t")
    assert parsed is None and model == "m"


def test_call_llm_no_fallback_when_disabled(monkeypatch):
    _patch_chat(monkeypatch, [
        {"content": "[dummy response]", "model": "m"},
        {"content": "[dummy response]", "model": "m"},
    ])
    monkeypatch.setattr(kgTopicStory, "OLC_FALLBACK", False)
    monkeypatch.setattr(kgTopicStory, "_olc_client",
                        lambda: pytest.fail("fallback must not run"))
    monkeypatch.setattr(kgTopicStory, "DI_FALLBACK", False)
    monkeypatch.setattr(kgTopicStory, "_di_client",
                        lambda: pytest.fail("di fallback must not run"))
    parsed, model = kgTopicStory.call_llm(
        "views", "story-views", "Bewerte zu {term}?", term="t")
    assert parsed is None and model == "m"


def test_call_llm_primary_success_skips_fallback(monkeypatch):
    calls = _patch_chat(monkeypatch, [
        {"content": '{"views": ["Ökologie"]}', "model": "mistral-x"},
    ])
    monkeypatch.setattr(kgTopicStory, "OLC_FALLBACK", True)
    monkeypatch.setattr(kgTopicStory, "_olc_client",
                        lambda: pytest.fail("fallback must not run"))
    parsed, model = kgTopicStory.call_llm(
        "views", "story-views", "Bewerte zu {term}?", term="t")
    assert parsed == {"views": ["Ökologie"]} and model == "mistral-x"
    assert len(calls) == 1


def test_apply_filter_groups_caps_and_dedupes():
    cands = [{"key": "pair-1", "pair_id": 1, "meeting_date": "2021-07-27"},
             {"key": "pair-2", "pair_id": 2, "meeting_date": None},
             {"key": "pair-3", "pair_id": 3, "meeting_date": None},
             {"key": "pair-4", "pair_id": 4, "meeting_date": None}]
    arts = [{"key": "doc-0", "date": "2021-08-01"}]
    raw = [{"key": "pair-1", "related": True, "area": "Planung"},
           {"key": "pair-2", "related": True, "area": "Planung"},
           {"key": "pair-3", "related": True, "area": "Umbau"},
           {"key": "pair-4", "related": False, "area": "x"},
           {"key": "doc-0", "related": True, "area": "Planung"}]
    pairs, docs, filtered = kgTopicStory.apply_filter(
        cands, arts, raw, 3)
    assert filtered == 1
    assert [c["pair_id"] for c in pairs["Planung"]] == [1, 2]
    assert pairs["Umbau"][0]["pair_id"] == 3
    assert docs["Planung"][0]["key"] == "doc-0"


def test_apply_filter_merges_overflow_areas():
    cands = [{"key": f"pair-{i}"} for i in range(5)]
    raw = [{"key": f"pair-{i}", "related": True, "area": f"Bereich{i}"}
           for i in range(5)]
    pairs, _, _ = kgTopicStory.apply_filter(cands, [], raw, 2)
    assert set(pairs) == {"Bereich0", "Bereich1", "Sonstiges"}
    assert len(pairs["Sonstiges"]) == 3


def test_apply_filter_defaults_without_verdicts():
    pairs, docs, filtered = kgTopicStory.apply_filter(
        [{"key": "pair-1"}], [{"key": "doc-0"}], None, 3)
    assert filtered == 2 and pairs == {} and docs == {}


def test_write_story_budget_trim_and_tokens(monkeypatch):
    calls = _patch_chat(monkeypatch, [
        {"content": '{"views": ["Kosten"]}', "model": "m1"},
        {"content": json.dumps({"story": "Wort " * 1500}), "model": "m1"},
        {"content": json.dumps({"story": "kurze Fassung"}), "model": "m1"},
    ])
    meta_holder = {}

    story_out, meta = kgTopicStory.write_story(
        *(
            # term, area, pairs, arts — pairs digest via evidence call below
            "test", "Bereich", [{"pair_id": 1, "file_sid": 2,
                                 "facts": {}, "statements": [],
                                 "meeting_date": None}], []
        )[:4]
    )
    meta_holder.update(meta or {})
    assert story_out is not None
    assert len(calls) == 3
    assert calls[1]["prompt_id"] == "story-write"
    assert meta_holder["length_trimmed"] is False
    assert meta_holder["views"] == ["Kosten"]


def test_write_story_persistent_overrun_flags_trim(monkeypatch):
    _patch_chat(monkeypatch, [
        {"content": '{"views": ["Kosten"]}', "model": "m"},
        {"content": json.dumps({"story": "Lang " * 1200}), "model": "m"},
        {"content": json.dumps({"story": "Immer noch " * 1100}), "model": "m"},
    ])
    story_out, meta = kgTopicStory.write_story(
        "test", "Bereich", [{"pair_id": 1, "file_sid": 2, "facts": {},
                             "statements": [], "meeting_date": None}], [])
    assert meta["length_trimmed"] is True


def test_render_story_md_disclaimer_and_sources():
    md = kgTopicStory.render_story_md(
        "turmbergbahn", "Planung",
        [{"pair_id": 9, "meeting_date": "2021-07-27"}],
        [{"path": "/x/2021-08-01/Meldung.md", "date": "2021-08-01",
          "title": "Meldung"}],
        "Der Bericht.")
    assert md.startswith("> **Hinweis:** KI-generierter Bericht")
    assert "Paar 9 @ 2021-07-27" in md
    assert "nicht-authoritative" in md
    assert "Der Bericht." in md


def test_used_sources_aggregates(tmp_path):
    src = kgTopicStory._used_sources(
        [{"pair_id": 9, "file_sid": 3, "statements": [
            {"stage": "request", "doc_sid": None,
             "fields": {"source_refs": ["588574.pdf"]}},
            {"stage": "grounding", "doc_sid": 7,
             "fields": {"source_refs": ["588574.pdf", "A.pdf"]}}],
          "meeting_date": "2021-07-27"}],
        [{"path": "/n/2021-08-01/Meldung.md", "date": "2021-08-01",
          "title": "Meldung"}])
    assert src["meetings"][0]["doc_sids"] == [7]
    assert src["meetings"][0]["source_refs"] == ["588574.pdf", "A.pdf"]
    assert src["newsletters"][0]["date"] == "2021-08-01"


def test_run_term_wires_tokens_and_reports(monkeypatch, tmp_path):
    counts = {"scanned": 8314, "matched": 14, "tok0": 348, "tok1": 104}
    rows = [{"pair_id": 347, "file_sid": 12, "updated_at": "2026-12-03",
             "facts_json": {"topic": "Sanierung Kaiserstraße",
                            "meeting_date": "2022-07-11"}}]
    calls = []

    def fake_collect(conn, token_variants, limit):
        calls.append(token_variants)
        return counts, rows

    monkeypatch.setattr(kgTopicStory, "collect_groundings", fake_collect)
    monkeypatch.setattr(kgTopicStory, "collect_statements",
                        lambda conn, ids: {})
    monkeypatch.setattr(kgTopicStory, "collect_newsletter",
                        lambda directory, tv, f, t:
                        [{"path": "/n/x.md", "date": "2022-07-11",
                          "title": "Meldung", "excerpt": "Sanierung"}])

    def fake_call_llm(stage, prompt_id, prompt, **fmt):
        if stage == "filter":
            return ([{"key": "pair-347", "related": True,
                      "area": "Kaiserstrasse"}, {"key": "doc-0",
                      "related": True, "area": "Kaiserstrasse"}], "m1")
        if stage == "views":
            return ({"views": ["Kosten", "Verkehr"]}, "m1")
        return ({"story": "# Bericht", "topics": [], "tags": [],
                 "qualifiers": [], "aspects": []}, "m1")

    monkeypatch.setattr(kgTopicStory, "call_llm", fake_call_llm)
    args = argparse.Namespace(from_date=None, to_date=None, limit=80,
                              areas=3, no_variants=False,
                              newsletter_dir="missing")
    res = kgTopicStory.run_term(None, "sanierung kaiserstrasse",
                                args, tmp_path)
    assert res["tokens"] == ["sanierung", "kaiserstrasse"]
    assert res["token_matches"] == {"sanierung": 348, "kaiserstrasse": 104}
    assert res["matched"] == 14 and res["stories"] == 1
    assert calls[0][0] == ["sanierung"]
    assert calls[0][1] == ["kaiserstrasse", "kaiserstraße"]
    data = json.loads((tmp_path /
                       "sanierung-kaiserstrasse-kaiserstrasse.json"
                       ).read_text(encoding="utf-8"))
    assert data["provenance"]["token_matches"] == res["token_matches"]
    assert data["term"] == "sanierung kaiserstrasse"


def test_unique_path_collision_suffix(tmp_path):
    (tmp_path / "term.md").write_text("x", encoding="utf-8")
    first = kgTopicStory._unique_path(tmp_path, "term")
    first.write_text("y", encoding="utf-8")
    second = kgTopicStory._unique_path(tmp_path, "term")
    assert first.name == "term-2.md" and second.name == "term-3.md"


def test_slugify_ascii_and_umlauts():
    assert kgTopicStory.slugify("Kaiserstraße", "Straßenbahn") == \
        "kaiserstrasse-strassenbahn"
    assert kgTopicStory.slugify("Turmbergbahn", "Planung & Bau") == \
        "turmbergbahn-planung-bau"


def test_summarize_run_counts():
    results = [{"term": "kultur", "status": "ok", "matched": 10,
                "scanned": 8314, "newsletter_articles": 3, "filtered": 2,
                "stories": 2,
                "token_matches": {"kultur": 10}},
               {"term": "sanierung kaiserstrasse", "status": "empty",
                "matched": 0, "scanned": 8314, "newsletter_articles": 0,
                "filtered": 0, "stories": 0,
                "token_matches": {"sanierung": 0, "kaiserstrasse": 0}}]
    summary = kgTopicStory.summarize_run(results)
    assert "status=ok" in summary and "status=empty" in summary
    assert "kultur=10" in summary
    assert "sanierung=0, kaiserstrasse=0" in summary
    assert "[tokens:" in summary
    assert "terms ok/empty: 2/2" in summary


def test_story_prompt_carries_evidence_level_rules():
    for marker in ("Antrag/Vorschlag", "Beschluss", "nicht-authoritativ",
                   "Herkunft", "keinen dokumentierten Beschluss"):
        assert marker in kgTopicStory.PROMPT_STORY


def test_evidence_digest_labels_stages_and_provenance():
    digest = kgTopicStory.evidence_digest(
        [{"pair_id": 9, "file_sid": 3, "meeting_date": "2021-07-27",
          "facts": {"meeting_date": "2021-07-27", "topic": "t"},
          "statements": [
              {"stage": "request", "doc_sid": None,
               "fields": {"topic": "Antrag auf X"}},
              {"stage": "grounding", "doc_sid": 7,
               "fields": {"cost": "1.000 €"}}]}],
        [{"path": "/n/2021-08-01/Meldung.md", "date": "2021-08-01",
          "title": "Meldung", "excerpt": "Etwas passiert."}])
    assert "[Antrag/Vorschlag, doc_sid=None]" in digest
    assert "[verifizierte Sachdaten, doc_sid=7]" in digest
    assert "[Öffentliches Argument, nicht-authoritativ]" in digest
    assert "/n/2021-08-01/Meldung.md" in digest


def test_registry_story_write_matches_script(tmp_path):
    cfg = json.loads((Path(__file__).resolve().parents[2] /
                      "config" / "instruction_prompts.json").read_text(
                          encoding="utf-8"))
    entry = cfg["prompts"]["story-write"]
    assert entry["text"] == kgTopicStory.PROMPT_STORY
    assert entry["source"].startswith("scripts/kgTopicStory.py:")
    for pid, const in (("story-relevance-filter", "PROMPT_FILTER"),
                       ("story-views", "PROMPT_VIEWS")):
        assert cfg["prompts"][pid]["text"] == getattr(kgTopicStory, const)
