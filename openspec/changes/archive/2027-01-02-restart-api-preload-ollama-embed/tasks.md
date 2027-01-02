# Tasks

## 1. Config knobs (foundation for the helper)

- [x] 1.1 Add the three `remote` keys to `config/instance.yaml.template`
      (`ollama_preload: true`, `ollama_preload_timeout: 120`, `ollama_keep_alive: "-1"` — comment-style matching the neighbouring rows) and the three `ALIASES`
      rows in `src/instanceConfig.py` (`RISKI_OLLAMA_PRELOAD`,
      `RISKI_OLLAMA_PRELOAD_TIMEOUT`, `RISKI_OLLAMA_KEEP_ALIVE`). Verify:
      `python3 -c "import src.instanceConfig"` imports without the
      missing-required-key error and the completeness check passes.
- [x] 1.2 Extend the instanceConfig regression coverage for the new knobs:
      shipped-template parity picks them up automatically (run
      `src/tests/test_unit_instanceConfig.py::TestDefaults` style tests and the
      configAnchoredEnv parity tests) plus an alias-resolution test following
      the existing pattern (env value wins over file, template anchor applies
      with neither). Verify: `pytest src/tests/test_unit_instanceConfig.py`
      green and the verbatim-default guard
      (`test_no_verbatim_env_defaults_outside_allowlist`) still passes.

## 2. Ollama preload helper

- [x] 2.1 Implement `src/remote/ollamaPreload.py` (module docstring naming the
      change): lazy `src.remote` import for the resolved embedding config;
      `urllib.parse` origin derivation (base `.../v1` and full endpoint
      `.../v1/embeddings` shapes); LOCAL-host gate FIRST — loopback origin
      only (`localhost`, `127.*.*.*`, `::1`), otherwise one skip line and
      ZERO HTTP (cloud APIs and remote/shared ollama servers are never
      probed or loaded); then the `GET {origin}/api/version` detection probe
      (5 s) for loopback origins; `GET {origin}/api/ps` residency check with
      the `:latest`-
      normalized equality/prefix match; `POST {origin}/api/embed` load with
      `model`, minimal input, `keep_alive` (from `setting("remote",
      "ollama_keep_alive", env="RISKI_OLLAMA_KEEP_ALIVE")`) and the timeout
      knob; kill-switch via `flag()`; exactly one printed decision line per
      path (not-local skip / skip-not-ollama / already resident / loaded-and-pinned /
      unreachable / load-failed / disabled); CLI `main()` always exits 0. No
      `os.getenv` literals, no host-path literals. Verify:
      `pytest src/tests/test_unit_ollamaPreload.py` (next task) passes.
- [x] 2.2 Write `src/tests/test_unit_ollamaPreload.py` with mocked `requests`
      (monkeypatch the helper's namespace) covering each spec scenario: local
      ollama detection proceeds; remote (non-loopback, incl. a remote ollama
      URL) origin skipped with ZERO mocked HTTP calls; local non-ollama
      origin skipped after the probe; config
      degrade-to-anchor ends in the honest skip line; already-resident model
      sends no load; `/api/ps` unavailable falls back to the idempotent load;
      cold model load carries model + keep_alive knob and prints the pin line;
      model-missing load failure prints the named warning and still exits 0;
      unreachable ollama exits 0 with the warning; kill switch disabled = no
      HTTP. Verify: `pytest src/tests/test_unit_ollamaPreload.py` — all green
      hermetically (no network).

## 3. Restart script + docs

- [x] 3.1 Update `scripts/restart-api.sh`: resolve `PYTHON` before anything
      else (unchanged expression), `cd "$REPO_DIR"` before the warmup, and run
      `"$PYTHON" -m src.remote.ollamaPreload || true` between the pkill sleep
      and the uvicorn start (echo a one-line header "Preloading ollama
      embedding model (if applicable)..."). Verify: `bash -n
      scripts/restart-api.sh` clean, and a scripted dry check that the warmup
      block sits after pkill/sleep and before the `setsid` line.
- [x] 3.2 Sync docs: `API.md` restart flow (one sentence — the restart now
      preloads a locally served ollama embedding model, skipped for other
      backends); README deployment bullet hosting the restart script mention;
      README `remote` config table already commented via template — only add
      prose if the README lists remote knobs explicitly. Verify: the
      documented behavior reads exactly as implemented (run the two doc
      greps for "preload"/"restart-api" and re-read the touched lines).

## 4. Integration verification

- [x] 4.1 Run the related unit suites together:
      `src/tests/test_unit_ollamaPreload.py`, `src/tests/test_unit_instanceConfig.py`,
      and the guard-bearing suites (verbatim-default + TestPathLiteralGuard)
      via the full unit sweep. Verify: sweep green except the known
      pre-existing env-gap failures (todo §29 v5 calendar test still fails
      identically on pristine origin/main).
- [x] 4.2 Live evidence on this box (embedding pinned to local ollama):
      run `./scripts/restart-api.sh`; expect the warmup decision line before
      the "Starting API" line (either "already resident" — the model is
      currently loaded per `ollama ps` — or "loaded and pinned"), a healthy
      `/health` response, and with the not-resident variant repeated after
      `ollama stop bge-m3:latest`: the "loaded and pinned" line plus
      `ollama ps` showing the model resident with the `-1` pin (no 5-minute
      countdown). Verify: script output lines + `ollama ps` captures recorded
      in the change's task-done note.

      DONE 2027-01-02 — cold case: `ollama stop bge-m3:latest` (empty ps) →
      `./scripts/restart-api.sh` printed `loaded and pinned: bge-m3:latest
      (keep_alive=-1)` BEFORE the "Starting API" line, `ollama ps` UNTIL
      Forever (no 5-minute countdown), `/health` → `{"status":"ok"}`.
      Resident case: repeat run printed `already resident: bge-m3:latest
      (until 2319-04-14T17:32:…) — no load issued`. Shebang syntax check
      `bash -n` clean; warmup block sits between pkill/sleep and `setsid`.

## Workflow follow-up

- Sync `docs/todo.md` (strike/rewrite any items this change completes or
  invalidates; register the operator follow-up for ollama-pinned hosts:
  `ollama pull bge-m3` if the load ever warns "model not found").
- Archive the change after the project's review requirements are satisfied
  and verify the archived result.
