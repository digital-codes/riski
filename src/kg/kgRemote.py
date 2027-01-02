"""Named-endpoint model client for the kg pipeline.

The kg stages select endpoints from a named registry (``--endpoint``), each
OpenAI-compatible for chat:

* ``ollama`` — the local instance, offline default/fallback (native
  ``/api/chat`` route for ``num_ctx``-bounded calls; the spec's no-argument
  default, unaffected by ``private.py`` endpoint variables).
* ``olc``    — ollama cloud (OLC_* in ``src/private.py``; extraction chat +
  SystemOne decision route).
* ``ccllm``  — dedicated cross-check/failure-diagnose route (CCLLM_*).
* ``hf``     — HF chat endpoint (HF_*; diagnose fallback role).
* ``deepinfra`` — baseline nemotron extraction (change: nemotron-import):
  model/base_url resolve from ``config/extract_defaults.yaml`` (``model.*``,
  mirrored from ../ristuning so grounding extraction runs with production
  parity); the key chain is ``DEEPINFRA_KEY`` env → ``EMB_KEY`` in
  ``src/private.py`` (the same DeepInfra account key the embeddings route
  uses). ``disable_thinking``/``temperature``/``max_tokens`` from the config
  ride along in the call payload.

Local ollama models (docs/kg_building.md): granite4.2:8b, qwen3.5:4b,
mistral:latest; embeddings bge-m3:latest; decision d3:2b.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import requests

from src.remote import log_llm_call, validate_call_ids

ENDPOINTS: dict[str, str] = {
    "ollama": "http://localhost:11434/v1",
    # ollama cloud (OLC_* in src/private.py): OpenAI-compatible chat for
    # extraction, SystemOne route for decision verdicts
    "olc": "https://ollama.com/v1",
}

# config-driven extraction provider (change: nemotron-import, D2/D3):
# settings come from the mirrored ristuning extraction config, never from
# literal credentials. ``model.name`` carries dspy's ``openai/`` transport
# prefix — the OpenAI-compatible API model id is the part after it.
EXTRACT_DEFAULTS = Path("config/extract_defaults.yaml")


def extract_model_config(path: str | os.PathLike | None = None) -> dict:
    """Load the ``model`` block of the mirrored extraction config.

    Returns ``{"model", "base_url", "temperature", "max_tokens",
    "disable_thinking", "timeout"}`` with safe defaults; missing file or
    keys fall back to the recorded production reference (nemotron on
    DeepInfra)."""
    cfg: dict = {
        "model": "openai/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B",
        "base_url": "https://api.deepinfra.com/v1/openai",
        "temperature": 0.0,
        "max_tokens": 2400,
        "disable_thinking": True,
        "timeout": 120,
    }
    p = Path(path) if path else EXTRACT_DEFAULTS
    try:
        import yaml

        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return cfg
    model = data.get("model") or {}
    cfg["model"] = model.get("name") or cfg["model"]
    cfg["base_url"] = model.get("base_url") or cfg["base_url"]
    cfg["temperature"] = float(model.get("temperature", cfg["temperature"]))
    cfg["max_tokens"] = int(model.get("max_tokens", cfg["max_tokens"]))
    cfg["disable_thinking"] = bool(model.get("disable_thinking", cfg["disable_thinking"]))
    cfg["timeout"] = float(model.get("timeout", cfg["timeout"]))
    return cfg


def api_model_id(model_ref: str) -> str:
    """Strip dspy's ``openai/`` transport prefix from a model ref."""
    return model_ref.split("openai/", 1)[-1]


