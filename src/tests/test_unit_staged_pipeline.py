"""Unit tests for the staged pipeline split (change:
progressive-frontend-rendering): recall (search_stage), timeline
(timeline_stage) and graph (graph_stage) with a single traversal."""

import pytest

from src.search import pgTimeline as tl
pytestmark = pytest.mark.unit


class _FakeSession:
    """Session stub. ``get_bind`` returns a dummy — the geo lookup is
    monkeypatched in these tests, so the engine is never used."""

    def get_bind(self):
        return object()


def _fake_related():
    return {
        "Meeting": [{"sid": 1, "id": 1, "oparlKey": "1",
                     "oparlId": "https://x/m/1", "name": "Rat",
                     "start_date": None, "end_date": None}],
        "AgendaItem": [], "Paper": [], "Consultation": [],
        "Organization": [], "Person": [], "Body": [],
        "Location": [], "AuxFile": [],
        "edges": [{"source": "Meeting_1", "target": "AgendaItem_7",
                   "relation": "agendaItem", "via": "FK"}],
    }


def _stage1(top_files):
    return {"query": "q", "top_files": top_files,
            "matched_entities": [], "facets": {}, "applied_filters": []}


class TestTimelineStage:
    def test_empty_recall_short_circuits(self):
        out = tl.timeline_stage(_FakeSession(), _stage1([]))
        assert out["timeline"] == []
        assert out["related_objects"] is None

    def test_two_scope_traversals_feed_timeline(self, monkeypatch):
        """change: disable-organisation-expansion — the stage runs the
        traversal twice (documents scope without seeds, full scope with
        them); the TIMELINE is still built from the full traversal."""
        calls = []

        def fake_find(session, file_sids, agenda_item_sids=None):
            calls.append(agenda_item_sids)
            return _fake_related()

        monkeypatch.setattr(tl, "find_related_objects", fake_find)
        stage1 = _stage1([{"sid": 10, "oparlKey": "k1", "name": "f"}])
        out = tl.timeline_stage(_FakeSession(), stage1)
        # exactly two traversals: full scope (with seeds) + documents scope
        assert len(calls) == 2
        assert calls[0] == []       # full: agenda_item_seeds lookup (empty here)
        assert calls[1] is None     # documents: no agenda seeds
        # edge log is not turned into timeline events
        assert all(e["type"] != "edges" for g in out["timeline"]
                   for e in g["events"])


class TestGraphStage:
    def test_empty_recall_short_circuits(self):
        out = tl.graph_stage(_FakeSession(), _stage1([]),
                             {"timeline": [], "related_objects": None})
        assert out["graph"] == {"nodes": [], "edges": []}
        assert out["graph_documents"] == {"nodes": [], "edges": []}
        assert out["geo_available"] is False

    def test_documents_scope_is_seed_free_subgraph(self, monkeypatch):
        """change: disable-organisation-expansion — the documents scope is
        the traversal WITHOUT the agenda-item name seeds: seed-block-only
        nodes must not appear in it, while the full scope keeps them. The
        organisation skip applies to the full scope only."""
        def fake_find(session, file_sids, agenda_item_sids=None):
            if agenda_item_sids:
                return {
                    **_fake_related(),
                    "AgendaItem": [{"sid": 8, "id": 8, "oparlKey": "8",
                                    "name": "Seedblock", "meetingSid": 1}],
                    "edges": _fake_related()["edges"] + [
                        {"source": "AgendaItem_8", "target": "Meeting_1",
                         "relation": "meeting", "via": "FK"},
                        {"source": "Consultation_9", "target": "Organization_5",
                         "relation": "organization", "via": "co"}],
                    "Organization": [{"sid": 5, "id": 5, "oparlKey": "5",
                                      "name": "Gemeinderat"}],
                    "Consultation": [{"sid": 9, "id": 9, "oparlKey": "9"}],
                }
            return _fake_related()

        monkeypatch.setattr(tl, "find_related_objects", fake_find)
        monkeypatch.setattr(tl, "agenda_item_seeds", lambda s, me: [8])
        import src.pgGeo as geo_mod
        monkeypatch.setattr(geo_mod, "geo_available_for_keys", lambda *a, **k: False)

        stage1 = _stage1([{"sid": 10, "oparlKey": "k1", "name": "f"}])
        stage2 = tl.timeline_stage(_FakeSession(), stage1)
        stage3 = tl.graph_stage(_FakeSession(), stage1, stage2)

        full_ids = {n["id"] for n in stage3["graph"]["nodes"]}
        doc_ids = {n["id"] for n in stage3["graph_documents"]["nodes"]}
        assert "AgendaItem_8" in full_ids and "AgendaItem_8" not in doc_ids
        # full scope: organisation skipped (hub prevention)
        assert not any(n["type"] == "Organization" for n in stage3["graph"]["nodes"])
        assert not any("Organization_5" in (e["source"], e["target"])
                       for e in stage3["graph"]["edges"])
        # documents scope: plain traversal of this fixture has no orgs anyway
        assert "AgendaItem_8" not in doc_ids

    def test_graph_reuses_traversal_without_mutation(self, monkeypatch):
        """Regression for the shared-mutation hazard: the edge log stays
        in the traversal payload (copied, not popped), so a timeline stage
        run before the graph stage still sees the edges and vice versa."""
        related = _fake_related()

        monkeypatch.setattr(tl, "find_related_objects", lambda s, f, agenda_item_sids=None: related)
        import src.pgGeo as geo_mod
        monkeypatch.setattr(geo_mod, "geo_available_for_keys", lambda *a, **k: True)

        stage1 = _stage1([{"sid": 10, "oparlKey": "k1", "name": "f",
                           "downloadurl": "u", "fileName": "f.pdf"}])
        stage2 = tl.timeline_stage(_FakeSession(), stage1)
        stage3 = tl.graph_stage(_FakeSession(), stage1, stage2)

        # graph was serialized from the same traversal
        assert stage3["graph"]["nodes"], "graph stage produced no nodes"
        assert any(e["relation"] == "agendaItem"
                   for e in stage3["graph"]["edges"])
        # traversal payload was not mutated by the graph stage
        assert related["edges"]
        # ...and a second timeline stage still works (idempotent re-entry)
        stage2b = tl.timeline_stage(_FakeSession(), stage1)
        assert stage2b["timeline"] == stage2["timeline"]


