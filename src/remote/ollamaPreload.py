"""Restart-time residency warmup for a locally served ollama embedding model.

Change: ``restart-api-preload-ollama-embed``.  ``scripts/restart-api.sh``
runs ``python3 -m src.remote.ollamaPreload`` between stopping the old API
process and starting the new uvicorn.  The embedding leg is resolved exactly
like the serving API resolves it (``src.remote.EMBED_BASE_URL`` /
``EMBED_MODEL``; private.py -> environment -> shipped-template anchor), so
the warmup tracks every config change without its own copy of the values.

Decision catalog (spec capability ``ollama-embedding-preload``; the helper
ALWAYS exits 0 — an API that comes up cold-served beats a restart that
fails):
- knob off (``remote.ollama_preload: false``) ... one disabled line, no HTTP
- non-local origin (cloud API or remote/shared ollama) ... one skip line,
  ZERO network I/O — a restart must never pin a model on a server it does
  not run on
- loopback origin that is not an ollama server (``/api/version`` probe) ...
  one skip line
- model resident (``/api/ps`` match, ``:latest``-normalized) ... one
  already-resident line, no load issued
- ``/api/ps`` not offered by the server ... idempotent load fallback
  (loading a resident model only refreshes it, the preloadModel.php
  contract)
- model not resident ... ``POST /api/embed`` with the model, a minimal
  input and the configured ``keep_alive`` lease -> one loaded line
- unreachable server / load failure ... one warning line; restart continues

Knobs (config-anchored; env aliases wired in ``src.instanceConfig.ALIASES``,
single source = ``config/instance.yaml.template``):
- ``remote.ollama_preload``         (RISKI_OLLAMA_PRELOAD,          default true)
- ``remote.ollama_preload_timeout`` (RISKI_OLLAMA_PRELOAD_TIMEOUT,  default 120 s)
- ``remote.ollama_keep_alive``      (RISKI_OLLAMA_KEEP_ALIVE,       default "-1" = pin in
                                    memory; ollama also accepts "5m"/"24h" and
                                    integer-second strings, "" = server default)
"""
from __future__ import annotations

import importlib
import re
import urllib.parse

import requests

from src.instanceConfig import flag, setting

# budget for the version/residency probes (s): a hung local ollama must not
# slow the restart beyond this; the load request carries the knob timeout
PROBE_TIMEOUT = 5
# minimal evaluation input for the load request (proves the model serves)
PREWARM_INPUT = "prewarm"


def knob_preload_enabled() -> bool:
    """Kill switch (remote.ollama_preload / RISKI_OLLAMA_PRELOAD)."""
    return flag("remote", "ollama_preload", env="RISKI_OLLAMA_PRELOAD")


def knob_load_timeout() -> float:
    """Load-request timeout (remote.ollama_preload_timeout, seconds)."""
    return float(setting("remote", "ollama_preload_timeout",
                         env="RISKI_OLLAMA_PRELOAD_TIMEOUT"))


def knob_keep_alive() -> str:
    """Ollama lease for the load (remote.ollama_keep_alive; "" = omit)."""
    return str(setting("remote", "ollama_keep_alive",
                       env="RISKI_OLLAMA_KEEP_ALIVE") or "").strip()


def _keep_alive_value(raw: str):
    """Wire form of the lease: ollama's duration parser demands a UNIT in
    string values ("5m" ok, plain "-1" refused — HTTP 400 `missing unit in
    duration`), while numbers travel as JSON numbers (the preloadModel.php
    contract sends -1 unquoted).  Numeric knob strings therefore become
    numbers, everything else passes through verbatim."""
    text = (raw or "").strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _local_host(host: str) -> bool:
    """Loopback-only local definition (design decision 2): localhost,
    127.*.*.*, ::1.  A LAN-address URL may point at ANOTHER host, so the
    stricter rule is the safer default."""
    h = (host or "").strip().lower().strip("[]")
    return bool(h) and (h == "localhost" or h == "::1"
                        or h.startswith("127."))


def _origin(embed_base_url: str) -> str | None:
    """Origin (scheme://host[:port]) of the configured embedding endpoint,
    or None when the URL is unparseable or NOT local.  Accepts both shapes
    ``remote._post`` accepts: a base (``.../v1``) and a full endpoint
    (``.../v1/embeddings``)."""
    try:
        parts = urllib.parse.urlsplit(str(embed_base_url))
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    if not _local_host(parts.hostname):
        return None
    netloc = parts.netloc if parts.port else parts.hostname
    return f"{parts.scheme}://{netloc}"


def _normalise_tag(tag: str) -> str:
    return (tag or "").strip().lower()


def _same_model(listed: str, wanted: str) -> bool:
    """Residency match: equality or prefix comparison after stripping a
    ``:latest`` suffix (a bare ``bge-m3`` pin equals the listed
    ``bge-m3:latest``)."""
    left, right = _normalise_tag(listed), _normalise_tag(wanted)
    if not left or not right:
        return False
    left = re.sub(r":latest$", "", left)
    right = re.sub(r":latest$", "", right)
    return (left == right
            or left.startswith(right)
            or right.startswith(left))


