"""kgFollowups — backends-sealed conversation state + follow-up questions.

Implements tasks 5.1–5.3 of change `kg-app-integration`: the auenBot
state-token pattern (AES-GCM sealed sessions, session-bound AAD) ported
from `botCtl/botQa.seal_state`/`open_state`:

* `seal_state(state, session_id)` — state dict → opaque `v1.<b64url>` token
  (key = HMAC-SHA256 over `STATE_TOKEN_SECRET` + session id; `_ts` sealed
   for expiry; tampered / foreign-session tokens reject on open).
* `open_state(token, session_id)` — reverse; raises ValueError on
   expiry/unsupported version/malformed payload
  (InvalidTag → caller maps to 400).
* `generate_followups(answer, statements, topics, session_id, max_n=5)` —
  3–5 German follow-up questions via the CCLLM route (fallback: generic
  cloud chat), grounded in the answer + statement facts + kg topics.
* `followup_answer(...)` helper — a follow-up turn reuses the sealed
  payload'soparl keys as grounding context (never trusting the token
  content as fact source — re-reads statements from kg_*)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.instanceConfig import setting as _ic_setting

SERVER_SECRET: bytes | None = (
    os.environ["STATE_TOKEN_SECRET"].encode("utf-8")
    if os.environ.get("STATE_TOKEN_SECRET") is not None
    else None  # fallback: random ephemeral (tokens die on restart)
)

STATE_TOKEN_MAX_AGE = int(
    _ic_setting("search", "state_token_max_age",
                env="STATE_TOKEN_MAX_AGE")
)

_SESSION_RE_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")

if SERVER_SECRET is None:
    SERVER_SECRET = os.urandom(32)
    
import sys  # noqa: E402
if os.environ.get("STATE_TOKEN_SECRET") is None:
    print("Warning: STATE_TOKEN_SECRET not set — tokens are ephemeral",
          file=sys.stderr)


def _derive_key(session_id: str, secret: bytes) -> bytes:
    return hmac.new(secret, session_id.encode("utf-8"), hashlib.sha256).digest()


def seal_state(state: dict[str, Any], session_id: str, *,
               secret: bytes | None = None) -> str:
    """State dict → opaque sealed token (auenBot v1 format)."""
    key = _derive_key(session_id, secret or SERVER_SECRET)
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    payload = dict(state)
    payload["_ts"] = int(time.time())
    plaintext = json.dumps(payload, separators=(",", ":"),
                           ensure_ascii=False).encode("utf-8")
    blob = nonce + aesgcm.encrypt(nonce, plaintext, session_id.encode("utf-8"))
    token = base64.urlsafe_b64encode(blob).decode("ascii").rstrip("=")
    full = f"v1.{token}"
    try:  # api-debug-logging: token prefix only (tokens are opaque)
        from src.search.apiTrace import trace
        thread = payload.get("thread") or {}
        trace("kg_thread", mode="seal", token=full[:8],
              turn_count=thread.get("turn_count"),
              origin=thread.get("origin"), q0=payload.get("q0"))
    except Exception:  # pragma: no cover
        pass
    return full


def open_state(token: str, session_id: str, *,
               secret: bytes | None = None) -> dict[str, Any]:
    """Sealed token → state dict. Raises ValueError / InvalidTag."""
    if not token.startswith("v1."):
        raise ValueError("Unsupported state token version")
    b64 = token[3:]
    pad = "=" * (-len(b64) % 4)
    blob = base64.urlsafe_b64decode(b64 + pad)
    nonce, ciphertext = blob[:12], blob[12:]
    key = _derive_key(session_id, secret or SERVER_SECRET)
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, session_id.encode("utf-8"))
    data = json.loads(plaintext.decode("utf-8"))
    ts = data.pop("_ts", None)
    if ts is not None and STATE_TOKEN_MAX_AGE > 0:
        if int(time.time()) - ts > STATE_TOKEN_MAX_AGE:
            raise ValueError("State token expired")
    try:  # api-debug-logging
        from src.search.apiTrace import trace
        trace("kg_thread", mode="open", token=token[:8], turns=len(data))
    except Exception:  # pragma: no cover
        pass
    return data


def seal_state_or_none(state: dict[str, Any], session_id: str) -> str | None:
    """Best-effort sealing — None when a malformed session id appears."""
    if not session_id or any(c not in _SESSION_RE_CHARS for c in session_id):
        import sys as _sys
        print(f"DBG seal_state_or_none None: sid={session_id!r}", file=_sys.stderr)
        return None
    try:
        return seal_state(state, session_id)
    except Exception:  # pragma: no cover
        return None


# ---------------------------------------------------------------------
# kg-app-integration D7: query threads
# ---------------------------------------------------------------------

THREAD_MAX_TURNS = 5
THREAD_WINDOW = 3          # turns[-3:] kept; chain[-3:] concatenated
THREAD_CONCAT_MAX = 750    # chars after sanitization


def new_thread(origin: str = "search") -> dict[str, Any]:
    """Fresh thread record for the sealed state (design D7).

    ``chain`` holds the queries of the CURRENT topic (reset on every
    thread break) and is the concat source for effective_query; ``turns``
    keeps the raw per-turn log for prev-query extraction and budget."""
    return {
        "thread_id": uuid.uuid4().hex,
        "turns": [],
        "chain": [],
        "turn_count": 0,
        "origin": origin if origin in ("chips", "search") else "search",
    }


def maybe_new_thread(state: dict[str, Any] | None) -> dict[str, Any]:
    """Open a prior thread record; pre-amendment tokens (no thread fields)
    open with empty turns — backward compatible (task 7.1)."""
    if not isinstance(state, dict):
        return new_thread()
    thread = state.get("thread")
    if not isinstance(thread, dict):
        thread = new_thread(origin="search")
    thread.setdefault("turns", [])
    thread.setdefault("chain", [])   # pre-chain tokens (change: fix-followup-topic-chain)
    thread.setdefault("turn_count", 0)
    thread.setdefault("origin", "search")
    if "thread_id" not in thread:
        thread["thread_id"] = uuid.uuid4().hex
    return thread


def advance_thread(thread: dict[str, Any], query: str, *, followup: bool) -> dict[str, Any]:
    """Append a turn; the record is mutated in place and returned.

    followup=True appends to the topic chain, keeping at most
    THREAD_WINDOW entries (so the concat stays window + new);
    followup=False resets the chain to this query (thread break).
    change: fix-followup-topic-chain (design D2)."""
    if followup:
        thread["chain"] = ((thread.get("chain") or []) + [query])[-THREAD_WINDOW:]
    else:
        thread["chain"] = [query]
    thread["turns"] = (thread.get("turns") or [])[-THREAD_WINDOW:] + [query]
    thread["turn_count"] = int(thread.get("turn_count") or 0) + 1
    return thread


def effective_query(thread: dict[str, Any], new_query: str) -> str:
    """Concatenated query for followup turns (D7): the topic chain + new,
    dot-separated, capped after sanitization (task 7.3).

    change: fix-followup-topic-chain — the chain holds only the CURRENT
    topic's queries (reset on every break), so a followup no longer
    concatenates across topic boundaries."""
    from src.search.apiServer import validate_user_query  # single sanitizer source
    parts = [validate_user_query(t) for t in (thread.get("chain") or [])]
    parts.append(validate_user_query(new_query))
    concat = " · ".join(p for p in parts if p)
    if len(concat) > THREAD_CONCAT_MAX:
        concat = concat[-THREAD_CONCAT_MAX:]      # tail-truncate → keeps newest chars
    return concat


# ---------------------------------------------------------------------
# follow-up question generation
# ---------------------------------------------------------------------

# instruction prompt registry (change: centralize-llm-instruction-prompts)
FOLLOWUP_PROMPT_ID = "kg-followup-questions"

FOLLOWUP_MAX = 5
FOLLOWUP_MIN = 3

# quote-delimited strings ending in "?" (German quotes included) — the
# deterministic salvage source when the model returns malformed JSON
_QUESTION_RX = re.compile(r'[„"“”]([^„"“”\n]{10,250}\?)[„"“”]')


def _llm_json(raw: str) -> Any | None:
    """Parse an LLM JSON payload with one brace-region fallback; None when
    unparseable (caller degrades instead of failing the turn)."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def _salvage_questions(raw: str) -> list[str]:
    """Recover question strings from a malformed JSON answer."""
    out: list[str] = []
    for m in _QUESTION_RX.finditer(raw or ""):
        q = m.group(1).strip()
        if q and q not in out:
            out.append(q)
        if len(out) >= FOLLOWUP_MAX:
            break
    return out


