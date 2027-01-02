# Design

## Context

See proposal.md — Why. Current state shaping this design:

- `src/remote/__init__.py` resolves the embedding leg once, at import:
  `EMBED_BASE_URL = _get("EMB_URL", "EMBED_BASE_URL", anchor)`,
  `EMBED_MODEL = _get("EMB_MDL", "EMBED_MODEL", anchor)` — precedence
  `private.py > env > template anchor`. Its `_load_private()` degrades
  gracefully when `src/private.py` is absent (returns `None`, prints a
  line), and `_post` accepts either a base URL or a full endpoint URL as
  the configured value. This is the exact resolution the serving API uses,
  so the warmup must consume the same resolved constants rather than
  re-derive config.
- `scripts/restart-api.sh` today: resolve `PYTHON`, pkill the old uvicorn,
  sleep, `cd $REPO_DIR`, start uvicorn, curl `/health`. No backend state.
- The instance currently pins local ollama (`localhost:11434`, bge-m3:
  latest). Ollama's native server API (same port) offers `/api/version`,
  `/api/ps` (resident models + expiry) and `/api/embed` (native embedding
  endpoint, the only one that accepts `keep_alive`).
- **Reference implementation** (`/var/www/html/llama/platane/php/
  preloadModel.php`, different app/model, same ollama server): unconditional
  `POST /api/generate {"model", "prompt": "", "stream": false,
  "keep_alive": -1}`, loud `die()` on cURL/HTTP error, prints "loaded and
  pinned in memory". Confirms the operator idiom: `keep_alive: -1` = pin.
  It is the shape for a **chat** model (`/api/generate`) and treats
  failure as fatal for its own flow — both points differ legitimately here
  (embedding-only arch; restart must not block).
- House precedent for warming ollama in this repo: `src/kg/kgModelSelect.py`
  shells `curl -s http://localhost:11434/api/generate` to pin a chat leg.
- Knob discipline (change `config-anchored-env-defaults`): env-controlled
  knobs never carry verbatim defaults — the shipped
  `config/instance.yaml.template` is the single source, `instanceConfig`
  carries only structural wiring (`ALIASES`, required-key manifest), call
  sites go through `flag()`/`setting()`. Guards in the unit suite enforce
  this (`test_no_verbatim_env_defaults_outside_allowlist`,
  `TestPathLiteralGuard`), including `src/` + `scripts/`.

## Goals / Non-Goals

**Goals:**
- A `scripts/restart-api.sh` run leaves the configured embedding model
  resident on the ollama server hosting the embedding leg — before uvicorn
  starts — unless it is already resident; and it does so **only when that
  server is local (loopback)**: the restart ever touches exactly one
  machine, the one it runs on.
- The warmup reads the SAME embedding config as the serving API, so
  switching `private.py` back to deepinfra/ionos (or re-pinning ollama)
  needs zero script edits and no duplication of `remote._get` semantics.

**Non-Goals:**
- **No warmup of non-local endpoints**: a remote ollama server (shared
  between machines) or any cloud backend is never probed or loaded —
  preloading mutates the *server's* residency (RAM pin + CPU load); the
  restart script pins only models on the machine it runs on. A remote
  operator pins their own server from their own host's restart flow (the
  preloadModel.php reference works exactly this way: it runs beside the
  ollama it pins).
- No change to the app's embed hot path (`remote.embed` payload stays
  as-is — no runtime `keep_alive` forwarding; see Risks for the
  consequence).
- No other ollama legs (chat/rerank/ocr — none pinned to ollama today;
  the helper is embed-only, but its shape allows adding a leg later from
  the same pattern).
- No ollama lifecycle management: the helper never *starts*, restarts, or
  supervises the ollama server (system service, operator precondition);
  an unreachable server is a printed warning, never an error that blocks
  the restart.
- No private.py regex parsing and no new HTTP abstractions in
  `remote-llm-client` itself — the client's requirement set is unchanged.

## Decisions