class TestCompositionParity:
    def test_stages_match_monolith_keys(self, monkeypatch):
        """The composed search_and_build_timeline returns the same
        contract as before the split (stage-wise vs monolithic keys)."""
        related = _fake_related()

        monkeypatch.setattr(tl, "find_related_objects", lambda s, f, agenda_item_sids=None: related)
        import src.pgGeo as geo_mod
        monkeypatch.setattr(geo_mod, "geo_available_for_keys", lambda *a, **k: False)

        top_files = [{"sid": 10, "oparlKey": "k1", "name": "f",
                      "fileName": "f.pdf", "downloadurl": "u",
                      "oparlId": "o", "date": None, "distance": 0.1,
                      "match": None}]
        stage1 = {"query": "q", "top_files": top_files,
                  "matched_entities": [{"id": "e1"}], "facets": {"p": {}},
                  "applied_filters": []}
        monkeypatch.setattr(tl, "search_stage", lambda s, q, **kw: stage1)

        result = tl.search_and_build_timeline(_FakeSession(), "q")

        # composed result carries exactly the monolithic contract keys
        assert set(result.keys()) == {
            "query", "top_files", "timeline", "graph", "geo_available",
            "matched_entities", "facets", "applied_filters", "stats",
        }
        assert result["top_files"] == top_files
        assert result["graph"]["nodes"], "graph stage produced no nodes"
        assert result["geo_available"] is False
        assert result["stats"]["total_files"] == 1
        assert result["stats"]["total_events"] == len(
            [e for g in result["timeline"] for e in g["events"]])
        assert "message" not in result


