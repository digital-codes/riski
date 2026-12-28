"""Integration tests for the staged search contract (change:
progressive-frontend-rendering).

Runs against the live database: /search runs the recall stage, /timeline
and /graph serve stages 2 and 3 for the session."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.search.apiServer import app

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def session_id(client):
    r = client.post("/search", json={
        "query": "Digitalstrategie der Stadt Karlsruhe", "top_k": 5,
        "summarize": False,
    })
    assert r.status_code == 200
    return r.json()["sessionId"]


class TestStagedFlow:
    def test_graph_before_timeline_out_of_order(self, client, session_id):
        """Requesting the graph first must compute stage 2 on the way; a
        subsequent /timeline call returns the same session's timeline."""
        rg = client.post("/graph", json={"session_id": session_id})
        assert rg.status_code == 200
        graph_body = rg.json()
        assert graph_body["graph"]["nodes"]
        assert graph_body["graph"]["edges"]
        assert "geo_available" in graph_body

        rt = client.post("/timeline", json={"session_id": session_id})
        assert rt.status_code == 200
        assert isinstance(rt.json()["timeline"], list)

    def test_timeline_endpoint(self, client, session_id):
        rt = client.post("/timeline", json={"session_id": session_id})
        assert rt.status_code == 200
        body = rt.json()
        assert isinstance(body["timeline"], list)

    def test_unknown_session_404(self, client):
        assert client.post("/timeline", json={"session_id": "nope"}).status_code == 404
        assert client.post("/graph", json={"session_id": "nope"}).status_code == 404

    def test_full_staged_flow_matches_monolith(self, client, session_id):
        """search → timeline → graph → summarize → geo: the staged
        pipeline produces the same graph/timeline as the composed
        monolith, and /summarize + /geo work off the staged payload."""
        from src.search.pgTimeline import get_db_session, search_and_build_timeline

        rs = client.post("/search", json={
            "query": "Digitalstrategie der Stadt Karlsruhe", "top_k": 5,
            "summarize": False,
        })
        sid = rs.json()["sessionId"]
        assert "graph" not in rs.json() and "timeline" not in rs.json()

        rt = client.post("/timeline", json={"session_id": sid})
        assert rt.status_code == 200
        timeline = rt.json()["timeline"]

        # change: disable-organisation-expansion — the default /graph scope
        # is "documents" (top_k-seeded traversal); the monolithic payload
        # keeps the FULL graph, so parity is asserted against scope=full
        rg = client.post("/graph", json={"session_id": sid, "scope": "full"})
        assert rg.status_code == 200
        graph = rg.json()["graph"]
        assert "expandable_types" in rg.json()  # backend-owned expandability
        geo_available = rg.json()["geo_available"]

        rd = client.post("/graph", json={"session_id": sid, "scope": "documents"})
        assert rd.status_code == 200
        assert rd.json()["scope"] == "documents"
        doc_graph = rd.json()["graph"]
        # the full scope carries no organisations (hub prevention)…
        assert not any(n["type"] == "Organization" for n in graph["nodes"])
        # …while the documents scope keeps them as leaves (they belong to
        # the top_k documents; no hub at that scale)
        assert any(n["type"] == "Organization" for n in doc_graph["nodes"])
        # the documents scope is the far smaller seed-free traversal
        assert len(doc_graph["nodes"]) < len(graph["nodes"])
        # seed files are present in both scopes
        seed_ids = {n["id"] for n in graph["nodes"]
                    if n["type"] == "File" and n.get("attrs", {}).get("match")}
        assert seed_ids <= {n["id"] for n in doc_graph["nodes"]}

        rsum = client.post("/summarize", json={"session_id": sid})
        assert rsum.status_code == 200

        rgeo = client.get(f"/geo/{sid}")
        assert rgeo.status_code == 200
        assert "features" in rgeo.json()

        # parity with the monolithic composition on the same query
        session = get_db_session()
        try:
            mono = search_and_build_timeline(
                session, "Digitalstrategie der Stadt Karlsruhe", top_k=5,
            )
        finally:
            session.close()

        def normalize(obj):
            """JSON round-trip equivalence: datetimes serialize to ISO
            strings in API responses."""
            import datetime as dt

            if isinstance(obj, (dt.datetime, dt.date)):
                return obj.isoformat()
            if isinstance(obj, list):
                return [normalize(x) for x in obj]
            if isinstance(obj, dict):
                return {k: normalize(v) for k, v in obj.items()}
            return obj

        assert [f["oparlKey"] for f in mono["top_files"]] == [
            f["oparlKey"] for f in rs.json()["top_files"]]
        assert normalize(mono["timeline"]) == timeline
        assert {n["id"] for n in mono["graph"]["nodes"]} == {
            n["id"] for n in graph["nodes"]}
        assert {(e["source"], e["relation"], e["target"])
                for e in mono["graph"]["edges"]} == {
            (e["source"], e["relation"], e["target"])
            for e in graph["edges"]}
        assert mono["geo_available"] == geo_available