CLOUD_CONFIG_ATTRS = {
    # "decision" — the CROSS-CHECK/CATEGORISATION decision-model block:
    # the SystemOne verdict pins ride greenpt metis (`SYSONE_*` in
    # private.py — the production decision model, 2026-12-18 owner
    # decision, verified equal direction behaviour on live pairs).
    # The chat fallback (SystemOne-unreachable runs) resolves the
    # OLC_* summary pins (cheap ollama-cloud chat). NOTE 2027-01-02:
    # the earlier name "olc" implied the ollama-cloud ROUTE — the
    # verdicts never ran there ("olc" remains accepted as an alias
    # for the same block until 2027-07).
    "decision": {
        "base_url": "OLC_SUMMARY_URL",
        "chat_key": "OLC_SUMMARY_KEY",
        "chat_model": "OLC_SUMMARY_MDL",     # cheaper than OLC_LLM (user decision 2026-11-18)
        "summary_url": "OLC_SUMMARY_URL",
        "summary_model": "OLC_SUMMARY_MDL",
        "summary_key": "OLC_SUMMARY_KEY",
        "sysone_url": "SYSONE_URL",
        "sysone_model": "SYSONE_MDL",
        "sysone_key": "SYSONE_KEY",
    },
    "olc": None,  # deprecated alias for the "decision" block (validated at init)
    # dedicated cross-check/failure-diagnose model (CCLLM_* in
    # private.py; operator-added 2026-11-19) — deliberately separate
    # from the extraction chat model: the diagnose call needs a
    # reason-generating discriminator, not the extractor.
    "ccllm": {
        "base_url": "CCLLM_URL",
        "chat_key": "CCLLM_KEY",
        # accept both spellings (the attribute was renamed once)
        "chat_model": "CCLLM_MDL",
    },
    "hf": {
        "base_url": "HF_SUMMARY_URL",
        "chat_key": "HF_SUMMARY_KEY",
        "chat_model": "HF_SUMMARY_MDL",
    },
}

# context budget per chat call — ollama keeps the whole KV cache in VRAM
# while the model is hot; a full-80k default crowd-outs smaller models.
# 16384 is enough for the ≤-12k-char document bodies of kgStatements
# (task 5). Override per call via num_ctx.
DEFAULT_NUM_CTX = 16384

LANGUAGE_MODELS = ["granite4.2:8b", "qwen3.5:4b", "mistral:latest"]
EMBEDDING_MODEL = "bge-m3:latest"
DECISION_MODEL = "d3:2b"