class TestSummaryPrewarmHandoff:
    """/ask → /summarize prewarm handoff (change: ask-parallel-recall):
    the private result key moves into the session store, the client
    payload never carries it, and the summarizer consumes it as context."""

    def test_take_prewarm_pops_key(self):
        from src.search import apiServer as api
        result = {"_summary_prewarm": {"F_1": {"text": "t", "url": "u"}}}
        prewarm = api._take_prewarm(result)
        assert prewarm == {"F_1": {"text": "t", "url": "u"}}
        assert "_summary_prewarm" not in result
        assert api._take_prewarm({}) is None

    def test_run_summarizer_consumes_and_pops(self, monkeypatch):
        from src.search import apiServer as api
        import src.search.pgResultSummarizer as pc

        captured = {}

        def fake_summarize(self, result, context=None):
            captured["context"] = context

        monkeypatch.setattr(pc.ResultSummarizer, "summarize", fake_summarize)
        result = {"top_files": [], "_summary_prewarm": {"F": {"text": "t"}}}
        api._run_summarizer(None, result)
        assert captured["context"] == {"F": {"text": "t"}}
        assert "_summary_prewarm" not in result

    def test_summarize_endpoint_uses_session_prewarm(self, monkeypatch):
        from fastapi.testclient import TestClient
        from src.search import apiServer as api
        import src.search.pgResultSummarizer as pc

        captured = {}

        def fake_summarize(self, result, force=False, use_full_content=False,
                           exclude=None, context=None):
            captured["context"] = context
            result["summary"] = "Stub-Zusammenfassung."

        monkeypatch.setattr(pc.ResultSummarizer, "summarize", fake_summarize)
        monkeypatch.setattr(api, "get_db_session", lambda: type("S", (), {"close": lambda self: None})())
        monkeypatch.setattr(tl, "block_expand_top_files", lambda *a, **k: None)

        seeded = {"100": {"text": "t", "url": "u"}}
        api._sessions["S1"] = {
            "query": "q",
            "filters": [],
            "stage1": {"query": "q", "top_files": []},
            "timeline": None, "graph": None,
            "result": {"query": "q",
                       "top_files": [{"oparlKey": "100", "name": "f",
                                      "sid": 1, "fileName": "f.pdf"}]},
            "summary_prewarm": seeded,
            "stage_lock": None,
        }
        try:
            client = TestClient(api.app)
            r = client.post("/summarize", json={"session_id": "S1"})
        finally:
            api._sessions.pop("S1", None)
        assert r.status_code == 200
        body = r.json()
        assert captured["context"] == seeded
        assert body["summary"] == "Stub-Zusammenfassung."
        assert "_summary_prewarm" not in body

    def test_summarize_endpoint_without_prewarm_falls_back(self, monkeypatch):
        from fastapi.testclient import TestClient
        from src.search import apiServer as api
        import src.search.pgResultSummarizer as pc

        captured = {}

        def fake_summarize(self, result, force=False, use_full_content=False,
                           exclude=None, context=None):
            captured["context"] = context
            result["summary"] = "Stub-Zusammenfassung."

        monkeypatch.setattr(pc.ResultSummarizer, "summarize", fake_summarize)
        monkeypatch.setattr(api, "get_db_session", lambda: type("S", (), {"close": lambda self: None})())
        monkeypatch.setattr(tl, "block_expand_top_files", lambda *a, **k: None)

        api._sessions["S2"] = {
            "query": "q", "filters": [],
            "stage1": {"query": "q", "top_files": []},
            "timeline": None, "graph": None,
            "result": {"query": "q",
                       "top_files": [{"oparlKey": "100", "name": "f",
                                      "sid": 1, "fileName": "f.pdf"}]},
            "stage_lock": None,
        }
        try:
            client = TestClient(api.app)
            r = client.post("/summarize", json={"session_id": "S2"})
        finally:
            api._sessions.pop("S2", None)
        assert r.status_code == 200
        assert captured["context"] is None


class TestStagedPrewarmPayloadParity:
    """search_and_summarize consumes the private prewarm key internally
    without leaking it into the returned payload (change:
    ask-parallel-recall, task 3.4)."""

    def test_monolith_consumes_prewarm_no_leak(self, monkeypatch):
        import json as _json
        import src.search.pgResultSummarizer as pc

        captured = {}

        def fake_stage(session, query, **kw):
            return {"query": query,
                    "top_files": [{"oparlKey": "100", "name": "f",
                                   "sid": 1, "fileName": "f.pdf",
                                   "downloadurl": None, "oparlId": None,
                                   "date": None, "distance": None,
                                   "match": {}}],
                    "matched_entities": [], "facets": {},
                    "applied_filters": [],
                    "_summary_prewarm": {"100": {"text": "t", "url": "u"}}}

        def fake_summarize(self, result, context=None):
            captured["context"] = context
            result["summary"] = "S."

        monkeypatch.setattr(tl, "search_and_build_timeline", fake_stage)
        monkeypatch.setattr(pc.ResultSummarizer, "summarize", fake_summarize)
        out = tl.search_and_summarize(object(), "q", summarize=True)
        assert captured["context"] == {"100": {"text": "t", "url": "u"}}
        assert "_summary_prewarm" not in out
        assert _json.dumps(out) and True