class TestTimelineFileScope:
    """change: timeline-files-match-summary — the timeline's file events
    match the summary pane's document set (staged-results delta), in both
    request orders, with context events untouched."""

    @pytest.fixture(scope="class")
    def scope_ids(self, client):
        ids = []
        for _ in range(2):
            r = client.post("/search", json={
                "query": "Digitalstrategie der Stadt Karlsruhe", "top_k": 10,
                "summarize": False})
            assert r.status_code == 200
            ids.append(r.json()["sessionId"])
        return ids

    @staticmethod
    def _file_events(client, sid):
        rt = client.post("/timeline", json={"session_id": sid})
        assert rt.status_code == 200
        events = [e for g in rt.json()["timeline"] for e in g["events"]]
        return events

    @staticmethod
    def _summary_keys(client, sid):
        rs = client.post("/summarize", json={"session_id": sid})
        assert rs.status_code == 200
        return {f["oparlKey"] for f in rs.json()["files"] or []}

    def test_timeline_first_no_leaks_then_summary_matches(self, client,
                                                          scope_ids):
        sid = scope_ids[0]
        events = self._file_events(client, sid)
        summary_keys = self._summary_keys(client, sid)
        file_keys = {e["oparlKey"] for e in events
                     if e["type"] in ("File", "AuxFile")}
        # no timeline file event outside the summary pane's document set
        assert file_keys <= summary_keys
        # the stage performed the canonical expansion (task 1.1): the
        # summarizer skipped its own — flag set before it ran
        ctx_count = sum(1 for e in events if e["type"] == "Meeting")
        assert ctx_count > 0          # context events survive

    def test_summary_first_converges_to_same_set(self, client, scope_ids):
        sid = scope_ids[1]
        summary_keys = self._summary_keys(client, sid)
        events = self._file_events(client, sid)
        file_keys = {e["oparlKey"] for e in events
                     if e["type"] in ("File", "AuxFile")}
        assert file_keys <= summary_keys
        # /summarize-first must converge to the identical document set
        first_ids = scope_ids[0]
        rt = client.post("/timeline", json={"session_id": first_ids})
        events_a = [e for g in rt.json()["timeline"] for e in g["events"]]
        keys_a = {e["oparlKey"] for e in events_a
                  if e["type"] in ("File", "AuxFile")}
        assert keys_a == file_keys

    def test_context_events_unchanged_across_scopes(self, client,
                                                    scope_ids):
        counts = []
        for sid in scope_ids:
            events = self._file_events(client, sid)
            counts.append(sum(1 for e in events if e["type"] == "Meeting"))
        assert counts[0] == counts[1]   # context independent of the order

    def test_monolith_matches_gate(self, client):
        from src.search.pgTimeline import (
            get_db_session, search_and_build_timeline)

        session = get_db_session()
        try:
            res = search_and_build_timeline(
                session, "Digitalstrategie der Stadt Karlsruhe", top_k=10)
        finally:
            session.close()
        top = {f.get("oparlKey") for f in res["top_files"]}
        for group in res["timeline"]:
            for e in group["events"]:
                if e["type"] in ("File", "AuxFile"):
                    assert e.get("oparlKey") in top

    def test_meeting_context_recovered_via_direct_carrier(self, client):
        """A file anchored ONLY via File__meeting__Meeting (design D4 gap:
        9,658 such files) gets its meeting context; its file event stays
        gated to the answer set."""
        import sqlalchemy as sa

        from src.search.pgTimeline import get_db_session, timeline_stage

        session = get_db_session()
        try:
            conn = session.get_bind().connect()
            row = conn.execute(sa.text("""
                SELECT f.sid, f."oparlKey", f.name, f.date FROM "File" f
                WHERE EXISTS (SELECT 1 FROM "File__meeting__Meeting" fm
                              WHERE fm."srcSid" = f.sid)
                  AND NOT EXISTS (SELECT 1 FROM "Paper__auxiliaryFile__File" pa
                                  WHERE pa."tgtSid" = f.sid)
                  AND NOT EXISTS (SELECT 1 FROM "AgendaItem__auxiliaryFile__File" af
                                  WHERE af."tgtSid" = f.sid)
                  AND f.name IS NOT NULL LIMIT 1""")).first()
            if row is None:
                pytest.skip("no file_meeting-anchored file in live data")
            conn.close()
            stage1 = {"query": row[2] or "sitzung",
                      "top_files": [{"sid": row[0], "oparlKey": row[1],
                                     "name": row[2], "fileName": None,
                                     "downloadurl": None, "oparlId": None,
                                     "date": row[3], "distance": None,
                                     "match": {}}],
                      "matched_entities": []}
            sess = {"result": {"query": stage1["query"],
                               "top_files": list(stage1["top_files"]),
                               "matched_entities": []}}
            stage2 = timeline_stage(session, stage1, sess)
            events = stage2["timeline_events"]
            assert any(e["type"] == "Meeting" for e in events)
            assert not any(e["type"] in ("File", "AuxFile")
                           and e.get("oparlKey") != row[1]
                           for e in events)
        finally:
            session.close()


