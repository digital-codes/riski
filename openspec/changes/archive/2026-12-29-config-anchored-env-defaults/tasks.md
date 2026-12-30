# Tasks

## 1. instanceConfig: aliases + helpers + anchors

- [x] 1.1 Add `ALLOWED_ENV_BOOTSTRAP`, `ALIASES` (legacy name →
      (section, key)) and helpers `flag(section, key, env, ...)` /
      `setting(section, key, env, ..., cast=None)` with env > file >
      DEFAULTS resolution on the merged view (env layer read live;
      merged view per `section()` cache + `clear_cache()`) — verify:
      unit tests: alias resolution, env wins over file, DEFAULTS anchor
      when both unset, cast int/float raises on garbage like
      `int(os.getenv())` did.
- [x] 1.2 New DEFAULTS sections `remote`, `update`, `telemetry`,
      `stories` + extended `search` (facet_ttl, phrase_recall,
      chunk_recall, parallel_signals, ask_parallel, kg_app_integration,
      stop_terms_file, meeting_web_url_file) with TODAY'S effective
      defaults as anchors; mirror in `config/instance.yaml` — verify:
      shipped-yaml parity tests (both) green, doc-comment crosscheck
      grep finds every new key.
- [x] 1.3 README config bullet + instanceConfig module docstring quote
      the anchoring rule and the alias table — verify: grep crosscheck
      (REMOTE_LLM_LOG doc references its anchor).

## 2. Migrate call sites leaf-first

- [x] 2.1 telemetry/timing + remote: `timing.py` (RISKI_TIMING),
      `remote/__init__.py` (`REMOTE_LLM_LOG`, `REMOTE_PROMPT_ENFORCE`,
      `REMOTE_MAX_RETRIES`, `REMOTE_BASE_DELAY`, EMBED_DIM via
      `remote.embed_dim`; `REMOTE_LLM_LOG_PATH` + `RISKI_PROMPTS_CONFIG`
      via anchored paths) — verify: unit tests pin effective default
      values to the golden literals (llm_log on, enforce off, retires 3,
      delay 1.0, embed_dim 1024) and env override wins.
- [x] 2.2 search knobs: `pgHybridSearch.py` (parallel_signals,
      phrase_recall, chunk_recall, facet_ttl, stop_terms_file),
      `pgTimeline.py` (ask_parallel, stop/meeting path fallback users),
      `graphModel.py` (meeting_web_url_file), `apiServer.py`
      (kg_app_integration), `pgIntentRouter.py` (_parallel_enabled) —
      verify: existing kill-switch unit tests green unchanged (they keep
      monkeypatching the same env names); new alias-anchor tests.
- [x] 2.3 update/stories: `riskiUpdate.py` (grounding_timeout,
      phase_timeout, lock_file, snapshot_dir), `pgPiiMask.py` (erasure
      knobs incl. state/artifact paths), `oparlUpdate.py` +
      `pgIngestGate.py` (gate_verify_fraction), `scripts/kgTopicStory.py`
      (story knobs), `scripts/kgUpdateVerify.py` (snapshot dir) —
      verify: import-tree smoke test (every update/kg module imports
      via `.venv/bin/python`), effective-default parity assertions.
- [x] 2.4 Enforcement guard `test_no_verbatim_env_defaults`: scan src/ +
      scripts/ for verbatim `getenv("NAME", "literal")` outside
      `ALLOWED_ENV_BOOTSTRAP` — verify: guard passes post-migration and
      FAILS when a synthetic literal-default call site is added to a
      scratch module (test proves the guard bites).

## 3. Verification

- [x] 3.1 Full unit suite `.venv/bin/python -m pytest src/tests -m unit`
      green (baseline 826 passed / 1 skipped) plus the new resolution,
      parity and guard tests — verify: suite output recorded in the
      change notes.
- [x] 3.2 Behavioral spot check on the dev box: unset envs →
      `python -c "from src.remote import _llm_log_enabled; ..."` chain —
      each migrated knob resolves to today's effective default FROM the
      config anchor (print a knob table) — verify: knob table appended
      to the change tasks notes / report section in docs/llm-latency-report.md
      is NOT needed; record in commit message body instead.
- [x] 3.3 README Setup + config comment final crosscheck: every
      documented env name maps to an existing config key
      (`config_key_for_env`) — verify: crosscheck script/grep output in
      tasks notes; no stale env names.

## Workflow follow-up

- After 3.x: update `docs/todo.md`, then archive per OpenSpec
  discipline (docs crosscheck reported in the archive summary).

## Amendment tasks (2026-12-30, post-archival — all done)

- [x] 4.1 Enrichment phase dirs derive from the merged `paths` section
  (`src/riskiUpdate.py` data-dir block; same fix in
  `src/update/pgIngestGate.py::_md_dir` and `src/update/oparlUpdate.py`
  hash-drift md unlink). Evidence: preflight suite includes
  `test_phase_dirs_follow_instance_config_paths` (25 passed); live
  `--check` prints all dirs from the LF-instance yaml with no
  `RISKI_DATA_DIR` exported.
- [x] 4.2 Template split: tracked `config/instance.yaml` →
  `config/instance.yaml.template` (parity = DEFAULTS), live file
  git-ignored. Evidence: `git status` clean for the live config; guard
  `test_live_config_file_is_not_tracked`; two shipped-file tests and
  `configAnchoredEnv::test_repos_yaml_mirrors_defaults` retargeted to
  the template (suite: 105 related tests green).
- [x] 4.3 Docs/docstrings synced: instanceConfig module docstring,
  README (config table, data-root bullet, second-deployment paragraph),
  `docs/config-migration-2026-12-29.md`. Deployment procedure: copy the
  template, re-apply pins (recorded in `docs/todo.md` §22).
- [x] 4.4 Main spec `openspec/specs/instance-config/spec.md` synced with
  the amended scenarios (one data-dir contract + deployment-local live
  file).
