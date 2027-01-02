# Proposal

## Why

The API (uvicorn on :11384, (re)started by `scripts/restart-api.sh`) embeds
through `src.remote`'s `EMBED_BASE_URL`/`EMBED_MODEL`, resolved from
`src/private.py`. With the instance pinned to the **local ollama** endpoint
(`EMB_URL = http://localhost:11434/v1/embeddings`, `EMB_MDL = bge-m3:latest`,
1.2 GB model on a 100% CPU leg), the model is only resident while recently
used — `ollama ps` shows it counting down toward the default ~5-minute
keep-alive — and it is gone entirely after an ollama or machine restart. The
first `/ask` (or any embed call) after a `restart-api.sh` then pays the
cold-start model load or fails while the model loads; the restart script
currently has no consideration of the embedding backend state at all.

## What Changes

- **New helper `src/remote/ollamaPreload.py`** (CLI entry
  `python3 -m src.remote.ollamaPreload`): resolves the embedding config
  exactly as the API does (`src.remote.EMBED_BASE_URL`/`EMBED_MODEL`, env
  `EMBED_*` overrides honored), first checks whether the embedding URL is
  **local** (loopback origin — otherwise one skip line, zero HTTP), then
  whether that local origin serves the ollama native API (`GET
  /api/version`), checks `GET /api/ps` for the
  model, and — **only when the model is not already resident** — loads it with
  `POST /api/embed` (model, tiny input, `keep_alive` from config). The embed
  load both buses the model into memory and proves it can actually serve.
- **`scripts/restart-api.sh`** calls the helper after stopping the old
  process, **before** starting uvicorn. The warmup never blocks the start:
  ollama unreachable / preload failure prints loud one-line diagnostics but
  the API always comes up (cold-load-on-first-use remains the fallback
  behavior of today).
- **Three new `remote`-section knobs** anchored per the config-anchored
  env-defaults rule (template = single source, ALIASES wiring in
  `instanceConfig`):
  - `remote.ollama_preload` → `RISKI_OLLAMA_PRELOAD` (kill switch, default
    `true`)
  - `remote.ollama_preload_timeout` → `RISKI_OLLAMA_PRELOAD_TIMEOUT`
    (seconds for the load request, default `120`)
  - `remote.ollama_keep_alive` → `RISKI_OLLAMA_KEEP_ALIVE` (ollama
    keep-alive lease set on load; default `"-1"` = keep resident until the
    next model load evicts it)
- **Non-local or non-ollama embedding endpoints** — cloud APIs (deepinfra,
  ionos), **remote/shared ollama servers**, and the local legacy
  `localhost:8085` service — make the helper a one-line no-op. Zero cost:
  no LLM billing, no request
  changes on the hot path, frontend untouched.

## Capabilities

### New Capabilities

- `ollama-embedding-preload`: restart-time residency contract for the
  embedding model when it is served by a local ollama instance — endpoint
  detection (loopback-local origin required; ollama native API vs remote
  hosts and other backends), already-loaded check semantics
  (`/api/ps` matching), load via the native `/api/embed` endpoint with a
  config-controlled keep-alive lease, loud-but-non-blocking failure
  behavior, and the `scripts/restart-api.sh` integration. Owns the config
  knob contract for this behavior.

### Modified Capabilities

*(none — the `instance-config` aliases/anchoring requirements already cover
how new knobs are added; no existing requirement's acceptance behavior
changes)*

## Impact

- **Code**: `src/remote/ollamaPreload.py` (new, ~1 module with unit tests),
  `src/instanceConfig.py` (3 ALIASES rows only — wiring, no literals),
  `config/instance.yaml.template` (3 keys under `remote:`),
  `scripts/restart-api.sh` (a small ordered block).
- **Tests**: new `src/tests/test_unit_ollamaPreload.py` (mocked HTTP via
  monkeypatched `requests`); the existing config parity /
  verbatim-default / host-path guards must stay green (the helper adds no
  `os.getenv` literals and no host paths).
- **Deployment hosts** (operator): pull + restart via the script. Live
  `config/instance.yaml` files that predate the change keep working — the
  template supplies the three new defaults (the required-key manifest checks
  the shipped template, not the deployment-local file). Operators only
  touch the live file if they want non-default keep-alive/timeout values.
- **APIs/dependencies**: none added (stdlib + existing `requests`; native
  ollama endpoints only). `API.md`'s documented restart flow gains one
  behavior, documented there.
