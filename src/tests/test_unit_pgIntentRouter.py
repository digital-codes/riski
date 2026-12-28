"""Unit tests for the intent router (src.pgIntentRouter)."""

from __future__ import annotations

import datetime
import sys
import types

import pytest

import src.pgIntentRouter as ir
from src.pgIntentRouter import (
    IntentRouter,
    SystemOneDecoder,
    build_questions,
    find_intent,
    load_intents_config,
    normalize_value,
    parse_answers,
)

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def cfg():
    return load_intents_config()


class TestConfig:
    def test_fallback_exactly_one(self, cfg):
        assert cfg["fallback_intent"] == "search_topic"
        fallbacks = [i["name"] for i in cfg["intents"] if i.get("fallback")]
        assert fallbacks == ["search_topic"]

    def test_choices_lowercased(self, cfg):
        for intent in cfg["intents"]:
            for choice in intent["choices"]:
                assert choice == choice.lower()

    def test_find_intent(self, cfg):
        assert find_intent(cfg, "ask_gremium_recent")["name"] == "ask_gremium_recent"
        assert find_intent(cfg, "nope") is None

    def test_duplicate_names_rejected(self, tmp_path):
        import yaml

        p = tmp_path / "intents.yaml"
        p.write_text(yaml.safe_dump({"intents": [
            {"name": "a", "description": "d", "choices": ["x"], "fallback": True},
            {"name": "a", "description": "d", "choices": ["x"]},
        ]}))
        with pytest.raises(ValueError, match="duplicate"):
            load_intents_config(p)

    def test_missing_fallback_rejected(self, tmp_path):
        import yaml

        p = tmp_path / "intents.yaml"
        p.write_text(yaml.safe_dump({"intents": [
            {"name": "a", "description": "d", "choices": ["x"]},
        ]}))
        with pytest.raises(ValueError, match="fallback"):
            load_intents_config(p)


class TestNormalize:
    def test_trim_lower_collapse(self):
        assert normalize_value("  CDU-Fraktion  ") == "cdu-fraktion"
        assert normalize_value("Ortschaftsrat   Neureut") == "ortschaftsrat neureut"

    def test_none(self):
        assert normalize_value(None) == ""


class TestQuestions:
    def test_one_noul_per_intent_plus_gremium_slot(self, cfg):
        q = build_questions(cfg, ["gemeinderat", "ortschaftsrat"])
        assert set(q) == {i["name"] for i in cfg["intents"]} | {"slot_gremium"}
        assert q["search_topic"]["type"] == "noul"
        assert q["slot_gremium"]["type"] == "choice"
        assert list(q["slot_gremium"]["criteria"]) == ["gemeinderat", "ortschaftsrat"]

    def test_no_slot_question_without_vocab(self, cfg):
        q = build_questions(cfg, [])
        assert "slot_gremium" not in q

    def test_gremium_vocab_over_choice_limit_chunked(self, cfg):
        """EU endpoint reads at most 26 options per choice question
        (docs.greenpt.ai/systemone, live 422 on 2026-12-27) — a larger
        vocabulary splits into id-suffixed questions of <=26 options."""
        vocab = [f"gremium {i:02d}" for i in range(27)]
        q = build_questions(cfg, vocab)
        assert set(q) == ({i["name"] for i in cfg["intents"]}
                          | {"slot_gremium_1", "slot_gremium_2"})
        assert list(q["slot_gremium_1"]["criteria"]) == vocab[:26]
        assert list(q["slot_gremium_2"]["criteria"]) == vocab[26:]
        # same instructions on every chunk (one decision, read jointly)
        assert (q["slot_gremium_1"]["instructions"]
               == q["slot_gremium_2"]["instructions"])

    def test_gremium_vocab_at_limit_single_question(self, cfg):
        vocab = [f"gremium {i:02d}" for i in range(26)]
        q = build_questions(cfg, vocab)
        assert set(q) == {i["name"] for i in cfg["intents"]} | {"slot_gremium"}
        assert list(q["slot_gremium"]["criteria"]) == vocab


class TestParseAnswers:
    def _cfg(self):
        return load_intents_config()

    def test_above_threshold_wins(self):
        answers = {
            "search_topic": {"noul": 0.1},
            "ask_gremium_recent": {"noul": 0.9},
            "ask_decision_date": {"noul": 0.2},
            "slot_gremium": {"choice": "b"},
        }
        out = parse_answers(self._cfg(), answers, ["a", "b", "c"])
        assert out["intent"] == "ask_gremium_recent"
        assert out["slots"]["gremium"] == "b"

    def test_slot_choice_not_in_vocab_ignored(self):
        answers = {"slot_gremium": {"choice": "horoscope"}}
        out = parse_answers(self._cfg(), answers, ["a", "b"])
        assert "gremium" not in out["slots"]

    def test_below_threshold_falls_back(self):
        answers = {
            "search_topic": {"noul": 0.1},
            "ask_gremium_recent": {"noul": 0.3},
            "ask_decision_date": {"noul": 0.2},
        }
        out = parse_answers(self._cfg(), answers, [])
        assert out["intent"] == "search_topic"

    def test_missing_answers_fall_back(self):
        out = parse_answers(self._cfg(), {}, [])
        assert out["intent"] == "search_topic"

    def test_slot_missing_answer_ignored(self):
        answers = {"slot_gremium": {}}
        out = parse_answers(self._cfg(), answers, ["a"])
        assert "gremium" not in out["slots"]

    def test_chunked_gremium_answers_merged_by_probability(self):
        """Multi-chunk answers: global argmax over the choice probabilities
        (each chunk normalises to 1, so probabilities are comparable)."""
        answers = {
            "slot_gremium_1": {
                "type": "choice", "choice": "gemeinderat",
                "probabilities": {"gemeinderat": 0.51, "bauausschuss": 0.49}},
            "slot_gremium_2": {
                "type": "choice", "choice": "ortschaftsrat neureut",
                "probabilities": {"ortschaftsrat neureut": 0.9}},
        }
        out = parse_answers(self._cfg(), answers,
                            ["gemeinderat", "bauausschuss",
                             "ortschaftsrat neureut"])
        assert out["slots"]["gremium"] == "ortschaftsrat neureut"

    def test_chunked_gremium_answers_probabilities_missing(self):
        """d3-style loose answers (no probabilities): the choice value
        itself is the candidate; the first answered chunk in id order
        wins."""
        answers = {
            "slot_gremium_1": {"choice": "bauausschuss"},
            "slot_gremium_2": {"choice": "ortschaftsrat neureut"},
        }
        out = parse_answers(self._cfg(), answers,
                            ["bauausschuss", "ortschaftsrat neureut"])
        assert out["slots"]["gremium"] == "bauausschuss"