def generate_followups(answer_summary: str, statements: list[dict] | None,
                       topics: list[str] | None, *, model: str | None = None,
                       remote: Any = None) -> dict[str, Any]:
    """LLM-generate follow-ups; returns {questions, topics, generation}.

    change: followup-grounding-degrade — a malformed LLM JSON payload never
    raises: the brace-region fallback is tried, then quote-delimited
    questions are salvaged deterministically, else an empty list is
    returned (callers keep the sealed-state chain intact either way)."""
    from src.remote import get_prompt
    stmt_bits = json.dumps(statements or [], ensure_ascii=False)[:2000]
    topics_bits = ", ".join(topics or [])
    user = (f"Antwort:\n{answer_summary[:6000]}\n\n"
            f"Extrahierte Fakten:\n{stmt_bits[:2000]}\n\n"
            f"kg-topics: {topics_bits}")
    chat = remote.chat_json if remote else None
    if chat is not None:
        client = remote
    else:
        from src.kg.kgRemote import KgRemote
        client = KgRemote.for_diagnose() or KgRemote("olc")
    raw = client.chat([{"role": "system", "content": get_prompt(FOLLOWUP_PROMPT_ID)},
                       {"role": "user", "content": user}],
                      model=model or "glm-5.3-flash:cloud",
                      prompt_id=FOLLOWUP_PROMPT_ID,
                      call_id="kgFollowups.generate_followups.1")
    # change: followup-grounding-degrade — malformed LLM JSON must not
    # break the follow-up turn (it also skipped the state sealing in the
    # callers, breaking the token chain): salvage what is parseable
    data = _llm_json(raw)
    if isinstance(data, list):
        data = {"questions": data}
    if isinstance(data, dict):
        questions = [q for q in (data.get("questions") or []) if q]
    else:
        questions = _salvage_questions(raw)
    questions = questions[:FOLLOWUP_MAX]
    try:  # api-debug-logging
        from src.search.apiTrace import trace
        trace("kg_followups", questions=len(questions), topics=topics or [])
    except Exception:  # pragma: no cover
        pass
    return {"questions": questions, "topics": topics or [],
            "generation": "kg-followups"}


def followup_turn(payload: dict, session_id: str, question: str) -> dict[str, Any]:
    """Scope the follow-up turn: opens the sealed state, returns the
    grounding context aspects (oparl keys + pair ids to re-derive)."""
    state = open_state(payload, session_id)
    return {
        "original_query": state.get("q0"),
        "top_docs": state.get("top_docs") or [],
        "statement_refs": state.get("stmt_refs") or [],
        "topics": state.get("topics") or [],
        "question": question,
    }
