# Config migration — env-knob defaults anchored in config/instance.yaml.template

Date: 2026-12-29
Change: `openspec/changes/config-anchored-env-defaults/`

Rule (39 keys: 7 search, 8 remote, 2 telemetry, 17 update, 5 stories): environment-controlled knobs no longer carry verbatim literal
defaults at call sites. Each default lives in
`src/instanceConfig.py::DEFAULTS` (mirrored by `config/instance.yaml.template`)
and resolves via `flag()` / `setting()` with the precedence
env variable > config file > DEFAULTS anchor. Legacy env names are
declared in `ALIASES` (same section, key); `config_key_for_env()`
documents the mapping. A unit-suite guard fails on any new verbatim
`os.getenv` / `os.environ.get` literal default outside the bootstrap
allowlist.

## New keys (38) — exactly

### search (7, section extended)

| key | env | default | resolves in |
|---|---|---|---|
| `search.parallel_signals` | `RISKI_PARALLEL_SIGNALS` | true | hybrid recall fan-out (pgHybridSearch, pgIntentRouter) |
| `search.phrase_recall` | `RISKI_PHRASE_RECALL` | true | quoted-phrase kill switch (pgHybridSearch) |
| `search.chunk_recall` | `RISKI_CHUNK_RECALL` | true | chunked-content kill switch (pgHybridSearch) |
| `search.ask_parallel` | `RISKI_ASK_PARALLEL` | true | ask-path pool kill switch (pgTimeline) |
| `search.kg_app_integration` | `KG_APP_INTEGRATION` | true | apiServer rollout flag |
| `search.facet_ttl` | `RISKI_FACET_TTL` | 600.0 | facet cache TTL (pgHybridSearch) |
| `search.state_token_max_age` | `STATE_TOKEN_MAX_AGE` | 604800 | thread state token age (kgFollowups) |

### remote (8, section new)

| key | env | default | resolves in |
|---|---|---|---|
| `remote.llm_log` | `REMOTE_LLM_LOG` | true | prompt-call debug log switch (src/remote) |
| `remote.prompt_enforce` | `REMOTE_PROMPT_ENFORCE` | "" (soft) | prompt-registry enforcement ("" = soft, "strict") |
| `remote.max_retries` | `REMOTE_MAX_RETRIES` | 3 | chat retry budget |
| `remote.base_delay` | `REMOTE_BASE_DELAY` | 1.0 | chat retry backoff base (s) |
| `remote.embed_dim` | `EMB_DIM` / `EMBED_DIM` | 1024 | embedding dimension fallback (private.py wins) |
| `remote.reasoning_effort` | `REMOTE_REASONING_EFFORT` | "" (omit) | mistral reasoning_effort hint (private.py wins) |
| `remote.llm_log_path` | `REMOTE_LLM_LOG_PATH` | null → `log/llm_debug.log` | debug-log path (null = derived repo path) |
| `remote.prompts_config` | `RISKI_PROMPTS_CONFIG` | null → `config/instruction_prompts.json` | prompt registry path (null = derived) |

### telemetry (1, section new)

| key | env | default | resolves in |
|---|---|---|---|
| `telemetry.timing` | `RISKI_TIMING` | false | `@timed` stage timing logger (src/timing) |
| `telemetry.api_trace` | `RISKI_API_TRACE` | false | apiServer request tracing (apiTrace) |

### update (17, section new)