class TestTraversalDedup:
    """change: timeline-files-match-summary — the traversal dedups objects
    by sid: a paper shared by two pane files (one (paper, file) junction
    row each) must yield ONE object/event, not one per file (user report:
    paper vo/33952 rendered twice)."""

    def test_paper_shared_by_two_pane_files_appends_once(self):
        import sqlalchemy as sa

        from src.search.pgTimeline import (
            find_related_objects, get_db_session)

        session = get_db_session()
        try:
            conn = session.get_bind().connect()
            one_paper = conn.execute(sa.text("""
                SELECT pf."srcSid" FROM "Paper__auxiliaryFile__File" pf
                GROUP BY pf."srcSid" HAVING count(*) >= 2 LIMIT 1""")).scalar()
            if one_paper is None:
                pytest.skip("no paper with two auxiliary files in live data")
            rows = conn.execute(sa.text("""
                SELECT f.sid, f."oparlKey",
                       (SELECT p."oparlKey" FROM "Paper" p WHERE p.sid = :pid)
                FROM "Paper__auxiliaryFile__File" pf
                JOIN "File" f ON f.sid = pf."tgtSid"
                WHERE pf."srcSid" = :pid
                ORDER BY f.sid LIMIT 2"""), {"pid": one_paper}).fetchall()
            conn.close()
            if len(rows) < 2:
                pytest.skip("no two auxiliary files of one paper in live data")
            file_sids = {r[1]: r[0] for r in rows}
            ro = find_related_objects(session, file_sids)
            paper_sids = [p["sid"] for p in ro["Paper"]]
            assert len(paper_sids) == len(set(paper_sids)), (
                "paper objects duplicated across pane files")
        finally:
            session.close()