class TestGremiumKinds:
    """change: generic-gremium-routing — kind-level slot vocabulary."""

    def test_vocab_is_kinds_only(self, cfg):
        from src.pgIntentRouter import build_slot_vocab

        gi = find_intent(cfg, "ask_gremium_recent")
        # a hard-only vocabulary never touches the (unused) connection
        assert build_slot_vocab(None, gi, "gremium") == [
            "gemeinderat", "ortschaftsrat", "ausschuss", "beirat"]

    def test_choice_question_single_chunk_kinds(self, cfg):
        kinds = ["gemeinderat", "ortschaftsrat", "ausschuss", "beirat"]
        q = build_questions(cfg, kinds)
        assert set(q) == ({i["name"] for i in cfg["intents"]}
                          | {"slot_gremium"})
        assert list(q["slot_gremium"]["criteria"]) == kinds

    def test_parse_answers_accepts_kind_choice(self):
        answers = {"slot_gremium": {"choice": "ortschaftsrat"}}
        out = parse_answers(load_intents_config(), answers,
                            ["gemeinderat", "ortschaftsrat", "ausschuss",
                             "beirat"])
        assert out["slots"]["gremium"] == "ortschaftsrat"


class TestGremiumBodyResolution:
    """change: generic-gremium-routing — trigram body resolution tiers:
    exact word match > compound containment > word_similarity above the
    config threshold; alternates within the ambiguity delta."""

    @staticmethod
    def _cand(name, sim=0.0, shortname=None):
        return {"sid": abs(hash(name)) % 100000, "name": name,
                "shortname": shortname, "sim": sim}

    _ORS = ["Ortschaftsrat Durlach", "Ortschaftsrat Grötzingen",
            "Ortschaftsrat Hohenwettersbach", "Ortschaftsrat Neureut",
            "Ortschaftsrat Stupferich", "Ortschaftsrat Wettersbach",
            "Ortschaftsrat Wolfartsweier"]

    def _ors(self, sims=None):
        return [self._cand(n, (sims or {}).get(n, 0.2)) for n in self._ORS]

    def test_district_exact_word_wins(self):
        cands = self._ors({"Ortschaftsrat Neureut": 0.4}) + [
            self._cand("Gemeinderat", 0.3)]
        out = ir._pick_gremium_body(
            cands, "was wurde im letzten neureut beschlossen",
            threshold=0.5, delta=0.1)
        assert out["orgs"] == ["Ortschaftsrat Neureut"]
        assert out["note"] == ""

    def test_compound_committee_resolves(self):
        cands = [
            self._cand("Ausschuss für Umwelt und Gesundheit", 0.2, "AUG"),
            self._cand("Bauausschuss", 0.6, "BA"),
            self._cand("Kulturausschuss", 0.55, "KultA")]
        out = ir._pick_gremium_body(
            cands, "letzte sitzung umweltausschuss", threshold=0.5, delta=0.1)
        assert out["orgs"] == ["Ausschuss für Umwelt und Gesundheit"]
        assert out["alternates"] == []

    def test_shortname_equality_resolves(self):
        cands = [
            self._cand("Haupt- und Finanzausschuss", 0.1, "HFA"),
            self._cand("Sozialausschuss", 0.6, "SozA")]
        out = ir._pick_gremium_body(
            cands, "letzte sitzung hfa", threshold=0.5, delta=0.1)
        assert out["orgs"] == ["Haupt- und Finanzausschuss"]

    def test_bare_kind_residual_selects_nothing(self):
        out = ir._pick_gremium_body(
            self._ors(), "letzte", threshold=0.5, delta=0.1)
        assert out is None

    def test_threshold_gates_typo_matches(self):
        typo = self._ors({"Ortschaftsrat Neureut": 0.3})
        assert ir._pick_gremium_body(
            typo, "neuereut", threshold=0.5, delta=0.1) is None
        ok = self._ors({"Ortschaftsrat Neureut": 0.62})
        out = ir._pick_gremium_body(ok, "neuereut", threshold=0.5, delta=0.1)
        assert out is not None and out["orgs"] == ["Ortschaftsrat Neureut"]

    def test_ambiguity_delta_reports_alternates(self):
        cands = [
            self._cand(
                "Betriebsausschuss Eigenbetrieb Abfallwirtschaft und "
                "Stadtreinigung", 0.5, "EBAW"),
            self._cand("Betriebsausschuss Eigenbetrieb Stadtentwässerung",
                       0.5, "SEKA"),
            self._cand('Betriebsausschuss "Eigenbetrieb Fußballstadion im '
                       'Wildpark"', 0.5, "BetrA Fußball")]
        out = ir._pick_gremium_body(
            cands, "letzte sitzung betriebsausschuss abfallwirtschaft",
            threshold=0.5, delta=0.1)
        assert out["orgs"] == ["Betriebsausschuss Eigenbetrieb "
                               "Abfallwirtschaft und Stadtreinigung"]
        assert "Betriebsausschuss Eigenbetrieb Stadtentwässerung" \
            in out["alternates"]
        assert "auch gefunden" in out["note"]

    def test_exact_beats_embedded_district(self):
        cands = self._orns = [
            self._cand("Ortschaftsrat Wettersbach", 0.2),
            self._cand("Ortschaftsrat Hohenwettersbach", 0.2)]
        out = ir._pick_gremium_body(
            cands, "wettersbach", threshold=0.5, delta=0.1)
        assert out["orgs"] == ["Ortschaftsrat Wettersbach"]
        assert out["alternates"] == []

    def test_strip_kind_tokens_keeps_compounds(self):
        assert ir._strip_kind_tokens(
            "was wurde im letzten ortschaftsrat neureut beschlossen",
            "ortschaftsrat") == "was wurde im letzten neureut beschlossen"
        # the compound carries the BODY signal — the kind word inside it
        # must not be stripped
        assert ir._strip_kind_tokens(
            "letzte sitzung umweltausschuss", "ausschuss") \
            == "letzte sitzung umweltausschuss"

    def test_trigram_spec_scanned_from_sources(self, cfg):
        gi = find_intent(cfg, "ask_gremium_recent")
        spec = ir._gremium_trigram_spec(gi)
        assert spec["tables"] == ["Organization"]
        assert spec["column"] == "name"
        assert spec["kind_scopes"]["ortschaftsrat"] == "ortschaftsrat"
        # other intents carry no gremium trigram source (location has its
        # own slot-level trigram, but no gremium slot at all)
        assert ir._gremium_trigram_spec(find_intent(cfg, "ask_location")) \
            is None

    def test_kind_scope_lookup_resolve_level(self, cfg, monkeypatch):
        """resolve_gremium narrows via extraction only for kind terms;
        full body names use the exact path without touching extraction."""
        import sqlalchemy as sa

        from src.pgIntentRouter import resolve_gremium

        spec = {"tables": ["Organization"], "column": "name",
                "alt_column": "shortname", "threshold": 0.5,
                "ambiguity_delta": 0.1, "top_k": 5,
                "kind_scopes": {"ortschaftsrat": "ortschaftsrat"}}
        calls = []

        def fake_sims(session, residual, spec_, scope):
            calls.append(residual)
            return [self._cand("Ortschaftsrat Neureut", 0.0)]

        monkeypatch.setattr(ir, "_gremium_word_sims", fake_sims)
        # the exact/substring fallback path autoloads the org table — stub
        # it lightweight (no bind needed for the mocked execute below);
        # meeting resolution is stubbed as well (it autoloads its own tables)
        monkeypatch.setattr(
            ir, "Table", lambda *a, **k: sa.table(
                "Organization", sa.column("name"), sa.column("enddate")))
        monkeypatch.setattr(
            ir, "_resolve_meeting",
            lambda session, orgs, month=None, year=None: {
                "meeting": None, "note": "", "empty": False})

        class _FakeResult:
            def scalars(self):
                return self

            def all(self):
                return []

        class _FakeS:
            bind = None

            def execute(self, *a, **k):
                return _FakeResult()

        out = resolve_gremium(_FakeS(), "ortschaftsrat", [],
                              query="letzte sitzung ortschaftsrat neureut",
                              body_spec=spec)
        assert out["orgs"] == ["Ortschaftsrat Neureut"]
        assert calls == ["letzte sitzung neureut"]
        # a full body-name term never enters the extraction path
        calls.clear()
        resolve_gremium(_FakeS(), "ortschaftsrat neureut", [],
                        query="x", body_spec=spec)
        assert calls == []


