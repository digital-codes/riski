# Proposal

## Why

Environment knobs like `REMOTE_LLM_LOG`, `RISKI_ASK_PARALLEL` or
`RISKI_GROUNDING_TIMEOUT` carry their default values VERBATIM at every
call site (`os.getenv("REMOTE_LLM_LOG", "1")` in
`src/remote/__init__.py:219` and ~44 similar sites). Code and
`config/instance.yaml` therefore disagree on where a default lives:
the shipped config documents the value once, but the code repeats a
literal that can drift silently from the documented default (the
instanceConfig parity guard only watches the yaml file, not the code).
The owner rule (2026-12-29): default values are ALWAYS derived from a
corresponding `config/instance.yaml` setting and NEVER verbatim in
code.

## What Changes

- **Config-anchored default resolution**: every env-controlled knob's
  default value moves into `instanceConfig.DEFAULTS` (the single source
  of literals, parity-guarded against the shipped
  `config/instance.yaml`). Call sites resolve via new helpers instead
  of `os.getenv(<NAME>, <literal>)`; behavior (which value wins)
  stays: env override > config file > DEFAULTS.
- **Legacy env alias table**: non-`RISKI_<SECTION>__<KEY>` env names
  (`REMOTE_LLM_LOG`, `KG_APP_INTEGRATION`, `LEXICAL_STOP_TERMS_FILE`,
  `REMOTE_MAX_RETRIES`, `RISKI_STORY_*`, …) are mapped to
  `(section, key)` in one declared `ALIASES` table inside
  instanceConfig, so an env var keeps its name AND its
  config-side default.
- **New/extended config sections**: `remote` (llm_log, prompt_enforce,
  max_retries, base_delay, prompts_config, llm_log_path),
  `update` (grounding_timeout, phase_timeout, snapshot_dir, lock_file,
  gate_verify_fraction, pii-erasure knobs), `search` extension
  (facet_ttl, phrase_recall, chunk_recall, parallel_signals,
  ask_parallel), `telemetry` (timing flag).
- **Enforcement guard**: a unit test greps `src/` for verbatim
  `os.getenv` literal defaults outside a documented allowlist
  (bootstrap variables that must exist before config can be read:
  `RISKI_INSTANCE_CONFIG`, `RISKI_DATA_DIR`, `POSTGRES_URL`,
  `POSTGRES_RO_URL`, `RISKI_PG_ADMIN_DB`, `RIS_DATABASE_URL`,
  `SYSONE_TIMEOUT`) — the guard makes the rule durable instead of a
  one-off refactor.
- Kill-switch semantics, env names, and current effective defaults stay
  byte-compatible; no deployment environment change required.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `instance-config`: gains the env-default anchoring contract (alias
  table, resolution precedence, enforcement guard, bootstrap
  exceptions).

## Impact

- `src/instanceConfig.py` — ALIASES table + typed resolution helpers;
  new/extended `DEFAULTS` sections (yaml parity guard extends
  automatically).
- Migrated call sites: `src/remote/__init__.py`, `src/search/pgTimeline.py`,
  `src/search/pgHybridSearch.py`, `src/search/apiServer.py`,
  `src/search/graphModel.py`, `src/pgIntentRouter.py`, `src/timing.py`,
  `src/riskiUpdate.py`, `src/update/pgPiiMask.py`, `src/update/oparlUpdate.py`,
  `src/update/pgIngestGate.py`, `scripts/kgTopicStory.py`,
  `scripts/kgUpdateVerify.py`.
- `config/instance.yaml` — new sections/keys with the same effective
  defaults as today.
- Tests: alias resolution, precedence (env > file > DEFAULTS), shipped-yaml
  parity extension, allowlist guard; all 826 existing unit tests stay green.
- Deployment docs: README Setup bullet + config comment blocks updated.
