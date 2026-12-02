"""Integration tests for the search API (src.apiServer).

Runs against the live database; /search uses the real embedding endpoint
(cheap), reranking is pass-through when unconfigured.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.search.apiServer import app

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def stub_decoder():
    """Deterministic stub for the SystemOne decision model (no network)."""
    import src.pgIntentRouter as ir

    class StubDecoder:
        def __init__(self):
            self.last_query = None

        def decode(self, query, cfg, gremium_vocab, *a, **k):
            self.last_query = query
            q = query.lower()
            scores = {i["name"]: 0.1 for i in cfg["intents"]}
            slots = {}
            if "ortschaftsrat" in q or "gemeinderat" in q:
                scores["ask_gremium_recent"] = 0.9
                for g in gremium_vocab or []:
                    if g in q:
                        slots["gremium"] = g
                        break
                if "gremium" not in slots and gremium_vocab:
                    slots["gremium"] = "ortschaftsrat"
            elif q.startswith("wann "):
                scores["ask_decision_date"] = 0.9
            else:
                scores["search_topic"] = 0.9
            return {"intent": max(scores, key=scores.get), "scores": scores,
                    "slots": slots, "error": None}

    stub = StubDecoder()
    original = ir.IntentRouter.decode

    def decode(self, query, engine=None, *a, **k):
        from src.db import get_engine
        from src.pgIntentRouter import build_slot_vocab

        gi = [i for i in self.cfg["intents"] if "gremium" in (i.get("slots") or {})][0]
        with get_engine(readonly=True).connect() as conn:
            vocab = build_slot_vocab(conn, gi, "gremium")
        return stub.decode(query, self.cfg, vocab)

    ir.IntentRouter.decode = decode
    yield stub
    ir.IntentRouter.decode = original


class TestHealthAndFacets:
    def test_health(self, client):
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_facets(self, client):
        r = client.get("/facets")
        assert r.status_code == 200
        body = r.json()
        assert "Beschlussvorlage" in body["paperType"]
        assert body["result"]
        assert body["organization"]


class TestSearch:
    def test_search_returns_stage1_contract(self, client):
        # change: progressive-frontend-rendering — /search is stage 1
        # (recall) only; timeline and graph follow via /timeline and /graph
        r = client.post("/search", json={"query": "Digitalstrategie der Stadt Karlsruhe", "top_k": 5})
        assert r.status_code == 200
        body = r.json()
        for key in ("query", "top_files", "matched_entities",
                    "facets", "applied_filters", "sessionId"):
            assert key in body, f"missing {key}"
        assert body["top_files"]
        assert "timeline" not in body
        assert "graph" not in body
        # change: rework-search-result-cards — additive topical flag
        assert isinstance(body.get("topical_summary"), bool)

    def test_search_topical_flag_varies_with_query(self, client):
        # a clearly topical query vs. one without a kg-topic hit
        r1 = client.post("/search", json={"query": "Öffentlichkeitsbeteiligung", "top_k": 3})
        r2 = client.post("/search", json={"query": "qwertyui xzz blorb", "top_k": 3})
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json().get("topical_summary") is True
        assert r2.json().get("topical_summary") is False

    def test_session_persists_query(self, client):
        # session was created
        r = client.post("/search", json={"query": "Digitalstrategie der Stadt Karlsruhe", "top_k": 3})
        session_id = r.json()["sessionId"]
        r2 = client.get(f"/sessions/{session_id}")
        assert r2.status_code == 200
        assert r2.json()["query"].startswith("Digitalstrategie")

    def test_search_invalid_filter_422(self, client):
        r = client.post("/search", json={"query": "x", "filters": [{"facet": "mood"}]})
        assert r.status_code == 422

    def test_search_filter_echoed(self, client):
        filters = [{"facet": "paperType", "op": "in", "values": ["Antrag"]}]
        r = client.post("/search", json={"query": "Digitalstrategie der Stadt Karlsruhe",
                                         "top_k": 3, "filters": filters})
        assert r.status_code == 200
        assert r.json()["applied_filters"] == filters


class TestSummarize:
    def test_summarize_after_search(self, client):
        r = client.post("/search", json={"query": "Digitalstrategie der Stadt Karlsruhe",
                                         "top_k": 3, "summarize": False})
        assert r.status_code == 200
        body = r.json()
        assert "summary" not in body  # async path: search returns without summary
        r2 = client.post("/summarize", json={"session_id": body["sessionId"]})
        assert r2.status_code == 200
        assert r2.json()["summary"]

    def test_summarize_unknown_session_404(self, client):
        r = client.post("/summarize", json={"session_id": "does-not-exist"})
        assert r.status_code == 404


class TestExpand:
    def test_expand_known_node(self, client):
        r = client.post("/expand", json={"node_id": "Paper_46236"})
        assert r.status_code == 200
        body = r.json()
        assert body["nodes"] and body["edges"]
        ids = {n["id"] for n in body["nodes"]}
        assert "Paper_46236" in ids
        for e in body["edges"]:
            assert e["source"] in ids and e["target"] in ids

    def test_expand_file_finds_papers(self, client):
        r = client.post("/expand", json={"node_id": "File_635289"})
        assert r.status_code == 200
        triples = {(e["source"], e["relation"], e["target"]) for e in r.json()["edges"]}
        assert ("Paper_46236", "auxiliaryFile", "File_635289") in triples

    def test_expand_unknown_node_404(self, client):
        r = client.post("/expand", json={"node_id": "Paper_999999999"})
        assert r.status_code == 404

    def test_expand_malformed_id_404(self, client):
        r = client.post("/expand", json={"node_id": "garbage"})
        assert r.status_code == 404


class TestAsk:
    def test_gremium_routed_query(self, client, stub_decoder):
        r = client.post("/ask", json={
            "query": "was wurde im letzten ortschaftsrat neureut beschlossen",
            "top_k": 5, "summarize": False,
        })
        assert r.status_code == 200
        body = r.json()
        assert body["intent"] == "ask_gremium_recent"
        assert body["slots"]["gremium"]
        assert any(f["facet"] == "organization" for f in body["applied_filters"])
        assert body["gremium"]["orgs"] == ["Ortschaftsrat Neureut"]
        assert body["gremium"]["meeting"] is not None
        # staged contract: no graph in the stage-1 response. change:
        # fix-gremium-session-docs-thread (task 8.1) — the gremium session
        # view is a NO-GRAPH view: no graph is built at all, the UI shows
        # topics + files only
        assert "graph" not in body
        for key in ("top_files", "sessionId", "fallback_notes"):
            assert key in body
        # per-task 8.4 the UI renders topics + files; the session has no
        # precomputed graph for the follow-up /graph request
        rsess = client.get(f"/sessions/{body['sessionId']}")
        assert rsess.status_code == 200

    def test_gremium_documentless_skipped(self, client, stub_decoder):
        # change: fix-gremium-session-docs-thread — held GR meeting rows may
        # be document-less placeholders (rows import before their documents);
        # resolution must scope to the most recent meeting WITH documents.
        # Expectation is DERIVED (the live store keeps filling placeholders —
        # the hardcoded 2026-11 "still empty" premise went stale on 2026-12-02).
        from src.pgIntentRouter import _has_documents
        from src.db import get_engine
        import sqlalchemy as _sa
        with get_engine(readonly=True).connect() as conn:
            sids = conn.execute(_sa.text(
                'SELECT m.sid FROM "Meeting" m '
                'JOIN "Meeting__organization__Organization" mo ON mo."srcSid"=m.sid '
                'JOIN "Organization" o ON o.sid=mo."tgtSid" '
                "WHERE o.name ILIKE '%gemeinderat%' AND m.\"start_date\" <= now() "
                'ORDER BY m."start_date" DESC LIMIT 6')).scalars().all()
            expected_sid = next(s for s in sids if _has_documents(conn, s))
        r = client.post("/ask", json={
            "query": "themen der letzten gemeinderatssitzung",
            "top_k": 5, "summarize": False,
        })
        assert r.status_code == 200
        body = r.json()
        assert body["gremium"]["meeting"] is not None
        assert body["gremium"]["meeting"]["sid"] == expected_sid, (
            "must scope to the latest document-bearing meeting, "
            "skipping document-less placeholders")
        notes = " ".join(body.get("fallback_notes") or [])
        assert body["top_files"], "documents for the scoped meeting exist"
        if "veröffentlicht" in notes:
            assert "Sitzung(en)" in notes or "veröffentlicht" in notes

    def test_decision_routed_query(self, client, stub_decoder):
        r = client.post("/ask", json={
            "query": "wann wurde der rückbau der herrenalber strasse beschlossen",
            "top_k": 5, "summarize": False,
        })
        assert r.status_code == 200
        body = r.json()
        assert body["intent"] == "ask_decision_date"
        assert body["answer_mode"] == "date"
        assert any(
            f["facet"] == "tag" and "Beschlüsse" in f["values"]
            for f in body["applied_filters"]
        )

    def test_fallback_intent_plain_search(self, client, stub_decoder):
        r = client.post("/ask", json={
            "query": "erzähl was zur theatersanierung",
            "top_k": 5, "summarize": False,
        })
        assert r.status_code == 200
        body = r.json()
        assert body["intent"] == "search_topic"
        assert body["applied_filters"] == []

    def test_session_id_reused(self, client, stub_decoder):
        r = client.post("/ask", json={
            "query": "erzähl was zur theatersanierung",
            "session_id": "my-ask-session", "summarize": False,
        })
        assert r.status_code == 200
        assert r.json()["sessionId"] == "my-ask-session"
        r2 = client.get("/sessions/my-ask-session")
        assert r2.status_code == 200
        assert r2.json()["intent"] == "search_topic"

    def test_empty_query_422(self, client, stub_decoder):
        r = client.post("/ask", json={"query": ""})
        assert r.status_code == 422



    def test_unreachable_decision_model_degrades_to_search(self, client, monkeypatch):
        import src.pgIntentRouter as ir

        monkeypatch.setattr(
            ir.IntentRouter, "decode",
            lambda self, query, engine=None, *a, **k: {
                "intent": "search_topic", "scores": {}, "slots": {},
                "error": "decision model unreachable: connection refused",
            },
        )
        r = client.post("/ask", json={
            "query": "was wurde im letzten gemeinderat beschlossen",
            "top_k": 3, "summarize": False,
        })
        assert r.status_code == 200
        body = r.json()
        assert body["intent"] == "search_topic"
        assert body["applied_filters"] == []
        assert any("unreachable" in n for n in body["fallback_notes"])


class TestQuerySanitation:
    """change: sanitize-queries-and-initial-response — /search and /ask
    reject invalid queries with 400 + German message; valid queries pass."""

    @pytest.mark.parametrize("bad", [
        "<script>alert(1)</script>",
        "Frage\x00mit Steuerzeichen",
        "A" * 251,
        "   ",
        "emoji 😄 query",
    ])
    def test_search_rejects_invalid_query(self, client, bad):
        r = client.post("/search", json={"query": bad})
        assert r.status_code == 400
        detail = r.json()["detail"]
        assert any(w in detail for w in ("unzulässige", "zu lang", "leer"))

    def test_ask_rejects_invalid_query(self, client):
        r = client.post("/ask", json={"query": "<script>x</script>"})
        assert r.status_code == 400
        assert "unzulässige" in r.json()["detail"]

    def test_boundary_lengths(self, client):
        assert client.post("/search", json={"query": "A" * 250}).status_code == 200
        assert client.post("/search", json={"query": "A" * 251}).status_code == 400

    def test_german_letters_numbers_punctuation_accepted(self, client):
        # & is deliberately blocked (allow-list, sanitize change) — it stays
        # out of the accepted-punctuation example
        q = "Digitalisierung beim Gemeinderat 2024 (Beschlüsse): Haushalt, §42 Fußnoten!"
        assert client.post("/search", json={"query": q}).status_code == 200

    def test_quoted_phrase_accepted(self, client):
        """change: quoted-phrase-search — a balanced quoted phrase passes
        sanitation and runs the pipeline (recall over the live corpus)."""
        r = client.post("/search", json={"query": 'suche "die Anstoß"', "top_k": 3})
        assert r.status_code == 200

    def test_quoted_phrase_malformed_rejected(self, client):
        r = client.post("/search", json={"query": 'suche "die Anstoß'})
        assert r.status_code == 400
        assert "nicht geschlossenes" in r.json()["detail"]

    def test_other_quote_characters_stay_rejected(self, client):
        r = client.post("/search", json={"query": "suche 'die Anstoß'"})
        assert r.status_code == 400
        assert "unzulässige" in r.json()["detail"]


class TestDebugTrace:
    """api-debug-logging (change: api-debug-logging): with
    ``RISKI_API_TRACE=1`` one /search request produces correlated entries —
    http_request → api_query → recall → http_response — sharing one req id."""

    def test_search_request_flow_traced(self, client, monkeypatch):
        import json

        from src.search import apiTrace
        monkeypatch.setenv("RISKI_API_TRACE", "1")
        apiTrace._reset()
        try:
            r = client.post("/search",
                            json={"query": "Digitalstrategie der Stadt Karlsruhe",
                                  "top_k": 3, "summarize": False})
            assert r.status_code == 200
            body = r.json()
            with open(apiTrace.log_file_path(), encoding="utf-8") as f:
                entries = [json.loads(ln) for ln in f if ln.strip()]
            resp = [e for e in entries
                    if e["event"] == "api_response"
                    and e.get("session_id") == body.get("sessionId")]
            assert resp, "api_response entry for the /search call"
            req = resp[0]["req"]
            assert req
            assert resp[0]["endpoint"] == "search"
            assert resp[0]["result_count"] == len(body.get("top_files") or [])
            events = {e["event"] for e in entries if e.get("req") == req}
            assert {"http_request", "api_query", "recall",
                    "http_response"} <= events
            api_q = [e for e in entries
                     if e["event"] == "api_query" and e.get("req") == req][0]
            assert api_q["query"].startswith("Digitalstrategie")
        finally:
            apiTrace._reset()