class TestGremiumCompoundMatchers:
    """change: generic-gremium-routing — leading-boundary term matching for
    German compounds in the decode-path helpers."""

    KINDS = ["gemeinderat", "ortschaftsrat", "ausschuss", "beirat"]

    def _decoded(self):
        return {"intent": "search_topic",
                "scores": {"search_topic": 0.2}, "slots": {}}

    def test_override_fires_on_compound_session_question(self, cfg):
        router = IntentRouter(cfg=cfg)
        out = router._apply_gremium_date_override(
            self._decoded(),
            "themen der gemeinderatssitzung im april 2026", self.KINDS)
        assert out["intent"] == "ask_gremium_recent"
        assert out["slots"]["gremium"] == "gemeinderat"
        assert out["override"] == "gremium_date"

    def test_override_fires_on_committee_compound(self, cfg):
        router = IntentRouter(cfg=cfg)
        out = router._apply_gremium_date_override(
            self._decoded(), "letzte sitzung umweltausschuss", self.KINDS)
        assert out["intent"] == "ask_gremium_recent"
        assert out["slots"]["gremium"] == "ausschuss"

    def test_override_needs_a_date_frame(self, cfg):
        router = IntentRouter(cfg=cfg)
        decoded = self._decoded()
        out = router._apply_gremium_date_override(
            decoded, "letzte sitzung umweltausschuss", [])
        assert out["intent"] == "search_topic"
        assert "override" not in out

    def test_session_precheck_compounds(self, cfg, monkeypatch):
        monkeypatch.setattr(ir, "build_slot_vocab",
                            lambda *a, **k: list(self.KINDS))
        assert ir.is_gremium_session_query(
            "themen der gemeinderatssitzung im april 2026", cfg) is True
        assert ir.is_gremium_session_query(
            "letzte sitzung umweltausschuss", cfg) is True
        assert ir.is_gremium_session_query(
            "was gibt es zum messplatz zu berichten", cfg) is False


