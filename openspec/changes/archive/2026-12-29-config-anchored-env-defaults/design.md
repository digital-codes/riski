# Design

## Context

~44 call sites across 13 modules carry verbatim `os.getenv(<NAME>,
<literal>)` defaults (inventory in tasks.md). instanceConfig already
provides the resolution machinery (`DEFAULTS`, env overlay
`RISKI_<SECTION>__<KEY>`, `section()`, shipped-yaml parity test), so the
refactor extends an existing, tested mechanism instead of inventing a
new one._owner decision: the shipped default must come from the config
file — meaning the configured-and-documented value — while call sites
hold no literals. The named-constants rule (repo AGENTS) already
requires exactly this for constants; this change extends it to env
knobs.

## Goals / Non-Goals

**Goals:**
- One source of literal defaults: `instanceConfig.DEFAULTS`, mirrored by
  `config/instance.yaml` (existing parity guard).
- Same env names, same effective defaults, same thread-safe cheap
  lookups; no deployment environment change.
- Durable enforcement: unit-suite guard that fails on new verbatim
  literal defaults outside the documented bootstrap allowlist.

**Non-Goals:**
- Renaming environment variables (deployments keep their envs).
- Replacing private.py / db-credential handling or the db_snapshot layer.
- Reworking `RISKI_SECTION__KEY` overlay semantics (they stay canonical).
- Centralizing MODULE-level constants that are not env-sourced
  (`_LISTWISE_SNIPPET_CHARS` etc. — covered by the named-constants rule,
  untouched here).

## Decisions