class KgRemote:
    """Minimal OpenAI-compatible chat/embed client for one endpoint."""

    def __init__(
        self,
        endpoint: str = "ollama",
        timeout: float = 120.0,
        num_ctx: int = DEFAULT_NUM_CTX,
        chat_model: str | None = None,
        extract_config: str | os.PathLike | None = None,
    ):
        if endpoint not in ENDPOINTS and endpoint not in CLOUD_CONFIG_ATTRS and endpoint != "deepinfra":
            raise ValueError(
                f"unknown endpoint '{endpoint}'; known: "
                f"{sorted(set(ENDPOINTS) | set(CLOUD_CONFIG_ATTRS) | {'deepinfra'})}"
            )
        self.endpoint_name = endpoint
        self._cloud = CLOUD_CONFIG_ATTRS.get(endpoint)
        # deprecated alias: "olc" keeps resolving to the decision block
        # (the verdicts ride greenpt metis, not the ollama-cloud route)
        if self._cloud is None and endpoint == "olc":
            self._cloud = CLOUD_CONFIG_ATTRS["decision"]
        self._extract_cfg = None
        if endpoint == "deepinfra":
            # config-driven provider (change: nemotron-import D2): model &&
            # base_url from the mirrored extraction config, key chain
            # DEEPINFRA_KEY env -> private.EMB_KEY (the existing DeepInfra
            # account key; no new credential attributes).
            self._extract_cfg = extract_model_config(extract_config)
            import src.private as pr

            self.base_url = self._extract_cfg["base_url"]
            self._chat_url = self.base_url
            self._chat_key = (
                os.environ.get("DEEPINFRA_KEY", "")
                or getattr(pr, "DEEPINFRA_KEY", "")
                or getattr(pr, "EMB_KEY", "")
                or ""
            )
            self._chat_model = api_model_id(chat_model or self._extract_cfg["model"])
            self._sysone_url = None
            self._sysone_model = None
            self._sysone_key = ""
            self.native_base = None
            timeout = float(self._extract_cfg.get("timeout") or timeout)
        elif self._cloud:
            import src.private as pr

            self.base_url = getattr(pr, self._cloud["base_url"], "")
            # OpenAI-compatible base (strip trailing route)
            self._chat_url = self.base_url
            self._chat_key = getattr(pr, self._cloud["chat_key"], "") or ""
            self._chat_model = chat_model or getattr(
                pr, self._cloud["chat_model"], ""
            )
            self._sysone_url = getattr(pr, self._cloud.get("sysone_url", ""), None) if self._cloud.get("sysone_url") else None
            self._sysone_model = getattr(pr, self._cloud.get("sysone_model", ""), None) if self._cloud.get("sysone_model") else None
            self._sysone_key = getattr(pr, self._cloud.get("sysone_key", ""), "") or ""
            self.native_base = None
        else:
            self.base_url = ENDPOINTS[endpoint]
            self.native_base = (
                self.base_url[:-len("/v1")] if self.base_url.endswith("/v1") else self.base_url
            )
            self._chat_url = None
            self._chat_key = ""
            self._chat_model = chat_model
            self._sysone_url = None
            self._sysone_model = None
            self._sysone_key = ""
        self.timeout = timeout
        self.num_ctx = num_ctx
        self._available_models: list[str] | None = None

    @classmethod
    def for_diagnose(cls, override_model: str | None = None) -> "KgRemote | None":
        """Dedicated diagnose client — reads CCLLM_* (operator session).

        Returns None while the private attributes are absent, so the
        callers can fall back to the generic cloud chat.
        """
        import src.private as pr

        if not getattr(pr, "CCLLM_URL", None):
            return None
        r = cls("ccllm")
        if override_model:
            r._chat_model = override_model
        return r

    # ------------------------------------------------------------------
    def available_models(self) -> list[str]:
        """List models the endpoint reports (cached per instance).

        Cloud endpoints: the chat endpoint URL already carries the route
        (…/chat/completions) → ask /models at the origin with auth.
        """
        if self._available_models is None:
            if self._cloud:
                origin = self.base_url.split("/v1")[0] or "https://ollama.com"
                r = requests.get(
                    f"{origin}/v1/models",
                    headers={"Authorization": f"Bearer {self._chat_key}"} if self._chat_key else {},
                    timeout=self.timeout,
                )
                r.raise_for_status()
            else:
                r = requests.get(f"{self.base_url}/models", timeout=self.timeout)
                r.raise_for_status()
            self._available_models = [
                m["id"] for m in r.json().get("data", [])
            ]
        return self._available_models

    def check_models(self, models: list[str]) -> dict[str, bool]:
        """Return which of *models* are available (accessibility check)."""
        have = set(self.available_models())
        return {m: m in have for m in models}

    # ------------------------------------------------------------------
    def native_chat(
        self,
        messages: list[dict[str, str]],
        model: str = DECISION_MODEL,
        temperature: float = 0.0,
        num_ctx: int | None = None,
        json_mode: bool = False,
        retries: int = 3,
        prompt_id: str | None = None,
        call_id: str | None = None,
    ) -> str:
        """Chat via ollama's native /api/chat (options.num_ctx bounded).

        The OpenAI-compatible v1 endpoint does not accept ``options``,
        which is why the timestamped KV-runner would keep a giant
        context in VRAM; the native call carries
        ``options: {num_ctx}`` explicitly.

        Identifying calls are recorded in ``log/llm_debug.log`` for log
        continuity with the OpenAI-compatible route — no enforcement of
        the registry ids here (the /api/chat route is outside the
        prompt-registry scope)."""
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "num_ctx": num_ctx or self.num_ctx,
                "temperature": temperature,
            },
        }
        if json_mode:
            payload["format"] = "json"
        t0 = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                r = requests.post(
                    f"{self.native_base}/api/chat",
                    json=payload,
                    timeout=self.timeout,
                )
                if r.status_code == 429:
                    time.sleep(int(r.headers.get("Retry-After", 5)))
                    last_err = RuntimeError("429 rate limited")
                    continue
                r.raise_for_status()
                data = r.json()
                if prompt_id or call_id:
                    log_llm_call(
                        endpoint=f"{self.native_base}/api/chat", model=model,
                        payload=payload, result=data,
                        prompt_id=prompt_id, call_id=call_id,
                        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                    )
                return data["message"]["content"]
            except (requests.RequestException, KeyError) as exc:  # noqa: PERF203
                last_err = exc
                time.sleep(2 * attempt)
        if prompt_id or call_id:
            log_llm_call(
                endpoint=f"{self.native_base}/api/chat", model=model,
                payload=payload, result=None, status="error",
                prompt_id=prompt_id, call_id=call_id,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                error=f"native_chat failed after {retries} attempts: {last_err}",
            )
        raise RuntimeError(
            f"native_chat failed after {retries} attempts: {last_err}"
        )

    def unload(self, model: str) -> None:
        """Free the KV-runner (keep_alive=0) — fixes a stuck huge ctx."""
        try:
            requests.post(
                f"{self.native_base}/api/generate",
                json={"model": model, "keep_alive": 0},
                timeout=self.timeout,
            )
        except requests.RequestException:
            pass

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        retries: int = 3,
        prompt_id: str | None = None,
        call_id: str | None = None,
    ) -> str:
        """Send a chat completion and return the assistant text.

        Cloud endpoints (`olc`/`hf`): the endpoint URL already carries
        the /chat/completions route and the Authorization header carries
        the OLC_*/HF_* key.

        The call is identified by ``prompt_id``/
        ``call_id`` per the prompt registry (change:
        centralize-llm-instruction-prompts): missing ids are flagged as
        errors (or refused in ``REMOTE_PROMPT_ENFORCE=strict`` mode) and
        the full request/result is recorded in ``log/llm_debug.log``."""
        prompt_id, call_id = validate_call_ids(
            prompt_id, call_id, context="kg.KgRemote.chat",
        )
        payload: dict[str, Any] = {
            "model": model or self._chat_model or DECISION_MODEL,
            "messages": messages,
            "temperature": float(
                temperature
                if temperature is not None
                else (self._extract_cfg["temperature"] if self._extract_cfg else 0.0)
            ),
        }
        if self._extract_cfg:
            # mirrored extraction config rides along (change: nemotron-import):
            # Nemotron runs thinking disabled via chat_template_kwargs — same
            # payload contract ristuning's dspy.LM uses (llm_config.py).
            payload["max_tokens"] = self._extract_cfg["max_tokens"]
            if self._extract_cfg.get("disable_thinking"):
                payload["chat_template_kwargs"] = {"enable_thinking": False}
        if self._cloud or self._extract_cfg:
            headers = {"Authorization": f"Bearer {self._chat_key}"} if self._chat_key else {}
            url = (
                self._chat_url
                if str(self._chat_url).rstrip("/").endswith("chat/completions")
                else f"{str(self._chat_url).rstrip('/')}/chat/completions"
            )
        else:
            url = f"{self.base_url}/chat/completions"
            headers = {}
        t0 = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                r = requests.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self.timeout,
                )
                if r.status_code == 429:
                    wait = int(r.headers.get("Retry-After", 5))
                    time.sleep(wait)
                    last_err = RuntimeError("429 rate limited")
                    continue
                r.raise_for_status()
                data = r.json()
                log_llm_call(
                    endpoint=url, model=payload["model"], payload=payload,
                    result=data, prompt_id=prompt_id, call_id=call_id,
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
                return data["choices"][0]["message"]["content"]
            except (requests.RequestException, KeyError) as exc:  # noqa: PERF203
                last_err = exc
                time.sleep(2 * attempt)
        log_llm_call(
            endpoint=url, model=payload["model"], payload=payload, result=None,
            status="error", prompt_id=prompt_id, call_id=call_id,
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            error=f"chat failed after {retries} attempts: {last_err}",
        )
        raise RuntimeError(f"chat failed after {retries} attempts: {last_err}")

    def embed(self, text: str, model: str = EMBEDDING_MODEL) -> list[float]:
        """Embed one text; returns the model's default-dim vector."""
        r = requests.post(
            f"{self.base_url}/embeddings",
            json={"model": model, "input": text},
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()["data"][0]["embedding"]

    def systemone(
        self,
        state: str,
        questions: dict[str, dict],
        model: str = DECISION_MODEL,
        timeout: float = 90.0,
        prompt_id: str | None = None,
        call_id: str | None = None,
    ) -> dict[str, dict]:
        """SystemOne decision protocol (ollama /v1/systemone).

        d3:2b supports ONLY this route (noul/choice/score questions);
        returns ``{"answers": {name: {"noul": 0..1} | {"choice": ...}}}``.

        Identified like every other prompt-bearing call (change:
        centralize-llm-instruction-prompts) — the full state/questions
        payload and the returned answers go to ``log/llm_debug.log``."""
        prompt_id, call_id = validate_call_ids(
            prompt_id, call_id, context="kg.KgRemote.systemone",
        )
        url = self._sysone_url or f"{self.base_url}/systemone"
        mdl = self._sysone_model or model
        headers = {"Authorization": f"Bearer {self._sysone_key}"} if self._sysone_key else {}
        body = {"model": mdl, "state": state, "questions": questions}
        # retry/backoff: the tagger and the inline crosscheck share the
        # decision endpoint — 429s are routine, not fatal
        t0 = time.perf_counter()
        last_err = None
        for attempt in range(1, 4):
            try:
                r = requests.post(
                    url,
                    json=body,
                    headers=headers,
                    timeout=timeout,
                )
                if r.status_code == 429:
                    wait = int(r.headers.get("Retry-After", 5 * attempt))
                    time.sleep(wait)
                    last_err = RuntimeError("429 rate limited")
                    continue
                r.raise_for_status()
                answers = r.json().get("answers", {})
                log_llm_call(
                    endpoint=url, model=mdl, payload=body, result=answers,
                    prompt_id=prompt_id, call_id=call_id,
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
                return answers
            except (requests.RequestException, KeyError) as exc:
                last_err = exc
                time.sleep(3 * attempt)
        log_llm_call(
            endpoint=url, model=mdl, payload=body, result=None, status="error",
            prompt_id=prompt_id, call_id=call_id,
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            error=f"systemone failed after retries: {last_err}",
        )
        raise RuntimeError(f"systemone failed after retries: {last_err}")

    # ------------------------------------------------------------------
    def chat_json(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,
        prompt_id: str | None = None,
        call_id: str | None = None,
    ) -> dict[str, Any]:
        """JSON chat; native format=json locally, plain chat for cloud.

        Identifying ids are validated here once (the registry policy) and
        forwarded to the underlying route, which records the call."""
        prompt_id, call_id = validate_call_ids(
            prompt_id, call_id, context="kg.KgRemote.chat_json",
        )
        raw = (
            self.chat(messages, model=model, temperature=temperature,
                      prompt_id=prompt_id, call_id=call_id)
            if (self._cloud or self._extract_cfg)
            else self.native_chat(
                messages,
                model=model or DECISION_MODEL,
                temperature=0.0 if temperature is None else temperature,
                num_ctx=num_ctx,
                json_mode=True,
                prompt_id=prompt_id,
                call_id=call_id,
            )
        )
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise ValueError(f"model did not return JSON: {raw[:200]}")