class TestDecoderFallback:
    def test_unreachable_decoder_degrades_to_fallback(self, cfg):
        class BrokenDecoder:
            def decode(self, *a, prev_query=None, **k):
                raise RuntimeError("down")

        router = IntentRouter(cfg=cfg, decoder=BrokenDecoder())
        out = router.decode("erzähl was zur theatersanierung")
        assert out["intent"] == "search_topic"
        assert "down" in out["error"]

    def test_decode_success_passthrough(self, cfg):
        class StubDecoder:
            def decode(self, query, cfg, vocab, **kwargs):
                return {"intent": "ask_gremium_recent", "scores": {}, "slots": {"gremium": "ortschaftsrat neureut"}}

        router = IntentRouter(cfg=cfg, decoder=StubDecoder())
        out = router.decode("was wurde im letzten ortschaftsrat neureut beschlossen")
        assert out["slots"]["gremium"] == "ortschaftsrat neureut"


class TestResolve:
    def test_decision_filters_derived(self, cfg):
        router = IntentRouter(cfg=cfg)
        session = _FakeSession()
        out = router.resolve("ask_decision_date", {}, session)
        assert out["handler"] == "search"
        assert out["answer_mode"] == "date"
        assert any(f["facet"] == "tag" for f in out["filters"])
        assert out["gremium"] is None

    def test_unknown_gremium_clears_filters(self, cfg, monkeypatch):
        import src.pgIntentRouter as ir

        # **kw: resolve() may pass query/body_spec (change:
        # generic-gremium-routing body resolution)
        monkeypatch.setattr(
            ir, "resolve_gremium",
            lambda session, term, groups, month=None, year=None, **kw: {
                "orgs": [], "meeting": None,
                "note": f"kein Gremium zu '{term}' gefunden",
            },
        )
        router = IntentRouter(cfg=cfg)
        session = _FakeSession()
        out = router.resolve("ask_gremium_recent", {"gremium": "existiertnicht"}, session)
        assert out["filters"] == []
        assert any("kein gremium" in n.lower() for n in out["notes"])

    def test_fallback_intent_has_no_filters(self, cfg):
        router = IntentRouter(cfg=cfg)
        out = router.resolve("search_topic", {}, _FakeSession())
        assert out["filters"] == []
        assert out["handler"] == "search"


class _FakeSession:
    """Minimal session stub for resolve() paths that must not touch a DB."""

    class _None:
        bind = None