1. **Helper module `src/remote/ollamaPreload.py` with `main()` CLI**,
   invoked by restart-api.sh as `"$PYTHON" -m src.remote.ollamaPreload`
   from the repo root (script resolves `PYTHON` earlier than today so the
   warmup runs with the same interpreter). Config resolution is *lazily*
   imported inside `main()` (`src.remote.EMBED_BASE_URL`/`EMBED_MODEL`),
   so unit tests can monkeypatch both the constants and `requests` — the
   same mocking pattern the remote suite uses.
   *Alternative considered:* bash `grep` of `private.py` — brittle
   (commented-out alternative blocks in the same file; ignores env
   overrides), re-implements precedence, untestable in the house pytest
   style; and a pure-curl block duplicates knowledge already centralized
   in `src.remote`.

2. **Local-first gate, then ollama detection.** Gate 1 is pure parsing —
   no HTTP: `urllib.parse` extracts the origin host from the resolved
   `EMBED_BASE_URL` (which may be a base `.../v1` or a full endpoint
   `.../v1/embeddings`, both accepted by `_post`); only loopback
   addresses count as local (`localhost`, `127.*.*.*`, `::1`/`[::1]`).
   Anything else — cloud API or a remote/shared ollama — prints
   `skipped: embedding endpoint is not local (<host>)` and returns with
   zero network I/O: the restart must never bus a 1.2 GB model into a
   server it does not own. Gate 2 (loopback origins only) is the
   `GET {origin}/api/version` capability probe (5 s, json containing
   `version` ⇒ ollama native server; 404/HTML/timeout ⇒
   `skipped: local endpoint is not ollama`, exit 0).
   *Alternative considered:* substring match for `11434` — broken for
   non-default ports; and treating any URL that *resolves* to the local
   machine's LAN address as local — requires DNS work prone to hanging
   and buys nothing for the real pins; documented edge instead (Risks).

3. **Residency check = `GET {origin}/api/ps`; loaded ⇒ skip (per the
   request "only if not already preloaded").** Match rule over
   `models[].name`/`models[].model`: equality or prefix after stripping a
   `:latest` suffix on both sides ("bge-m3" configured = "bge-m3:latest"
   listed). A missing/404 `/api/ps` (older ollama) falls back to the
   idempotent unconditional load — loading a resident model only refreshes
   it, the same contract as the preloadModel.php reference.
   *Alternative considered:* always fire the load (PHP reference
   behavior) — simpler, but the skip path is explicitly requested and
   gives operators a truthful "already loaded" line.

4. **Load = `POST {origin}/api/embed` with `{"model": MODEL,
   "input": "prewarm", "keep_alive": KNOB}`** (load timeout knob,
   default 120 s — a 1.2 GB CPU-side load can take tens of seconds).
   `/api/embed` is correct where `preloadModel.php`'s `/api/generate`
   would be wrong: bge-m3 is an embedding-only registered model
   (`Capabilities: EMBEDDING`), and the embed call both buses the model
   into memory AND proves it can serve a vector; a generate-shaped call of
   an embedding arch fails, and an empty-input v1 call can't set
   `keep_alive`. The native API is also where `/api/ps` lives, keeping the
   whole check native-only.
   `keep_alive` value forms accepted by ollama (`-1`, `"24h"`, `"5m"`,
   integer seconds) pass through verbatim from the knob — no validation
   beyond non-empty; default `-1` = "pinned in memory" (reference idiom).
   **Wire form (live finding, 2027-01-02)**: ollama's duration parser
   requires a UNIT in string values — a JSON-string `"-1"` is refused
   (HTTP 400 `time: missing unit in duration "-1"`), so numeric knob
   strings are sent as JSON numbers (exactly how preloadModel.php sends
   `-1` unquoted); duration strings like `"5m"` pass verbatim. The knob
   value itself stays the single source.

