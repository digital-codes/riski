"""Integration tests for POST /feedback (change: ai-act-feedback-ui).

Exercises the FastAPI route with FastAPI's TestClient. No database is
touched (the endpoint never opens a session); the feedback log is
redirected to a per-test temp file via RISKI_FEEDBACK_LOG. Sealed tokens
are produced/consumed in-process — seal_state/open_state share the same
module-level SERVER_SECRET, so no STATE_TOKEN_SECRET is required.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from fastapi.testclient import TestClient  # noqa: E402

from src.kg.kgFollowups import seal_state  # noqa: E402
from src.search import apiServer  # noqa: E402
from src.search import feedbackLog  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("RISKI_FEEDBACK_LOG", str(tmp_path / "feedback.json"))
    with TestClient(apiServer.app) as c:
        yield c


def _entries(tmp_path):
    path = tmp_path / "feedback.json"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class TestFeedbackEndpoint:
    def test_valid_seal_logged_with_history(self, client, tmp_path):
        token = seal_state(
            {"q0": "wohnen in karlsruhe", "top_docs": ["f1"],
             "thread": {"turn_count": 2, "chain": ["wohnen", "und die kosten?"]}},
            "sid-1")
        r = client.post("/feedback", json={
            "verdict": "good", "privacy": True,
            "summary": "Zusammenfassung: Der Gemeinderat beschloss …",
            "state": token, "session_id": "sid-1",
        })
        assert r.status_code == 200
        assert r.json() == {"ok": True}
        entries = _entries(tmp_path)
        assert len(entries) == 1
        e = entries[0]
        assert e["verdict"] == "good"
        assert e["privacy"] is True
        assert e["summary"] == "Zusammenfassung: Der Gemeinderat beschloss …"
        assert e["session_id"] == "sid-1"
        assert "T" in e["ts"]  # ISO-8601 timestamp
        assert e["thread"]["q0"] == "wohnen in karlsruhe"
        assert e["thread"]["thread"]["turn_count"] == 2

    def test_summary_structured_payloads_accepted(self, client, tmp_path):
        # the frontend sends the summary verbatim as received: string,
        # list or object shapes all log unchanged (change 6.7)
        for payload in (["Absatz 1", "Absatz 2"], {"de": "Text"}, None):
            r = client.post("/feedback", json={"verdict": "bad", "privacy": False,
                                               "summary": payload})
            assert r.status_code == 200
        entries = _entries(tmp_path)
        assert [e["summary"] for e in entries] == [
            ["Absatz 1", "Absatz 2"], {"de": "Text"}, None]

    def test_broken_seal_logged_with_null_thread(self, client, tmp_path):
        token = seal_state({"q0": "x"}, "sid-A")
        r = client.post("/feedback", json={
            "verdict": "bad", "privacy": False,
            "state": token, "session_id": "sid-B",  # foreign session
        })
        assert r.status_code == 200
        assert _entries(tmp_path)[0]["thread"] is None
        assert _entries(tmp_path)[0]["verdict"] == "bad"

    def test_malformed_token_logged_with_null_thread(self, client, tmp_path):
        r = client.post("/feedback", json={
            "verdict": "good", "privacy": False,
            "state": "v1.garbage", "session_id": "sid-1",
        })
        assert r.status_code == 200
        assert _entries(tmp_path)[0]["thread"] is None

    def test_missing_state_still_logged(self, client, tmp_path):
        r = client.post("/feedback", json={"verdict": "bad", "privacy": False})
        assert r.status_code == 200
        e = _entries(tmp_path)[0]
        assert e["thread"] is None
        assert e["session_id"] == ""

    def test_unknown_verdict_rejected_422(self, client, tmp_path):
        r = client.post("/feedback", json={"verdict": "meh", "privacy": False})
        assert r.status_code == 422
        assert _entries(tmp_path) == []  # nothing appended

    def test_entries_survive_across_calls(self, client, tmp_path):
        for v in ("good", "bad"):
            client.post("/feedback", json={"verdict": v, "privacy": False})
        entries = _entries(tmp_path)
        assert [e["verdict"] for e in entries] == ["good", "bad"]