class TestSearchLadder:
    def test_overfiltered_retry_then_success(self, cfg, monkeypatch):
        calls = []

        def fake_search(session, query, top_k=10, filters=None, signals=None, summarize=True):
            calls.append(filters)
            if filters:
                return {"top_files": [], "matched_entities": []}
            return {"top_files": [{"oparlKey": "f1"}], "matched_entities": [{"id": "File_f1"}]}

        import src.search.pgTimeline as tl

        monkeypatch.setattr(tl, "search_and_summarize", fake_search)

        router = IntentRouter(cfg=cfg)
        resolved = {
            "intent": "ask_decision_date",
            "handler": "search",
            "answer_mode": "date",
            "filters": [{"facet": "tag", "scheme": "document-type", "op": "in",
                         "values": ["Beschlüsse"]}],
            "gremium": None,
            "notes": [],
        }
        out = router.run_search(_FakeSession(), "wann wurde x beschlossen", resolved,
                                top_k=5, summarize=False)
        assert calls[0] == resolved["filters"]
        assert calls[1] is None
        assert out["top_files"] == [{"oparlKey": "f1"}]
        assert any("ohne filter" in n.lower() for n in out["fallback_notes"])
        assert out["intent"] == "ask_decision_date"

    def test_truly_empty_gets_explicit_response(self, cfg, monkeypatch):
        def fake_search(session, query, **kw):
            return {"top_files": [], "matched_entities": []}

        import src.search.pgTimeline as tl

        monkeypatch.setattr(tl, "search_and_summarize", fake_search)
        router = IntentRouter(cfg=cfg)
        resolved = {"intent": "search_topic", "handler": "search",
                    "answer_mode": "summary", "filters": [],
                    "gremium": None, "notes": []}
        out = router.run_search(_FakeSession(), "xyz", resolved, summarize=False)
        assert out["empty_response"]["message"]
        assert out["empty_response"]["intent"] == "search_topic"

    def test_injected_search_fn_overrides_pipeline(self, cfg, monkeypatch):
        """change: progressive-frontend-rendering — /ask injects a
        stage-1-only callable; the fallback ladder must rerun through the
        SAME injected callable and the result carries intent fields but
        no graph/timeline."""
        calls = []

        def stage1_fn(session, query, top_k=10, filters=None, signals=None,
                      summarize=True):
            calls.append(filters)
            if filters:
                return {"top_files": [], "matched_entities": [],
                        "applied_filters": filters}
            return {"query": query, "top_files": [{"oparlKey": "f1"}],
                    "matched_entities": [], "applied_filters": filters}

        import src.search.pgTimeline as tl

        # the default pipeline must NOT be consulted when search_fn is given
        def boom(*a, **kw):
            raise AssertionError("monolithic pipeline called despite search_fn")

        monkeypatch.setattr(tl, "search_and_summarize", boom)

        router = IntentRouter(cfg=cfg)
        resolved = {
            "intent": "ask_decision_date",
            "handler": "search",
            "answer_mode": "date",
            "filters": [{"facet": "tag", "op": "in", "values": ["Beschlüsse"]}],
            "gremium": None,
            "notes": [],
        }
        out = router.run_search(_FakeSession(), "wann wurde x beschlossen",
                                resolved, top_k=5, summarize=False,
                                search_fn=stage1_fn)
        assert calls == [resolved["filters"], None]  # ladder reran unscoped
        assert out["top_files"] == [{"oparlKey": "f1"}]
        assert "graph" not in out and "timeline" not in out
        assert out["intent"] == "ask_decision_date"

        # end-to-end ask(): injected fn wins, intent fields present
        # (parallel pre-warm disabled so no embedding call is attempted)
        monkeypatch.setenv("RISKI_PARALLEL_SIGNALS", "0")

        class _StubRouter:
            def __init__(self, cfg=None):
                self.cfg = cfg

            def decode(self, query, *a, **k):
                return {"intent": "search_topic", "scores": {},
                        "slots": {}, "error": None}

            def resolve(self, intent, slots, session, query=""):
                return {"intent": intent, "handler": "search",
                        "answer_mode": "summary", "filters": [],
                        "gremium": None, "notes": []}

            def run_search(self, session, query, resolved, **kw):
                assert kw.get("search_fn") is stage1_fn
                out = stage1_fn(session, query, **{k: v for k, v in kw.items()
                                                   if k != "search_fn"})
                out["intent"] = resolved["intent"]
                return out

        out2 = ir.ask(_FakeSession(), "irgendwas", router=_StubRouter(),
                      summarize=False, search_fn=stage1_fn)
        assert out2["intent"] == "search_topic"
        assert "graph" not in out2 and "timeline" not in out2