**1. Two resolution helpers in instanceConfig, both DEFAULTS-anchored.**
- `flag(section, key, env, env_alt=())` — boolean/enum knobs: truthy-set
  parsing identical to today's `{"1","true","yes","on"} /
  {"0","false","no","off"}` sets. Aliased truthy conventions must remain
  per-knob because a few existing knobs allow "0"/"false"/"no"/"off" and
  one (`KG_APP_INTEGRATION`) compares `== "1"` — the helper normalizes
  ON a per-call basis to the knob's documented parsing (default: the
  four-value truthy set; `KG_APP_INTEGRATION` migrates to the standard
  set — a documented micro-behavior relaxation, see Risks).
- `setting(section, key, env, env_alt=(), cast=None)` — string/number
  knobs; `cast=int/float` applied after resolution (env string → number
  exactly as `int(os.getenv(...))` does today, including raising on
  garbage — same failure shape).
Both helpers read the ALREADY-MERGED view (DEFAULTS ⊕ yaml file ⊕
`RISKI_*__*` overlay), then apply the Aliases env vars on top in env-first
order. Cache semantics reuse `section()`'s existing cache + `clear_cache()`
(needed by tests; env changes between calls keep working because the
env layer reads live `os.environ`).

**2. `ALIASES = {ENV_NAME: (section, key)}` table** — one dict in
instanceConfig listing every legacy env name (REMOTE_*, KG_*,
RISKI_STORY_*, …) with its config target. `config_key_for_env(name)`
exposes it for the enforcement guard and for documentation generation.
New-style `RISKI_<SECTION>__<KEY>` needs no entry (already config-bound).

**3. Section map for the new anchors** — extends existing `search`,
adds `remote`, `update`, `telemetry`:

| env var (today) | anchor |
|---|---|
| REMOTE_LLM_LOG / REMOTE_PROMPT_ENFORCE / REMOTE_MAX_RETRIES / REMOTE_BASE_DELAY / RISKI_PROMPTS_CONFIG / REMOTE_LLM_LOG_PATH | `remote.llm_log`, `remote.prompt_enforce`, `remote.max_retries`, `remote.base_delay`, `remote.prompts_config`, `remote.llm_log_path` |
| RISKI_PARALLEL_SIGNALS (2 sites) , RISKI_PHRASE_RECALL, RISKI_CHUNK_RECALL, RISKI_ASK_PARALLEL | `search.parallel_signals`, `search.phrase_recall`, `search.chunk_recall`, `search.ask_parallel` |
| RISKI_FACET_TTL | `search.facet_ttl` |
| RISKI_TIMING | `telemetry.timing` |
| KG_APP_INTEGRATION | `search.kg_app_integration` |
| RISKI_GROUNDING_TIMEOUT, RISKI_PHASE_TIMEOUT, RISKI_UPDATE_LOCK, RISKI_SNAPSHOT_DIR, RISKI_GATE_VERIFY_FRACTION | `update.grounding_timeout`, `update.phase_timeout`, `update.lock_file`, `update.snapshot_dir`, `update.gate_verify_fraction` |
| RISKI_PII_ERASURE, RISKI_PII_ERASURE_APPLY, RISKI_PII_ERASURE_NO_LLM, RISKI_PII_ERASURE_MAX_FILES, RISKI_PII_ERASURE_TIMEOUT, RISKI_PII_ERASURE_STATE_PATH, RISKI_PII_ERASURE_ARTIFACTS_DIR | `update.pii_erasure.*` |
| RISKI_STORY_LLM_SLEEP, RISKI_STORY_LLM_RETRY_SLEEP, RISKI_STORY_OLC_FALLBACK, RISKI_STORY_DI_FALLBACK, RISKI_STORY_DI_MODEL | `stories.llm_sleep`, `stories.llm_retry_sleep`, `stories.olc_fallback`, `stories.di_fallback`, `stories.di_model` |
| LEXICAL_STOP_TERMS_FILE, MEETING_WEB_URL_FILE | `search.stop_terms_file`, `search.meeting_web_url_file` |
| EMBED_DIM/EMB_DIM (remote `_get`) | `remote.embed_dim` |

Inline path-literal defaults in modules (e.g. `DEFAULT_STOP_TERMS_FILE`)
STAY in their modules as module constants, but the module now reads
`search.stop_terms_file` (DEFAULTS anchor = the same path constant),
so `os.getenv("LEXICAL_STOP_TERMS_FILE", ...)` disappears.

**4. Allowlist guard** — `test_no_verbatim_env_defaults` scans all
`src/**/*.py` and `scripts/**/*.py` (excluding tests) with a regex for
`getenv("NAME", "literal")` and fails on any name outside
`ALLOWED_ENV_BOOTSTRAP = {RISKI_INSTANCE_CONFIG, RISKI_DATA_DIR,
POSTGRES_URL, POSTGRES_RO_URL, RISKI_PG_ADMIN_DB, RIS_DATABASE_URL,
SYSONE_TIMEOUT}` — the bootstrap/credential/foreign-endpoint exemptions
declared in the spec. The allowlist lives in instanceConfig (source of
truth) and `None`-default reads (`os.getenv("X")`) are not hits — they
carry no literal to anchor. Alternative rejected: a ruff custom lint —
heavier than a 25-line test with the same effect.

**5. Migration order = leaf-first.** Telemetry/timing + remote (self
contained), then search knobs, then update/pii/stories, then the
allowlist guard LAST (it must pass only when all call sites migrated).

## Risks / Trade-offs

- [KG_APP_INTEGRATION parsing change `== "1"` → truthy-set] → today
  `KG_APP_INTEGRATION=true` would DISABLE the integration (treated as
  off) — clearly unintended; the standard truthy set fixes it. Deployment
  uses only "1"/unset today (verified in llm logs/ops docs).
- [Cache staleness: helpers cache the merged view] → identical to
  today's `section()` behavior; tests use `clear_cache()` like the
  existing instance-config tests; scripts reading envs after config
  edits re-run fresh processes.
- [Call sites resolving at import time vs call time] → only
  `riskiUpdate.py` module-level paths (`DATA_DIR`, `SNAPSHOT_DIR`,
  `LOCK_FILE`) resolve at import; helpers return live values, so
  module-level constants switch to lazy accessor functions where the
  value can change (unit tests assert both shapes). Risk: an import-time
  read misses a very-late env var — same as today, no regression.
- [Parity guard breadth] — DEFAULTS new sections must exist in the
  shipped yaml (existing parity test extends automatically); two files
  to touch per new knob, but that is exactly the documented rule.

## Migration Plan

1. instanceConfig: ALIASES + helpers + new DEFAULTS/yaml keys (parity
   guard green).
2. Migrate modules leaf-first; each group lands with its resolution
   tests; effective defaults asserted equal to the pre-migration
   literals (golden values table in the tests).
3. Add the allowlist guard; suite green.
4. Rollback = revert commit (no config/env migration on hosts needed;
   old envs keep working throughout).

## Amendment design notes (2026-12-30)

- Why no text literals for the phase dirs in riskiUpdate: the loader
  (`_build_config`) already encodes the full precedence chain; deriving
  the orchestrator dirs from `section("paths")` reuses one chain instead
  of maintaining a second one. `DATA_DIR` stays as a report-only env
  mirror (the contract message mentions it).
- Why the template split keeps `DEFAULT_CONFIG_PATH = config/instance.yaml`:
  resolution semantics unchanged — only what git tracks changes. A
  missing live file resolves pure DEFAULTS (loader handles it today).
- Alternatives rejected: (a) new follow-up change — rejected per owner
  instruction ("amend the archived change"); (b) making
  `DEFAULT_CONFIG_PATH` fall back to the template — wrong, a template
  must never be loaded as runtime config.

## Open Questions

(None — scope fixed by the owner rule; knob inventory validated by grep.)
