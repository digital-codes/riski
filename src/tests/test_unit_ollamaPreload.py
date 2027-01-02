"""Unit tests for src.remote.ollamaPreload (change: restart-api-preload-
ollama-embed).  Hermetic: every HTTP touch is mocked by replacing the
helper's ``requests`` namespace — no ollama server, no network.  The mock
carries the REAL requests exception classes so the helper's except clauses
behave identically to production."""

from __future__ import annotations

import sys
import types

import pytest
import requests as real_requests

import src.remote.ollamaPreload as preload

pytestmark = pytest.mark.unit


# --------------------------------------------------------------- fixtures

@pytest.fixture()
def knobs(monkeypatch):
    """Config-anchored knobs pinned for hermetic runs (the real flag/setting
    chain is covered in test_unit_instanceConfig)."""
    state = {"enabled": True, "timeout": 45.0, "keep_alive": "-1"}
    monkeypatch.setattr(preload, "knob_preload_enabled",
                        lambda: state["enabled"])
    monkeypatch.setattr(preload, "knob_load_timeout",
                        lambda: state["timeout"])
    monkeypatch.setattr(preload, "knob_keep_alive",
                        lambda: state["keep_alive"])
    return state


def _fake_requests(monkeypatch, get=None, post=None):
    """Replace preload.requests with a recording fake.  Routes not provided
    raise ConnectionError — a test asserting a call must route it."""
    calls: list[tuple[str, str, dict]] = []

    def fake_get(url, **kw):
        calls.append(("GET", url, dict(kw)))
        if get is None:
            raise real_requests.ConnectionError("GET not expected here")
        return get(url)

    def fake_post(url, **kw):
        calls.append(("POST", url, dict(kw)))
        if post is None:
            raise real_requests.ConnectionError("POST not expected here")
        return post(url, **kw)

    monkeypatch.setattr(preload, "requests", types.SimpleNamespace(
        get=fake_get, post=fake_post,
        HTTPError=real_requests.HTTPError,
        RequestException=real_requests.RequestException))
    return calls


class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no json body")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise real_requests.HTTPError(
                f"HTTP {self.status_code}", response=self)


def _version_ok(_url):
    return FakeResp(200, {"version": "0.x"})


def _ps_models(models):
    return lambda _url: FakeResp(200, {"models": models})


def _embed_ok(_url, **_kw):
    return FakeResp(200, {"embeddings": [[0.0]]})


ODAY = "2047-01-02T00:00:00+01:00"

LOCAL_OLLAMA = "http://localhost:11434"
LOCAL_OLLAMA_EMB = f"{LOCAL_OLLAMA}/v1/embeddings"


# ------------------------------------------------- pure helpers (gates)

class TestOriginGate:
    """Design decision 2: local gate FIRST (pure parsing, zero I/O)."""

    def test_origin_accepts_base_and_full_endpoint_shapes(self):
        assert preload._origin("http://localhost:11434/v1") == LOCAL_OLLAMA
        assert preload._origin(LOCAL_OLLAMA_EMB) == LOCAL_OLLAMA
        assert preload._origin("http://127.0.0.1:11434/v1") == \
            "http://127.0.0.1:11434"

    def test_non_local_origins_are_rejected(self):
        assert preload._origin(
            "https://api.deepinfra.com/v1/openai/embeddings") is None
        assert preload._origin("http://192.168.5.10:11434/v1") is None
        assert preload._origin("http://10.0.0.2:11434/v1/embeddings") is None

    def test_unparseable_urls_are_rejected(self):
        assert preload._origin("") is None
        assert preload._origin("bogus") is None

    def test_local_host_forms(self):
        for host in ("localhost", "127.0.0.1", "127.9.1.7", "::1"):
            assert preload._local_host(host)
        for host in ("10.0.0.2", "example.com", "fe80::1", ""):
            assert not preload._local_host(host)