5. **Non-blocking failure contract: the helper always exits 0.** Every
   decision prints exactly one operator-readable line
   (`skipped: embedding endpoint is not local (<host>)` /
   `skipped: local endpoint is not ollama` / `already resident (until …)` /
   `loaded and pinned` / `warning: ollama unreachable` / `warning: load
   failed …`); the restart script additionally guards with `|| true`
   (defense in depth). Rationale: an API that comes up cold-served is
   strictly better than a restart that fails — mirroring
   `remote-llm-client` semantics (no dummy vectors, but the *caller* owns
   degradation). The restart order put the warmup **last among the
   pre-start steps but first before uvicorn**: pkill → sleep → warmup →
   `setsid` uvicorn → `/health` (the health probe doesn't touch
   embeddings, so a warmup failure stays visible in the script output
   without touching the app's status).

6. **Three `remote`-section knobs**, wired by structural edit only:
   template keys (`config/instance.yaml.template`, defaults — single
   source), `ALIASES` rows (`RISKI_OLLAMA_PRELOAD`,
   `RISKI_OLLAMA_PRELOAD_TIMEOUT`, `RISKI_OLLAMA_KEEP_ALIVE`), helper reads
   via `flag()`/`setting()`. Existing parity/completeness tests pick the
   new keys up automatically; no code-side defaults appear anywhere.
   Deployment-local `config/instance.yaml` files predating the change keep
   working: the required-key manifest checks the shipped template, the
   live file only overrides.

## Risks / Trade-offs

- **[Lease lifecycle]** The pin applies only to the load the warmup issues;
  the app's own embed calls do not forward `keep_alive`, so after that
  first use ollama resets the lease to its default (~5 m) and a long idle
  period still ends in a cold load. → Accepted (explicit non-goal: no
  hot-path payload change). Re-running `restart-api.sh` re-pins; a
  follow-up change could route `keep_alive` through `remote.embed` (needs
  cross-endpoint tolerance — deferred).
- **[RAM residency]** `-1` keeps 1.2 GB resident permanently on an ollama
  server that also pins the platane chat model (`keep_alive -1` already).
  → Ollama manages eviction between pinned models; the knob allows
  `"5m"`/`"24h"` if contention ever matters. Deployment stays single-host
  aware (bge-m3 CPU leg ~1.2 GB is small against the box's other loads).
- **[Model absent from ollama]** `POST /api/embed` returns 404 `model not
  found` → loud warning line; API still starts and `/ask` fails as it does
  today. → Runbook line: `ollama pull bge-m3` on that host.
- **[Config resolution degrades]** No `private.py` + no env ⇒ remote falls
  back to the template anchor (`localhost:8085/v1`) — the warmup would then
  probe the loopback origin and print "skipped: local endpoint is not
  ollama". → Correct-by-construction: the helper never hardcodes the
  current pin; the skip line is the honest signal.
- **[Local-but-not-loopback URL]** An instance addressing its own ollama
  by LAN IP or hostname (`http://10.x.x.x:11434/...`) is treated as remote
  and skipped even though the model physically lives on this box.
  → Workaround is documented: express the local pin as `localhost`
  in `src/private.py` (today's pin is). A LAN-address URL may equally
  point at another host, so the strict loopback rule is the safer
  default; the skip line names the host so the cause is obvious.
- **[Hung ollama server]** Version probe (5 s) and load timeout both hand
  back to the restart script; a hung server would break the app's embeds
  anyway (pre-existing condition, out of scope).

## Migration Plan

Single-commit change. On each host running the API (dev box, ka-ris):
`git pull` → the three template keys arrive with the repo (live configs
need no edit) → next `scripts/restart-api.sh` run prints the warmup line
and optionally pins the model. Deployment-local live `config/instance.yaml`
keeps working unchanged (manifest checks the shipped template only).
Operator must `ollama pull bge-m3` on ollama-pinned hosts if the load warns
`model not found`. Rollback: revert the commit — the script loses the
warmup block, the three ALIASES rows die with it, nothing else references
the module. No data, DB, or spec-external surface is touched.

## Open Questions

None — the one deferrable candidate (forwarding `keep_alive` on the app's
runtime embed calls) is consciously listed as a non-goal/follow-up, not an
open question: it does not change this change's specs or task breakdown.