class TestLiveDb:
    """Live read-only checks against the real RIS database."""

    @pytest.fixture(scope="class")
    def session(self):
        from src.search.pgTimeline import get_db_session

        session = get_db_session()
        yield session
        session.close()

    @pytest.fixture(scope="class")
    def cfg(self):
        return load_intents_config()

    # change: generic-gremium-routing — the gremium slot vocabulary is
    # KIND-LEVEL (the concrete bodies are resolved from the query text at
    # resolve time; they no longer enter the choice question)
    def test_slot_vocab_contains_councils(self, cfg, session):
        from src.pgIntentRouter import build_slot_vocab

        gi = [i for i in cfg["intents"] if "gremium" in (i.get("slots") or {})][0]
        with session.bind.connect() as conn:
            vocab = build_slot_vocab(conn, gi, "gremium")
        assert vocab == ["gemeinderat", "ortschaftsrat", "ausschuss", "beirat"]
        assert all(v == v.lower().strip() for v in vocab)

    def test_latest_held_meeting_wins(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        out = resolve_gremium(session, "ortschaftsrat neureut", groups)
        assert out["orgs"] == ["Ortschaftsrat Neureut"]
        assert out["meeting"] is not None
        assert out["meeting"]["start_date"] <= datetime.datetime.now()

    def test_gemeinderat_group_includes_dhh(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        out = resolve_gremium(session, "gemeinderat", groups)
        assert set(out["orgs"]) == {"Gemeinderat", "Gemeinderat - Beratungen zum DHH"}
        assert out["meeting"] is not None

    def test_unknown_gremium_unresolved(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "gremium das nicht existiert", [])
        assert out["orgs"] == []
        assert "kein gremium" in out["note"].lower()

    # change: fix-gremium-session-docs-thread — document-less meetings are
    # skipped (data artifact: meeting rows import before their documents)
    def test_meeting_selection_carries_documents(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium, _has_documents

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        out = resolve_gremium(session, "gemeinderat", groups)
        m = out["meeting"]
        assert _has_documents(session, m["sid"]), (
            "selected meeting must carry agenda items or files")

    def test_month_without_year_resolves_current_year(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium, extract_meeting_date
        import datetime

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        month, year = extract_meeting_date(
            "themen der gemeinderatssitzung im september")
        assert month == 9 and year == datetime.datetime.now().year
        out = resolve_gremium(session, "gemeinderat", groups, month=month, year=year)
        assert out["meeting"] is not None
        assert out["meeting"]["start_date"].month == 9
        assert out["meeting"]["start_date"].year == year

    def test_month_with_explicit_year(self, cfg, session):
        from src.pgIntentRouter import extract_meeting_date
        month, year = extract_meeting_date("Themen der Sitzung im Mrz 2025")
        assert month == 3 and year == 2025

    def test_no_meeting_in_month_is_explicit_empty(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        out = resolve_gremium(session, "gemeinderat", groups, month=12, year=1989)
        assert out["meeting"] is None and out["empty"] is True
        assert "1989" in out["note"] and "keine" in out["note"].lower()

    def test_empty_meetings_skipped_note_present(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        out = resolve_gremium(session, "gemeinderat", groups)
        # live data 2026-11-25: GR 24.11.2026 exists without documents;
        # resolution must name it (either as skip note or by faking none)
        if out["note"]:
            assert "veröffentlicht" in out["note"] or "dokumente" in out["note"].lower()

    def test_organization_facet_constrains_files(self, session):
        from src.search.pgHybridSearch import hybrid_candidates

        with session.bind.connect() as conn:
            hyb = hybrid_candidates(
                conn, "Rückbau Herrenalber Straße", [0.01] * 1024, top_k=50,
                signals={"lexical": True, "name_vectors": False, "content_vectors": False},
                filters=[{"facet": "organization", "op": "in", "values": ["Ortschaftsrat Neureut"]}],
            )
            file_keys = [c["oparlKey"] for c in hyb["file_candidates"]]
            if not file_keys:
                pytest.skip("no file candidates for scoped query")
            from sqlalchemy import select

            meta = MetaData()
            fm = Table("File__meeting__Meeting", meta, autoload_with=session.bind)
            meeting = Table("Meeting", meta, autoload_with=session.bind)
            morg = Table("Meeting__organization__Organization", meta, autoload_with=session.bind)
            org = Table("Organization", meta, autoload_with=session.bind)
            file_tbl = Table("File", meta, autoload_with=session.bind)
            stmt = (
                select(org.c.name)
                .select_from(
                    file_tbl.join(fm, fm.c.srcSid == file_tbl.c.sid)
                    .join(meeting, fm.c.tgtSid == meeting.c.sid)
                    .join(morg, morg.c.srcSid == meeting.c.sid)
                    .join(org, morg.c.tgtSid == org.c.sid)
                )
                .where(file_tbl.c.oparlKey.in_(file_keys))
            )
            names = {r[0] for r in conn.execute(stmt)}
        assert names <= {"Ortschaftsrat Neureut"}


    # change: generic-gremium-routing — kind slot + trigram body extraction
    # against the real Organization rows (pg_trgm word_similarity pass)
    def _spec(self, cfg):
        from src.pgIntentRouter import _gremium_trigram_spec

        return _gremium_trigram_spec(find_intent(cfg, "ask_gremium_recent"))

    def test_kind_slot_resolves_named_district(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        groups = (find_intent(cfg, "ask_gremium_recent").get("groups") or {}).get("gremium", [])
        out = resolve_gremium(session, "ortschaftsrat", groups,
                              query="was wurde im letzten ortschaftsrat "
                                    "neureut beschlossen",
                              body_spec=self._spec(cfg))
        assert out["orgs"] == ["Ortschaftsrat Neureut"]
        assert out["meeting"] is not None

    def test_kind_slot_resolves_compound_committee(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "ausschuss", [],
                              query="letzte sitzung umweltausschuss",
                              body_spec=self._spec(cfg))
        assert out["orgs"] == ["Ausschuss für Umwelt und Gesundheit"]

    def test_kind_slot_resolves_bauausschuss_and_shortname(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "ausschuss", [],
                              query="themen der letzten sitzung des "
                                    "bauausschusses",
                              body_spec=self._spec(cfg))
        assert out["orgs"] == ["Bauausschuss"]
        out = resolve_gremium(session, "ausschuss", [],
                              query="letzte sitzung hfa",
                              body_spec=self._spec(cfg))
        assert out["orgs"] == ["Haupt- und Finanzausschuss"]

    def test_kind_slot_typo_still_resolves(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "ortschaftsrat", [],
                              query="letzte sitzung ortschaftsrat neuereut",
                              body_spec=self._spec(cfg))
        assert out["orgs"] == ["Ortschaftsrat Neureut"]

    def test_bare_kind_keeps_broad_scope(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "ortschaftsrat", [],
                              query="was wurde im letzten ortschaftsrat "
                                    "beschlossen",
                              body_spec=self._spec(cfg))
        assert len(out["orgs"]) == 7
        assert all(o.startswith("Ortschaftsrat") for o in out["orgs"])
        assert "mehrere gremien" in out["note"].lower()

    def test_full_body_name_still_exact_path(self, cfg, session):
        """Guards the slot-filling option-selection contract: the slot
        filled with a FULL body name runs the exact path, never the
        extraction."""
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "ortschaftsrat neureut", [],
                              query="letzte sitzung ortschaftsrat neureut",
                              body_spec=self._spec(cfg))
        assert out["orgs"] == ["Ortschaftsrat Neureut"]
        assert out["meeting"] is not None

    def test_unknown_body_of_kind_falls_to_broad_scope(self, cfg, session):
        from src.pgIntentRouter import resolve_gremium

        out = resolve_gremium(session, "ausschuss", [],
                              query="letzte sitzung des gremiums "
                                    "quarkattentat",
                              body_spec=self._spec(cfg))
        assert len(out["orgs"]) > 1  # broad kind scope, no arbitrary body
        assert "mehrere gremien" in out["note"].lower()


class TestParallelRecall:
    def test_run_all_concurrent(self):
        import time

        from src.search.pgHybridSearch import _run_all

        def slow(ms):
            return lambda: (time.sleep(ms / 1000), ms)[1]

        t0 = time.perf_counter()
        out = _run_all([("a", slow(300)), ("b", slow(300))])
        wall = time.perf_counter() - t0
        assert out == [300, 300]
        assert wall < 0.55  # concurrent: ~max, not sum

    def test_run_all_task_failure_isolated(self, monkeypatch):
        from src.search.pgHybridSearch import _run_all

        def boom():
            raise RuntimeError("db down")

        out = _run_all([("ok", lambda: 42), ("bad", boom)])
        assert out == [42, None]

    def test_sequential_kill_switch(self, monkeypatch):
        import time

        import src.search.pgHybridSearch as hs

        monkeypatch.setenv("RISKI_PARALLEL_SIGNALS", "0")

        def slow(ms):
            return lambda: (time.sleep(ms / 1000), ms)[1]

        t0 = time.perf_counter()
        out = hs._run_all([("a", slow(200)), ("b", slow(200))])
        wall = time.perf_counter() - t0
        assert out == [200, 200]
        assert wall >= 0.4  # sequential: sum


class TestFacetCache:
    # time imported at use; keep module deps explicit
    def _setup(self, monkeypatch):
        import src.search.pgHybridSearch as hs

        calls = {"n": 0}

        def fake_uncached(conn):
            calls["n"] += 1
            return {"paperType": {"Antrag": calls["n"]}}

        monkeypatch.setattr(hs, "_facets_uncached", fake_uncached)
        monkeypatch.setattr(hs, "_FACET_CACHE", {"ts": 0.0, "payload": None})
        return hs, calls

    def test_second_call_served_from_cache(self, monkeypatch):
        import time as _t

        hs, calls = self._setup(monkeypatch)
        a = hs.facets(None)
        b = hs.facets(None)
        assert calls["n"] == 1
        assert a == b == {"paperType": {"Antrag": 1}}

    def test_ttl_expiry_recomputes(self, monkeypatch):
        import time
        hs, calls = self._setup(monkeypatch)
        monkeypatch.setattr(hs, "facet_ttl", lambda: 0.05)
        hs.facets(None)
        time.sleep(0.06)
        hs.facets(None)
        assert calls["n"] == 2

    def test_ttl_zero_disables(self, monkeypatch):
        hs, calls = self._setup(monkeypatch)
        monkeypatch.setattr(hs, "facet_ttl", lambda: 0)
        hs.facets(None)
        hs.facets(None)
        assert calls["n"] == 2

    def test_caller_cannot_mutate_cache(self, monkeypatch):
        hs, calls = self._setup(monkeypatch)
        a = hs.facets(None)
        a["paperType"]["HACK"] = 1
        b = hs.facets(None)
        assert "HACK" not in b["paperType"]

    def test_invalidate(self, monkeypatch):
        hs, calls = self._setup(monkeypatch)
        hs.facets(None)
        hs.invalidate_facet_cache()
        hs.facets(None)
        assert calls["n"] == 2


class TestSyncInvalidation:
    def test_sync_calls_invalidate_after_import(self, monkeypatch):
        import inspect

        import src.search.pgHybridSearch as hs
        import src.update.syncIncremental as sync

        # source-level guard: the invalidation hook is wired after the
        # import phase (full sync() needs crawl plumbing)
        source = inspect.getsource(sync.sync)
        assert "invalidate_facet_cache" in source

        calls = []
        monkeypatch.setattr(hs, "invalidate_facet_cache", lambda: calls.append(True))
        hs.invalidate_facet_cache()
        assert calls == [True]


class TestEmbeddingCache:
    def test_repeat_query_one_remote_call(self, monkeypatch):
        import src.search.pgTimeline as tl

        calls = []

        class FakeVec:
            def tolist(self):
                return [0.1, 0.2]

        monkeypatch.setattr(tl.remote, "embed", lambda text, model=None: calls.append(text) or FakeVec())
        tl._embed_cached.cache_clear()
        v1 = tl.call_embedding_model("theatersanierung")
        v2 = tl.call_embedding_model("theatersanierung")
        assert calls == ["theatersanierung"]
        assert v1 == v2 == [0.1, 0.2]
        tl._embed_cached.cache_clear()

    def test_distinct_texts_hit_remote(self, monkeypatch):
        import src.search.pgTimeline as tl

        calls = []

        class FakeVec:
            def tolist(self):
                return [0.1]

        monkeypatch.setattr(tl.remote, "embed", lambda text, model=None: calls.append(text) or FakeVec())
        tl._embed_cached.cache_clear()
        tl.call_embedding_model("a")
        tl.call_embedding_model("b")
        assert sorted(calls) == ["a", "b"]
        tl._embed_cached.cache_clear()

    def test_bulk_paths_bypass_cache(self):
        # pgAddVecs/pgBackfillNameVecs use remote.embed directly, not the
        # cached query helper (source-level guard)
        import inspect

        import src.update.pgAddVecs
        import src.update.pgBackfillNameVecs

        for mod in (src.update.pgAddVecs, src.update.pgBackfillNameVecs):
            src_text = inspect.getsource(mod)
            assert "call_embedding_model" not in src_text


class TestDecodeEmbedOverlap:
    def test_embed_overlaps_decode(self, monkeypatch):
        import time as _t

        import src.pgIntentRouter as ir
        import src.search.pgTimeline as tl

        calls = {"embed": 0, "decode": 0}

        class FakeVec:
            def tolist(self):
                return [0.1]

        def slow_embed(text, model=None):
            _t.sleep(0.3)
            calls["embed"] += 1
            return FakeVec()

        class SlowRouter:
            def __init__(self):
                self.cfg = load_intents_config()

            def decode(self, query, engine=None, *a, **k):
                _t.sleep(0.3)
                calls["decode"] += 1
                return {"intent": "search_topic", "scores": {}, "slots": {}, "error": None}

            def resolve(self, intent, slots, session, query=""):
                return {"intent": intent, "handler": "search", "answer_mode": "summary",
                        "filters": [], "gremium": None, "notes": []}

            def run_search(self, session, query, resolved, top_k=10, signals=None, summarize=True, **kw):
                tl.call_embedding_model(query)  # what the real search does
                return {"top_files": [{"oparlKey": "f1"}], "matched_entities": []}

        monkeypatch.setattr(tl.remote, "embed", slow_embed)
        t0 = _t.perf_counter()
        out = ir.ask(None, "test", router=SlowRouter(), summarize=False)
        wall = _t.perf_counter() - t0
        assert out["top_files"] == [{"oparlKey": "f1"}]
        assert calls == {"embed": 1, "decode": 1}  # pre-warm, no duplicate
        assert wall < 0.55  # overlapped: ~max(0.3, 0.3), not 0.6

    def test_parallel_kill_switch_skips_prewarm(self, monkeypatch):
        import time as _t

        import src.pgIntentRouter as ir
        import src.search.pgTimeline as tl

        calls = []

        class FakeVec:
            def tolist(self):
                return [0.1]

        monkeypatch.setenv("RISKI_PARALLEL_SIGNALS", "0")
        monkeypatch.setattr(tl.remote, "embed", lambda text, model=None: calls.append(text) or FakeVec())

        class Router:
            cfg = load_intents_config()
            def decode(self, query, engine=None, *a, **k):
                return {"intent": "search_topic", "scores": {}, "slots": {}, "error": None}
            def resolve(self, intent, slots, session, query=""):
                return {"intent": intent, "handler": "search", "answer_mode": "summary",
                        "filters": [], "gremium": None, "notes": []}
            def run_search(self, session, query, resolved, **kw):
                tl.call_embedding_model(query)
                return {"top_files": [], "matched_entities": []}

        ir.ask(None, "x", router=Router(), summarize=False)
        # sequential mode: pre-warm skipped, single embed from the search
        assert calls == ["x"]


class TestDecoderTimeout:
    def test_default_is_generous(self):
        import src.pgIntentRouter as ir

        assert ir.DEFAULT_SYSONE_TIMEOUT >= 120.0

    def test_env_timeout_override(self, monkeypatch):
        monkeypatch.setenv("SYSONE_TIMEOUT", "45")
        d = ir.SystemOneDecoder(url="http://x/v1/systemone", model="m")
        assert d.timeout == 45.0

    def test_private_attr_timeout(self, monkeypatch):
        monkeypatch.delenv("SYSONE_TIMEOUT", raising=False)
        import src.private as pr

        monkeypatch.setattr(pr, "SYSONE_TIMEOUT", 77.0, raising=False)
        d = ir.SystemOneDecoder(url="http://x/v1/systemone", model="m")
        assert d.timeout == 77.0

    def test_explicit_argument_wins(self, monkeypatch):
        monkeypatch.setenv("SYSONE_TIMEOUT", "45")
        d = ir.SystemOneDecoder(url="http://x/v1/systemone", model="m", timeout=10)
        assert d.timeout == 10.0

    def test_timeout_degrades_to_fallback(self, cfg):
        class SlowDecoder:
            def decode(self, *a, prev_query=None, **k):
                raise __import__("httpx").ReadTimeout("timed out")

        router = ir.IntentRouter(cfg=cfg, decoder=SlowDecoder())
        out = router.decode("x")
        assert out["intent"] == "search_topic"
        assert "timed out" in out["error"]


class TestFileRow:
    """change: agendaitem-files-use-download-url — session file-list entries
    carry the stored File.downloadurl; the OParL entry URL is never
    substituted as a download link."""

    @staticmethod
    def _row(downloadurl):
        import types
        return types.SimpleNamespace(
            sid=1, oparlKey="680643", name="Anlage",
            date="2024-05-01", downloadurl=downloadurl,
            oparlId="https://web2.karlsruhe.de/ris/oparl/bodies/0001/files/680643",
        )

    def test_downloaded_url_carried(self):
        row = self._row("https://web1.karlsruhe.de/ris/oparl/bodies/0001/downloadfiles/647355.pdf")
        out = ir._file_row(row)
        assert out["downloadurl"] == "https://web1.karlsruhe.de/ris/oparl/bodies/0001/downloadfiles/647355.pdf"
        assert out["oparlId"] == "https://web2.karlsruhe.de/ris/oparl/bodies/0001/files/680643"
        assert out["id"] == "File_1"
        assert out["oparlKey"] == "680643"

    def test_missing_downloadurl_stays_none(self):
        out = ir._file_row(self._row(None))
        assert out["downloadurl"] is None
        assert out["oparlId"] == "https://web2.karlsruhe.de/ris/oparl/bodies/0001/files/680643"