class TestModelMatching:
    def test_latest_normalisation_and_prefix(self):
        assert preload._same_model("bge-m3:latest", "bge-m3")
        assert preload._same_model("bge-m3", "bge-m3:latest")
        assert preload._same_model("bge-m3", "BGE-M3")
        assert preload._same_model("bge-m3:latest", "bge-m3:latest")
        assert not preload._same_model("bge-m3:latest", "bge-m4")

    def test_empty_entries_never_match(self):
        assert not preload._same_model("", "bge-m3")
        assert not preload._same_model(None, "bge-m3")


class TestKeepAliveWireForm:
    """Design decision 4 (live finding): numeric knob strings must travel
    as JSON numbers — a string "-1" is refused by ollama's duration parser
    ("missing unit"), while duration strings pass verbatim."""

    @pytest.mark.parametrize("raw,wire", [
        ("-1", -1),
        ("0", 0),
        ("60", 60),
        ("5m", "5m"),
        ("24h", "24h"),
        ("", ""),
    ])
    def test_wire_conversion(self, raw, wire):
        result = preload._keep_alive_value(raw)
        assert result == wire
        assert isinstance(result, type(wire))


# ------------------------------------------------------- warmup decisions

class TestWarmupDecisions:
    def test_kill_switch_disables_without_http(self, knobs, monkeypatch,
                                               capsys):
        knobs["enabled"] = False
        calls = _fake_requests(monkeypatch)
        result = preload.ensure_embedding_loaded()
        assert result["outcome"] == "disabled"
        assert "disabled" in result["line"]
        assert calls == []
        assert capsys.readouterr().out.count("\n") == 1

    def test_remote_ollama_skipped_with_zero_http(self, knobs, monkeypatch,
                                                  capsys):
        calls = _fake_requests(monkeypatch)
        result = preload.ensure_embedding_loaded(
            base_url="http://192.168.5.10:11434/v1/embeddings",
            model="bge-m3:latest")
        assert result["outcome"] == "skipped-not-local"
        assert "192.168.5.10" in result["line"]
        assert calls == []          # no probe, no residency check, no load
        assert capsys.readouterr().out.count("\n") == 1

    def test_cloud_endpoint_skipped_without_any_request(self, knobs,
                                                        monkeypatch):
        calls = _fake_requests(monkeypatch)
        result = preload.ensure_embedding_loaded(
            base_url="https://api.deepinfra.com/v1/openai/embeddings",
            model="BAAI/bge-m3")
        assert result["outcome"] == "skipped-not-local"
        assert calls == []

    def test_local_non_ollama_skipped_after_probe(self, knobs, monkeypatch):
        calls = _fake_requests(
            monkeypatch,
            get=lambda url: FakeResp(404, text="llamacpp says no"))
        result = preload.ensure_embedding_loaded(
            base_url="http://localhost:8085/v1", model="bge-m3-Q4_K_M")
        assert result["outcome"] == "skipped-not-ollama"
        assert [c[0] for c in calls] == ["GET"]
        assert calls[0][1] == "http://localhost:8085/api/version"
        assert not any(c[0] == "POST" for c in calls)

    def test_config_degrades_to_anchor_skip(self, knobs, monkeypatch,
                                            capsys):
        """No private.py + no env -> src.remote falls back to the template
        anchor (localhost legacy service): the warmup prints the honest
        skip line from the resolved constants, never a wrong-server load."""
        calls = _fake_requests(
            monkeypatch,
            get=lambda url: FakeResp(404, text="no ollama here"))
        fake_remote = types.SimpleNamespace(
            EMBED_BASE_URL="http://localhost:8085/v1",
            EMBED_MODEL="bge-m3-Q4_K_M")
        monkeypatch.setitem(sys.modules, "src.remote", fake_remote)
        result = preload.ensure_embedding_loaded()
        assert result["outcome"] == "skipped-not-ollama"
        assert "not ollama" in result["line"]
        assert calls[0][1] == "http://localhost:8085/api/version"

    def test_resident_model_skips_the_load(self, knobs, monkeypatch, capsys):
        calls = _fake_requests(
            monkeypatch,
            get=lambda url: (_version_ok(url) if url.endswith("/api/version")
                             else _ps_models([{"name": "bge-m3:latest",
                                               "expires_at": ODAY}])(url)))
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3:latest")
        assert result["outcome"] == "resident"
        assert ODAY in result["line"]
        assert not any(c[0] == "POST" for c in calls)
        assert capsys.readouterr().out.count("\n") == 1

    def test_bare_model_name_matches_listed_latest(self, knobs, monkeypatch):
        _fake_requests(
            monkeypatch,
            get=lambda url: (_version_ok(url) if url.endswith("/api/version")
                             else _ps_models([{"name": "bge-m3:latest"}])(url)))
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3")
        assert result["outcome"] == "resident"

    def test_ps_listing_unavailable_falls_back_to_idempotent_load(
            self, knobs, monkeypatch):
        calls = _fake_requests(
            monkeypatch,
            get=lambda url: (_version_ok(url) if url.endswith("/api/version")
                             else FakeResp(501, text="no ps")),
            post=_embed_ok)
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3:latest")
        assert result["outcome"] == "loaded"
        post_calls = [c for c in calls if c[0] == "POST"]
        assert len(post_calls) == 1
        assert post_calls[0][1] == "http://localhost:11434/api/embed"

    @pytest.mark.parametrize("lease,wire", [("-1", -1), ("5m", "5m")])
    def test_cold_model_load_carries_model_input_and_lease(
            self, knobs, monkeypatch, lease, wire):
        knobs["keep_alive"] = lease
        seen: dict = {}

        def post_recorder(url, **kw):
            seen.update(json=kw.get("json"), timeout=kw.get("timeout"))
            return _embed_ok(url, **kw)

        _fake_requests(
            monkeypatch,
            get=lambda url: (_version_ok(url) if url.endswith("/api/version")
                             else _ps_models([])(url)),
            post=post_recorder)
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3:latest")
        assert result["outcome"] == "loaded"
        assert seen["json"] == {"model": "bge-m3:latest",
                                "input": "prewarm",
                                "keep_alive": wire}
        assert isinstance(seen["json"]["keep_alive"], type(wire))
        assert seen["timeout"] == knobs["timeout"] == 45.0

    def test_load_timeout_uses_the_knob_budget(self, knobs, monkeypatch):
        def post_recorder(url, **kw):
            assert kw.get("timeout") == 45.0
            return _embed_ok(url, **kw)

        _fake_requests(
            monkeypatch,
            get=lambda url: (_version_ok(url) if url.endswith("/api/version")
                             else _ps_models([])(url)),
            post=post_recorder)
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3:latest")
        assert result["outcome"] == "loaded"

    def test_model_missing_load_fails_named_and_exits_clean(
            self, knobs, monkeypatch, capsys):
        calls = _fake_requests(
            monkeypatch,
            get=lambda url: (_version_ok(url) if url.endswith("/api/version")
                             else _ps_models([])(url)),
            post=lambda url, **kw: FakeResp(
                404, text='{"error": "model bge-m3:latest not found"}'))
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3:latest")
        assert result["outcome"] == "warn-load"
        line = result["line"]
        assert "HTTP 404" in line
        assert "ollama pull" in line
        assert capsys.readouterr().out.count("\n") == 1

    def test_unreachable_server_warns_and_skips_the_load(
            self, knobs, monkeypatch):
        def raise_timeout(url):
            raise real_requests.Timeout("probe budget")

        calls = _fake_requests(monkeypatch, get=raise_timeout)
        result = preload.ensure_embedding_loaded(
            base_url=LOCAL_OLLAMA_EMB, model="bge-m3:latest")
        assert result["outcome"] == "warn-unreachable"
        assert "unreachable" in result["line"]
        assert [c[0] for c in calls] == ["GET"]

    def test_cli_main_always_exits_zero_on_every_outcome(
            self, knobs, monkeypatch):
        outcomes = iter([{"outcome": "warn-load", "line": "w"},
                         {"outcome": "resident", "line": "r"},
                         {"outcome": "skipped-not-local", "line": "s"}])
        monkeypatch.setattr(preload, "ensure_embedding_loaded",
                            lambda: next(outcomes))
        for _ in range(3):
            assert preload.main() == 0
