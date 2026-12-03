"""Unit tests for the deepinfra endpoint (change: nemotron-import).

Config-file driven, all HTTP mocked, no live provider access.
"""

import pytest

from src import remote as _remote_module
from src.kg import kgRemote as kr
from src.kg.kgRemote import KgRemote, api_model_id, extract_model_config


@pytest.fixture(autouse=True)
def _llm_log_tmp(tmp_path, monkeypatch):
    """Every test writes its call-log entries into a private temp file."""
    monkeypatch.setenv("REMOTE_LLM_LOG_PATH", str(tmp_path / "llm_debug.log"))
    _remote_module._reset_llm_log()
    yield
    _remote_module._reset_llm_log()


def _write_cfg(tmp_path, overrides=None):
    body = "\n".join([
        "model:",
        "  name: openai/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B",
        "  base_url: https://api.deepinfra.com/v1/openai",
        "  max_tokens: 1234",
        "  temperature: 0.1",
        "  disable_thinking: true",
        "  timeout: 60",
    ])
    p = tmp_path / "extract_defaults.yaml"
    p.write_text(body + "\n", encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _private_attrs(monkeypatch):
    """DeepInfra key chain stubs (env -> private.DEEPINFRA_KEY -> EMB_KEY)."""
    import src.private as pr

    monkeypatch.delenv("DEEPINFRA_KEY", raising=False)
    monkeypatch.setattr(pr, "EMB_KEY", "emb-key-value", raising=False)
    monkeypatch.setattr(pr, "DEEPINFRA_KEY", "", raising=False)


def test_extract_model_config_parities(tmp_path):
    cfg = extract_model_config(_write_cfg(tmp_path))
    assert cfg["model"] == "openai/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    assert cfg["base_url"] == "https://api.deepinfra.com/v1/openai"
    assert cfg["max_tokens"] == 1234
    assert cfg["temperature"] == 0.1
    assert cfg["disable_thinking"] is True
    assert cfg["timeout"] == 60


def test_extract_model_config_missing_file_uses_reference_defaults(tmp_path):
    cfg = extract_model_config(tmp_path / "nope.yaml")
    assert cfg["model"] == "openai/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    assert cfg["base_url"] == "https://api.deepinfra.com/v1/openai"
    assert cfg["disable_thinking"] is True


def test_api_model_id_strips_transport_prefix():
    assert api_model_id(
        "openai/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    ) == "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    assert api_model_id("granite4.2:8b") == "granite4.2:8b"


def test_deepinfra_endpoint_resolution(tmp_path):
    """URL/model from the mirrored config; key chain env -> EMB_KEY."""
    r = KgRemote("deepinfra", extract_config=_write_cfg(tmp_path))
    assert r.base_url == "https://api.deepinfra.com/v1/openai"
    assert r._chat_model == "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    assert r._chat_key == "emb-key-value"
    assert r.timeout == 60.0
    assert r.native_base is None


def test_deepinfra_env_key_overrides_private(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPINFRA_KEY", "env-key")
    r = KgRemote("deepinfra", extract_config=_write_cfg(tmp_path))
    assert r._chat_key == "env-key"


def test_deepinfra_chat_payload_carries_config(
    tmp_path, monkeypatch,
):
    """temperature/max_tokens/disable_thinking reach the request payload."""
    monkeypatch.setenv("DEEPINFRA_KEY", "env-key")

    captured = {}

    class _Resp:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "{}"}}]}

    def fake_post(url, json=None, headers=None, timeout=None, **kw):
        captured["url"], captured["json"] = url, json
        return _Resp()

    monkeypatch.setattr(kr.requests, "post", fake_post)
    r = KgRemote("deepinfra", extract_config=_write_cfg(tmp_path))
    r.chat([{"role": "user", "content": "x"}], prompt_id="p", call_id="c")
    assert captured["url"] == \
        "https://api.deepinfra.com/v1/openai/chat/completions"
    assert captured["json"]["model"] == \
        "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    assert captured["json"]["max_tokens"] == 1234
    assert captured["json"]["temperature"] == 0.1  # config temperature rides
    assert captured["json"]["chat_template_kwargs"] == {"enable_thinking": False}


def test_unknown_endpoint_still_rejected():
    with pytest.raises(ValueError, match="unknown endpoint"):
        KgRemote("does-not-exist")
