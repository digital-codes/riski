"""Unit tests for src.remote – all HTTP mocked, no network access."""

import json
import types

import pytest
import requests

from src import remote


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _fast_retries(monkeypatch):
    monkeypatch.setenv("REMOTE_MAX_RETRIES", "3")
    monkeypatch.setenv("REMOTE_BASE_DELAY", "0")


@pytest.fixture(autouse=True)
def _llm_log_tmp(tmp_path, monkeypatch):
    """Every test writes its call-log entries into a private temp file."""
    monkeypatch.setenv("REMOTE_LLM_LOG", "1")
    monkeypatch.setenv("REMOTE_LLM_LOG_PATH", str(tmp_path / "llm_debug.log"))
    remote._reset_llm_log()
    yield
    remote._reset_llm_log()


def _read_log_entries(tmp_path):
    path = tmp_path / "llm_debug.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_post_retries_transient_failure(monkeypatch):
    calls = {"n": 0}

    def flaky_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.ConnectionError("boom")
        return _FakeResponse(200, {"ok": True})

    monkeypatch.setattr(remote.requests, "post", flaky_post)
    data = remote._post("embeddings", {})
    assert data == {"ok": True}
    assert calls["n"] == 2


def test_post_raises_after_exhausted_retries(monkeypatch):
    calls = {"n": 0}

    def always_fail(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        raise requests.ConnectionError("down")

    monkeypatch.setattr(remote.requests, "post", always_fail)
    with pytest.raises(RuntimeError):
        remote._post("embeddings", {})
    assert calls["n"] == 3  # REMOTE_MAX_RETRIES


def test_post_honours_retry_after(monkeypatch):
    sleeps = []

    monkeypatch.setattr(remote.time, "sleep", lambda s: sleeps.append(s))
    calls = {"n": 0}

    def rate_limited(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResponse(429, {}, headers={"Retry-After": "7"})
        return _FakeResponse(200, {"ok": True})

    monkeypatch.setattr(remote.requests, "post", rate_limited)
    data = remote._post("embeddings", {})
    assert data == {"ok": True}
    assert sleeps == [7.0]


def test_embed_raises_no_dummy_vector(monkeypatch):
    def fail(url, headers=None, json=None, timeout=None):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(remote.requests, "post", fail)
    with pytest.raises(RuntimeError):
        remote.embed("some text")


def test_chat_dummy_fallback_last_resort(monkeypatch):
    def fail(url, headers=None, json=None, timeout=None):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(remote.requests, "post", fail)
    result = remote.chat([{"role": "user", "content": "hi"}])
    assert result["content"] == "[dummy response]"


def test_chat_success(monkeypatch):
    def ok(url, headers=None, json=None, timeout=None):
        assert url.endswith("/chat/completions")
        return _FakeResponse(200, {
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        })

    monkeypatch.setattr(remote.requests, "post", ok)
    result = remote.chat([{"role": "user", "content": "hi"}])
    assert result == {
        "content": "hello",
        "prompt_tokens": 1,
        "completion_tokens": 2,
        "total_tokens": 3,
        "model": None,
        "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        "impact": None,
        "endpoint": remote.CHAT_BASE_URL,
        "prompt_id": None,
        "call_id": None,
    }


def test_chat_thinking_param(monkeypatch):
    captured = {}

    def ok(url, headers=None, json=None, timeout=None):
        captured.update(json or {})
        return _FakeResponse(200, {"choices": [{"message": {"content": "x"}}]})

    monkeypatch.setattr(remote.requests, "post", ok)
    remote.chat([{"role": "user", "content": "hi"}], thinking=True)
    assert captured.get("think") is True


def test_embed_success_normalised(monkeypatch):
    import math

    def ok(url, headers=None, json=None, timeout=None):
        assert url.endswith("/embeddings")
        return _FakeResponse(200, {"data": [{"embedding": [3.0, 4.0]}]})

    monkeypatch.setattr(remote.requests, "post", ok)
    vec = remote.embed("text")
    assert math.isclose(float(vec[0]), 0.6, rel_tol=1e-6)
    assert math.isclose(float(vec[1]), 0.8, rel_tol=1e-6)


def test_ocr_success(monkeypatch):
    def ok(url, headers=None, data=None, timeout=None):
        assert url == remote.OCR_URL
        return _FakeResponse(200, {"pages": [{"markdown": "# hi"}]})

    monkeypatch.setattr(remote.requests, "post", ok)
    result = remote.ocr(b"%PDF-fake")
    assert result["pages"][0]["markdown"] == "# hi"


def test_ocr_retries_on_429(monkeypatch):
    calls = {"n": 0}
    sleeps = []
    monkeypatch.setattr(remote.time, "sleep", lambda s: sleeps.append(s))

    def rate_limited(url, headers=None, data=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResponse(429, headers={"Retry-After": "0"})
        return _FakeResponse(200, {"pages": []})

    monkeypatch.setattr(remote.requests, "post", rate_limited)
    result = remote.ocr(b"%PDF-fake")
    assert result == {"pages": []}
    assert calls["n"] == 2


def test_ocr_gives_up_after_max_retries(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)

    def always_429(url, headers=None, data=None, timeout=None):
        calls["n"] += 1
        return _FakeResponse(429, headers={"Retry-After": "0"})

    monkeypatch.setattr(remote.requests, "post", always_429)
    with pytest.raises(requests.HTTPError):
        remote.ocr(b"%PDF-fake")
    assert calls["n"] == 8


def test_private_config_resolution(monkeypatch):
    fake = types.SimpleNamespace(EMB_URL="http://priv-embed", EMB_KEY="privkey")
    monkeypatch.setattr(remote, "_pr", fake)
    assert remote._get("EMB_URL", "EMBED_BASE_URL", "d") == "http://priv-embed"
    assert remote._get("EMB_KEY", "EMBED_API_KEY", "") == "privkey"
    # missing attribute falls back to env
    monkeypatch.setenv("EMBED_API_KEY", "envkey")
    assert remote._get("EMB_MISSING", "EMBED_API_KEY", "") == "envkey"


def test_env_over_default_when_no_private(monkeypatch):
    monkeypatch.setattr(remote, "_pr", None)
    monkeypatch.setenv("EMBED_API_KEY", "envkey")
    assert remote._get("EMB_KEY", "EMBED_API_KEY", "default") == "envkey"
    monkeypatch.delenv("EMBED_API_KEY")
    assert remote._get("EMB_KEY", "EMBED_API_KEY", "default") == "default"

pytestmark = pytest.mark.unit


class TestUrlComposition:
    def test_base_url_gets_path_appended(self, monkeypatch):
        captured = {}

        def ok(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            return _FakeResponse(200, {"data": [{"embedding": [1.0]}]})

        monkeypatch.setattr(remote, "EMBED_BASE_URL", "http://localhost:8085/v1")
        monkeypatch.setattr(remote.requests, "post", ok)
        remote._post("embeddings", {})
        assert captured["url"] == "http://localhost:8085/v1/embeddings"

    def test_full_endpoint_url_not_duplicated(self, monkeypatch):
        """private.py stores full URLs (e.g. .../openai/embeddings) — the
        path must not be appended a second time."""
        captured = {}

        def ok(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            return _FakeResponse(200, {"data": [{"embedding": [1.0]}]})

        monkeypatch.setattr(remote, "EMBED_BASE_URL", "https://api.deepinfra.com/v1/openai/embeddings")
        monkeypatch.setattr(remote.requests, "post", ok)
        remote._post("embeddings", {})
        assert captured["url"] == "https://api.deepinfra.com/v1/openai/embeddings"

    def test_chat_full_url_not_duplicated(self, monkeypatch):
        captured = {}

        def ok(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            return _FakeResponse(200, {"choices": [{"message": {"content": "x"}}]})

        monkeypatch.setattr(remote, "CHAT_BASE_URL", "https://api.example.com/v1/chat/completions")
        monkeypatch.setattr(remote.requests, "post", ok)
        remote.chat([{"role": "user", "content": "hi"}])
        assert captured["url"] == "https://api.example.com/v1/chat/completions"


class TestCoerceTemperature:
    def test_string_coerced(self):
        from src.remote import _coerce_temperature

        assert _coerce_temperature("0.2") == 0.2

    def test_float_passthrough(self):
        from src.remote import _coerce_temperature

        assert _coerce_temperature(0.1) == 0.1

    def test_garbage_falls_back_to_zero(self, caplog):
        from src.remote import _coerce_temperature

        assert _coerce_temperature("nonsense") == 0.0
        assert _coerce_temperature(None) == 0.0

    def test_chat_payload_coerces_string_temperature(self, monkeypatch):
        import src.remote as remote

        # hermetic: pin a NON-reasoning chat config (the private.py config
        # must not decide whether temperature lands in the payload)
        monkeypatch.setattr(remote, "CHAT_BASE_URL", "https://api.example.com/v1")
        monkeypatch.setattr(remote, "CHAT_MODEL", "chat-small")
        captured = {}
        monkeypatch.setattr(remote, "_post", lambda path, payload: captured.update(payload=payload) or remote._DUMMY_CHAT_RESPONSE)
        remote.chat([{"role": "user", "content": "x"}], temperature="0.4")
        assert captured["payload"]["temperature"] == 0.4
        assert isinstance(captured["payload"]["temperature"], float)


class TestChatCompat:
    def test_error_includes_response_body(self, monkeypatch):
        import requests as _rq

        import src.remote as remote

        class FakeResponse:
            status_code = 400
            text = '{"error":"\\"temperature\\" must be a float"}'
            headers = {}

            def raise_for_status(self):
                raise _rq.HTTPError("400", response=self)

        monkeypatch.setattr(remote.requests, "post", lambda *a, **k: FakeResponse())
        try:
            remote._post("chat/completions", {"model": "m", "messages": []})
            raised = False
        except RuntimeError as e:
            raised = True
            assert "must be a float" in str(e)  # endpoint error text surfaced
        assert raised

    def test_think_rejected_retries_without_it(self, monkeypatch):
        import requests as _rq

        import src.remote as remote

        payloads = []

        def flaky(path, payload):
            payloads.append(dict(payload))  # copy: chat pops "think" in place
            if "think" in payload:
                class FakeResponse:
                    status_code = 400
                    text = 'invalid field "think"'
                    headers = {}

                    def raise_for_status(self):
                        raise _rq.HTTPError("400", response=self)

                raise RuntimeError("400")

            return remote._DUMMY_CHAT_RESPONSE

        monkeypatch.setattr(remote, "_post", flaky)
        out = remote.chat([{"role": "user", "content": "x"}], thinking=True)
        assert len(payloads) == 2
        assert "think" in payloads[0] and "think" not in payloads[1]
        assert out["content"] == "[dummy response]"

    def test_temperature_never_string_in_payload(self, monkeypatch):
        import src.remote as remote

        # hermetic: non-reasoning chat config (private.py must not decide)
        monkeypatch.setattr(remote, "CHAT_BASE_URL", "https://api.example.com/v1")
        monkeypatch.setattr(remote, "CHAT_MODEL", "chat-small")
        captured = {}
        monkeypatch.setattr(remote, "_post", lambda path, payload: captured.update(p=payload) or remote._DUMMY_CHAT_RESPONSE)
        remote.chat([{"role": "user", "content": "x"}], temperature="0.3")
        assert isinstance(captured["p"]["temperature"], float)


class TestConfigAliases:
    def test_legacy_llm_names_resolved(self, monkeypatch):
        # a private.py using the older LLM_MDL/LLM_URL naming must work
        import types

        import src.remote as remote

        fake = types.SimpleNamespace(LLM_MDL="granite4.1:3b", LLM_URL="http://localhost:11434/v1/chat/completions")
        monkeypatch.setattr(remote, "_pr", fake)
        monkeypatch.delenv("CHAT_MODEL", raising=False)
        monkeypatch.delenv("CHAT_BASE_URL", raising=False)
        monkeypatch.delenv("LLM_MDL", raising=False)
        monkeypatch.delenv("LLM_URL", raising=False)
        assert remote._get_first([("SUMMARY_MDL", "CHAT_MODEL"), ("LLM_MDL", "LLM_MDL")], "d") == "granite4.1:3b"
        assert remote._get_first([("SUMMARY_URL", "CHAT_BASE_URL"), ("LLM_URL", "LLM_URL")], "d") == "http://localhost:11434/v1/chat/completions"

    def test_current_names_win_over_legacy(self, monkeypatch):
        import types

        import src.remote as remote

        fake = types.SimpleNamespace(SUMMARY_MDL="mistral-small-2603", LLM_MDL="granite4.1:3b")
        monkeypatch.setattr(remote, "_pr", fake)
        assert remote._get_first([("SUMMARY_MDL", "CHAT_MODEL"), ("LLM_MDL", "LLM_MDL")], "d") == "mistral-small-2603"


class TestCallIdentification:
    """Prompt-registry policy: prompt_id/call_id required on prompt-bearing
    calls, flagged as errors when missing, recorded in the call debug log
    (change: centralize-llm-instruction-prompts)."""

    def test_chat_with_ids_result_logged_and_echoed(self, monkeypatch, tmp_path):
        def ok(url, headers=None, json=None, timeout=None):
            return _FakeResponse(200, {"choices": [{"message": {"content": "hello"}}],
                                       "model": "m-1"})

        monkeypatch.setattr(remote.requests, "post", ok)
        result = remote.chat(
            [{"role": "system", "content": "instr"},
             {"role": "user", "content": "hi"}],
            model="explicit-model",
            prompt_id="teaser-summarize",
            call_id="someScript.f.1",
        )
        assert result["prompt_id"] == "teaser-summarize"
        assert result["call_id"] == "someScript.f.1"
        entries = _read_log_entries(tmp_path)
        assert len(entries) == 1
        e = entries[0]
        assert e["call_id"] == "someScript.f.1"
        assert e["prompt_id"] == "teaser-summarize"
        assert e["endpoint"] == remote.CHAT_BASE_URL
        assert e["model"] == "explicit-model"
        assert e["status"] == "ok"
        assert e["prompt"]["messages"] == [
            {"role": "system", "content": "instr"},
            {"role": "user", "content": "hi"},
        ]
        # full caller-facing result recorded
        assert e["result"]["content"] == "hello"
        assert e["result"]["prompt_id"] == "teaser-summarize"
        assert isinstance(e["duration_ms"], float)

    def test_chat_missing_ids_flagged_but_call_proceeds(self, monkeypatch, tmp_path, caplog):
        def ok(url, headers=None, json=None, timeout=None):
            return _FakeResponse(200, {"choices": [{"message": {"content": "hello"}}]})

        monkeypatch.setattr(remote.requests, "post", ok)
        with caplog.at_level("ERROR"):
            result = remote.chat([{"role": "user", "content": "hi"}])
        assert result["content"] == "hello"  # call unaffected in soft mode
        assert "missing prompt_id" in caplog.text
        entries = _read_log_entries(tmp_path)
        # flagged immediate entry + completion entry
        assert any(e.get("error") == "remote.chat: missing prompt_id, call_id" for e in entries)
        completion = [e for e in entries if e["status"] == "ok"]
        assert len(completion) == 1
        assert completion[0]["result"]["content"] == "hello"

    def test_chat_strict_mode_raises_without_http(self, monkeypatch, tmp_path):
        monkeypatch.setenv("REMOTE_PROMPT_ENFORCE", "strict")
        calls = {"n": 0}

        def post(url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            return _FakeResponse(200, {"choices": [{"message": {"content": "x"}}]})

        monkeypatch.setattr(remote.requests, "post", post)
        with pytest.raises(ValueError):
            remote.chat([{"role": "user", "content": "hi"}])
        assert calls["n"] == 0  # refused before the request is sent
        assert _read_log_entries(tmp_path) == []

    def test_post_with_ids_is_logged(self, monkeypatch, tmp_path):
        def ok(url, headers=None, json=None, timeout=None):
            return _FakeResponse(200, {"data": [{"embedding": [1.0]}]})

        monkeypatch.setattr(remote.requests, "post", ok)
        remote._post("chat/completions", {"model": "m", "messages": [{"role": "user", "content": "q"}]},
                     prompt_id="x-prompt", call_id="s.f.1")
        entries = _read_log_entries(tmp_path)
        assert len(entries) == 1
        e = entries[0]
        assert e["prompt_id"] == "x-prompt"
        assert e["call_id"] == "s.f.1"
        assert e["prompt"]["messages"][0]["content"] == "q"
        assert e["status"] == "ok"

    def test_post_without_ids_not_logged(self, monkeypatch, tmp_path):
        def ok(url, headers=None, json=None, timeout=None):
            return _FakeResponse(200, {"data": [{"embedding": [1.0]}]})

        monkeypatch.setattr(remote.requests, "post", ok)
        remote._post("embeddings", {"model": "m", "input": ["t"]})
        assert _read_log_entries(tmp_path) == []

    def test_log_opt_out_env(self, monkeypatch, tmp_path):
        monkeypatch.setenv("REMOTE_LLM_LOG", "0")

        def ok(url, headers=None, json=None, timeout=None):
            return _FakeResponse(200, {"choices": [{"message": {"content": "x"}}]})

        monkeypatch.setattr(remote.requests, "post", ok)
        result = remote.chat([{"role": "user", "content": "hi"}],
                             prompt_id="p", call_id="s.f.1")
        assert result["content"] == "x"  # call unaffected
        assert _read_log_entries(tmp_path) == []

    def test_log_write_failure_does_not_break_call(self, monkeypatch, tmp_path):
        # unwritable path (a directory instead of a file) → write fails once,
        # latch disables further logging, the CALL still succeeds
        monkeypatch.setenv("REMOTE_LLM_LOG_PATH", str(tmp_path / "log_dir"))

        def ok(url, headers=None, json=None, timeout=None):
            return _FakeResponse(200, {"choices": [{"message": {"content": "fine"}}]})

        monkeypatch.setattr(remote.requests, "post", ok)
        first = remote.chat([{"role": "user", "content": "hi"}], prompt_id="p", call_id="s.f.1")
        second = remote.chat([{"role": "user", "content": "hi"}], prompt_id="p", call_id="s.f.1")
        assert first["content"] == "fine" and second["content"] == "fine"
        assert (tmp_path / "log_dir" / "llm_debug.log").exists() is False

    def test_chat_error_status_logged(self, monkeypatch, tmp_path):
        def fail(url, headers=None, json=None, timeout=None):
            raise requests.ConnectionError("down")

        monkeypatch.setattr(remote.requests, "post", fail)
        result = remote.chat([{"role": "user", "content": "hi"}], prompt_id="p", call_id="s.f.1")
        assert result["content"] == "[dummy response]"
        entries = [e for e in _read_log_entries(tmp_path) if e["status"] == "error"
                   and e.get("result")]
        assert len(entries) == 1
        assert entries[0]["result"]["content"] == "[dummy response]"
        assert "down" in entries[0]["error"]


class TestMistralReasoningPrecautions:
    """mistral-5 reasoning-model precautions (ported from ../datencafe's
    relay, 2026-12-28): mistral-5* ids refuse an explicit temperature
    (HTTP 400, code 3051: "temperature is controlled by reasoning_effort")
    and answer content as an array of typed blocks."""

    MISTRAL_URL = "https://api.mistral.ai/v1/chat/completions"
    ERROR_3051 = (
        "Remote request to https://api.mistral.ai/v1/chat/completions failed "
        "after 3 attempts (400 Client Error: Bad Request) | response: "
        '{"object":"error","message":"temperature is controlled by '
        'reasoning_effort for this model; omit it or use 1.0.",'
        '"type":"invalid_request_invalid_args","code":"3051"}'
    )

    def test_known_mistral5_id_omits_temperature_upfront(self, monkeypatch):
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "REASONING_EFFORT", "")
        captured = {}

        def ok(path, payload):
            captured.update(payload)
            return {"choices": [{"message": {"content": "hello"}}]}

        monkeypatch.setattr(remote, "_post", ok)
        out = remote.chat(
            [{"role": "user", "content": "hi"}],
            model="mistral-5-small-2512", temperature=0.3,
        )
        assert "temperature" not in captured  # no guaranteed 3051 round-trip
        assert out["content"] == "hello"

    def test_non_reasoning_mistral_gets_3051_retry(self, monkeypatch):
        """Unknown reasoning id in a model chain: req1 carries temperature,
        the 3051 refusal triggers one bounded retry that stays
        temperature-free."""
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "REASONING_EFFORT", "")
        payloads = []

        def flaky(path, payload):
            payloads.append(dict(payload))
            if "temperature" in payload:
                raise RuntimeError(self.ERROR_3051)
            return {"choices": [{"message": {"content": "hello"}}]}

        monkeypatch.setattr(remote, "_post", flaky)
        out = remote.chat(
            [{"role": "user", "content": "hi"}],
            model="mistral-small-2603", temperature=0.3,
        )
        assert len(payloads) == 2
        assert payloads[0]["temperature"] == 0.3
        assert "temperature" not in payloads[1]
        assert out["content"] == "hello"

    def test_3051_retry_is_bounded(self, monkeypatch):
        # a NON-reasoning mistral id carries temperature (the refusal is
        # what the bounded retry handles); private.py's live model must
        # not change what this test exercises
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "CHAT_MODEL", "mistral-small-2603")
        monkeypatch.setattr(remote, "REASONING_EFFORT", "")
        calls = {"n": 0}

        def always_3051(path, payload):
            calls["n"] += 1
            raise RuntimeError(self.ERROR_3051)

        monkeypatch.setattr(remote, "_post", always_3051)
        out = remote.chat([{"role": "user", "content": "hi"}])
        assert calls["n"] == 2  # initial + one bounded retry, nothing more
        assert out["content"] == "[dummy response]"

    def test_temperature_kept_on_non_mistral_url(self, monkeypatch):
        """A mistral-5 id on another provider keeps temperature — the
        refusal is mistral-reasoning specific."""
        monkeypatch.setattr(remote, "CHAT_BASE_URL", "https://api.deepinfra.com/v1")
        monkeypatch.setattr(remote, "REASONING_EFFORT", "")
        captured = {}

        def ok(path, payload):
            captured.update(payload)
            return {"choices": [{"message": {"content": "hello"}}]}

        monkeypatch.setattr(remote, "_post", ok)
        remote.chat(
            [{"role": "user", "content": "hi"}],
            model="mistral-5-small-2512", temperature=0.3,
        )
        assert captured["temperature"] == 0.3

    def test_temperature_error_marker_matches_code_and_phrase(self):
        assert remote._is_temperature_controlled_error(RuntimeError(self.ERROR_3051))
        assert remote._is_temperature_controlled_error(
            RuntimeError('x "code":"3051" y'))
        assert remote._is_temperature_controlled_error(
            RuntimeError("temperature is controlled by reasoning_effort"))
        assert not remote._is_temperature_controlled_error(
            RuntimeError("Remote request down"))

    def test_reasoning_effort_forwarded_only_on_mistral_url(self, monkeypatch):
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "REASONING_EFFORT", "low")
        captured = {}

        def ok(path, payload):
            captured.update(payload)
            return {"choices": [{"message": {"content": "hello"}}]}

        monkeypatch.setattr(remote, "_post", ok)
        remote.chat([{"role": "user", "content": "hi"}], model="mistral-5-small-2512")
        assert captured.get("reasoning_effort") == "low"

    def test_reasoning_effort_out_of_enum_fails_safe(self, monkeypatch):
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "REASONING_EFFORT", "nonsense")
        captured = {}

        def ok(path, payload):
            captured.update(payload)
            return {"choices": [{"message": {"content": "hello"}}]}

        monkeypatch.setattr(remote, "_post", ok)
        remote.chat([{"role": "user", "content": "hi"}])
        assert "reasoning_effort" not in captured

    def test_reasoning_effort_omitted_on_non_mistral_url(self, monkeypatch):
        monkeypatch.setattr(remote, "CHAT_BASE_URL", "http://localhost:11434/v1")
        monkeypatch.setattr(remote, "REASONING_EFFORT", "high")
        captured = {}

        def ok(path, payload):
            captured.update(payload)
            return {"choices": [{"message": {"content": "hello"}}]}

        monkeypatch.setattr(remote, "_post", ok)
        remote.chat([{"role": "user", "content": "hi"}])
        assert "reasoning_effort" not in captured

    def test_typed_block_content_flattened(self, monkeypatch):
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "REASONING_EFFORT", "")

        def ok(path, payload):
            return {"choices": [{"message": {"content": [
                {"type": "thinking", "thinking": "internal scratch"},
                {"type": "text", "text": "alpha"},
                {"type": "text", "text": "beta"},
            ]}}]}

        monkeypatch.setattr(remote, "_post", ok)
        out = remote.chat([{"role": "user", "content": "hi"}])
        assert out["content"] == "alpha\nbeta"

    def test_plain_string_content_untouched(self, monkeypatch):
        monkeypatch.setattr(remote, "CHAT_BASE_URL", self.MISTRAL_URL)
        monkeypatch.setattr(remote, "REASONING_EFFORT", "")

        def ok(path, payload):
            return {"choices": [{"message": {"content": "plain"}}]}

        monkeypatch.setattr(remote, "_post", ok)
        assert remote.chat([{"role": "user", "content": "hi"}])["content"] == "plain"