def _serves_ollama(origin: str) -> bool:
    """True when the origin answers the native version endpoint (the
    capability probe distinguishing ollama from other loopback services)."""
    try:
        resp = requests.get(f"{origin}/api/version", timeout=PROBE_TIMEOUT)
    except requests.RequestException:
        raise
    if resp.status_code != 200:
        return False
    try:
        body = resp.json()
    except ValueError:
        return False
    return isinstance(body, dict) and isinstance(body.get("version"), str)


def _resident_model(origin: str, model: str) -> tuple[bool, str | None]:
    """(resident, lease-expiry) from the server's resident list; raises
    requests.RequestException when the server itself is unreachable.  A
    non-200 listing equals "unavailable" -> (False, None) so the caller
    falls back to the idempotent load."""
    resp = requests.get(f"{origin}/api/ps", timeout=PROBE_TIMEOUT)
    if resp.status_code != 200:
        return False, None
    try:
        body = resp.json()
    except ValueError:
        return False, None
    for entry in (body or {}).get("models") or []:
        if not isinstance(entry, dict):
            continue
        listed = entry.get("name") or entry.get("model") or ""
        if _same_model(listed, model):
            return True, entry.get("expires_at")
    return False, None


def _load_model(origin: str, model: str, keep_alive: str,
                timeout: float) -> requests.Response:
    """Load the model onto the ollama server via the NATIVE embedding
    endpoint — the only leg that carries a ``keep_alive`` lease, and the
    shapes a completion-style load would fail for an embedding-only arch.
    A 200 also proves the model serves a vector."""
    payload = {"model": model, "input": PREWARM_INPUT}
    lease = _keep_alive_value(keep_alive)
    if lease != "":
        payload["keep_alive"] = lease
    return requests.post(f"{origin}/api/embed", json=payload,
                         timeout=timeout)


def _emit(outcome: str, line: str, **fields: object) -> dict:
    """One printed decision line per path — the operator surface."""
    print(line)
    payload = {"outcome": outcome, "line": line}
    payload.update(fields)
    return payload


def ensure_embedding_loaded(base_url: str | None = None,
                            model: str | None = None) -> dict:
    """Run the warmup decision chain and print its decision line.

    Never raises; on failure the returned dict carries a ``warn-*`` outcome
    and the caller (``main``/restart script) keeps going — exit code 0.
    ``base_url``/``model`` parameters exist for tests; the CLI path resolves
    them from ``src.remote`` exactly as the serving API does."""
    if not knob_preload_enabled():
        return _emit("disabled", "skipped: ollama embedding preload disabled")

    if base_url is None or model is None:
        # deferred import: private.py -> env -> shipped-template anchor,
        # graceful when private.py is absent (remote._load_private).
        # import_module resolves the sys.modules entry explicitly, so tests
        # can substitute a fake src.remote instead of loading the real one.
        remote_module = importlib.import_module("src.remote")
        base_url = base_url or remote_module.EMBED_BASE_URL
        model = model or remote_module.EMBED_MODEL

    origin = _origin(base_url)
    if origin is None:
        host = (urllib.parse.urlsplit(str(base_url)).hostname or "")
        shown = host if host else str(base_url)
        return _emit(
            "skipped-not-local",
            f"skipped: embedding endpoint is not local ({shown}) — "
            "preloading only pins models on this machine",
            origin=str(base_url), model=model)

    keep_alive = knob_keep_alive()
    timeout = knob_load_timeout()

    try:
        serves = _serves_ollama(origin)
    except requests.RequestException as exc:
        return _emit(
            "warn-unreachable",
            f"warning: ollama unreachable at {origin} "
            f"({exc.__class__.__name__}) — API starts anyway",
            origin=origin, model=model)
    if not serves:
        return _emit(
            "skipped-not-ollama",
            f"skipped: local endpoint {origin} is not ollama",
            origin=origin, model=model)

    try:
        resident, expiry = _resident_model(origin, model)
    except requests.RequestException:
        resident, expiry = False, None   # listing unavailable -> idempotent load
    if resident:
        until = f" (until {expiry})" if expiry else ""
        return _emit(
            "resident",
            f"already resident: {model}{until} — no load issued",
            origin=origin, model=model)

    try:
        response = _load_model(origin, model, keep_alive, timeout)
        response.raise_for_status()
        lease = keep_alive if keep_alive else "server-default"
        return _emit(
            "loaded",
            f"loaded and pinned: {model} (keep_alive={lease})",
            origin=origin, model=model)
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "?"
        body = (exc.response.text[:160].replace("\n", " ")
                if exc.response is not None else "")
        return _emit(
            "warn-load",
            f"warning: load failed for {model} (HTTP {status}: {body}) — "
            "API starts anyway (runbook: ollama pull the model)",
            origin=origin, model=model)
    except requests.RequestException as exc:
        return _emit(
            "warn-load",
            f"warning: load failed for {model} after {timeout:.0f}s "
            f"({exc.__class__.__name__}) — API starts anyway",
            origin=origin, model=model)


def main() -> int:
    """CLI entry (``python3 -m src.remote.ollamaPreload``): always exit 0 —
    the restart script proceeds to the uvicorn start on every outcome."""
    ensure_embedding_loaded()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