| key | env | default | resolves in |
|---|---|---|---|
| `update.snapshot_dir` | `RISKI_SNAPSHOT_DIR` | /mnt_ai/data/riski/snapshots | riskiUpdate + kgUpdateVerify + db_snapshot default |
| `update.lock_file` | `RISKI_UPDATE_LOCK` | /tmp/riski-update.lock | riskiUpdate run lock |
| `update.summary_log` | `RISKI_SUMMARY_LOG` | results/update_summary.jsonl | run summary JSONL (repo-relative) |
| `update.grounding_timeout` | `RISKI_GROUNDING_TIMEOUT` | 10800 | grounding phase deadline (s) |
| `update.phase_timeout` | `RISKI_PHASE_TIMEOUT` | 7200 | per-phase deadline (s) |
| `update.gate_verify_fraction` | `RISKI_GATE_VERIFY_FRACTION` | 0.01 | pgIngestGate drift-check fraction |
| `update.gate_verify_fraction_crawl` | `RISKI_GATE_VERIFY_FRACTION` (same env) | 0.0 | oparlUpdate inline rehash pass (0 = off, historical) |
| `update.import_workers` | `RISKI_IMPORT_WORKERS` | 4 | pgGen import pool |
| `update.chunk_hard` | `RISKI_CHUNK_HARD` | 8000 | pgChunks hard limit (teaser ceiling anchor) |
| `update.pii_erasure_enabled` | `RISKI_PII_ERASURE` | true | erasure stage on/off |
| `update.pii_erasure_apply` | `RISKI_PII_ERASURE_APPLY` | true | false → derive only, no writes |
| `update.pii_erasure_no_llm` | `RISKI_PII_ERASURE_NO_LLM` | false | true → spaCy+guards only |
| `update.pii_erasure_max_files` | `RISKI_PII_ERASURE_MAX_FILES` | 250 | per-run cap (deferred rolls over) |
| `update.pii_erasure_timeout` | `RISKI_PII_ERASURE_TIMEOUT` | 5400 | per-table-pass deadline (s) |
| `update.pii_erasure_state` | `RISKI_PII_ERASURE_STATE` | tmp/pii_redact/backfill_watermark.json | watermark file (repo-relative) |
| `update.pii_erasure_artifacts` | `RISKI_PII_ERASURE_ARTIFACTS` | results/pii_erasure_updates | change CSVs + stats root (repo-relative) |

### stories (5, section new)

| key | env | default | resolves in |
|---|---|---|---|
| `stories.llm_sleep` | `RISKI_STORY_LLM_SLEEP` | 1.5 | pause between LLM calls (s) |
| `stories.llm_retry_sleep` | `RISKI_STORY_LLM_RETRY_SLEEP` | 20.0 | pause after LLM failure (s) |
| `stories.olc_fallback` | `RISKI_STORY_OLC_FALLBACK` | true | ollama.com fallback leg |
| `stories.di_fallback` | `RISKI_STORY_DI_FALLBACK` | true | deepinfra fallback leg |
| `stories.di_model` | `RISKI_STORY_DI_MODEL` | mistralai/Mistral-Small-3.2-24B-Instruct-2506 | deepinfra fallback model |

### pre-existing paths keys that gained env aliases (not new)

| key (existed) | env (new binding) |
|---|---|
| `paths.lexical_stop_terms_file` | `LEXICAL_STOP_TERMS_FILE` |
| `paths.meeting_web_url_file` | `MEETING_WEB_URL_FILE` |

## Deliberate behavior notes

- `RISKI_GATE_VERIFY_FRACTION` maps to TWO anchors (drift check 0.01,
  crawl-side inline pass 0.0) — the historical two-default contract is
  preserved; setting the env overrides both.
- `KG_APP_INTEGRATION` and the story fallbacks now parse the standard
  truthy set {"0","false","no","off"} (previously `== "1"` / narrow
  case-sensitive sets). No deployment relied on the difference.
- `RISKI_INGEST_GATE` stays an absence-sentinel enum switch ("" = gate
  on, "legacy" = off) like `RISKI_BM25_RECALL=0` — no default value to
  anchor; their config-key gates are already anchored.

Exempt from anchoring (plain `os.getenv` stays, allowlist
  `ALLOWED_ENV_BOOTSTRAP`): bootstrap identifiers `RISKI_INSTANCE_CONFIG`,
  `RISKI_DATA_DIR`; credentials `POSTGRES_URL`, `POSTGRES_RO_URL`,
  `RISKI_PG_ADMIN_DB`, legacy analysis-script pair `RISKI_USER` /
  `RISKI_PASSWORD`; foreign endpoints `RIS_DATABASE_URL`,
  `SYSONE_TIMEOUT`; absence-sentinel reads (`None`/`""` defaults) and
  existing config-backed gates (`search.bm25_recall` with the
  `RISKI_BM25_RECALL=0` hard block).

## Enforcement

`src/tests/test_unit_configAnchoredEnv.py::TestVerbatimEnvDefaultGuard`
greps src/ + scripts/ (tests excluded) for verbatim
`getenv`/`environ.get` literal defaults; only `ALLOWED_ENV_BOOTSTRAP`
names and absence sentinels pass. A new verbatim default outside the
allowlist fails the unit suite — add the knob to `DEFAULTS` + `ALIASES`
(and mirror it in `config/instance.yaml`) instead.
