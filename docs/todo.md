# Project todo — unfinished items

> Working list of open items, checked by the agent on every session start
> (see root `AGENTS.md`): if this list is non-empty, ask the user whether
> to handle items. Every completed change must sync this list before
> archiving (strike items or update their state). Newest evidence/commands
> per item; keep entries thorough enough to resume cold.

## 33. kg store PostgreSQL cutover — change `kg-store-postgres-cutover`
##      DONE 2027-01-02 (implemented + archived in-repo; deployment
##      backfill COMPLETED on ka-ris with the gate-v2 revision)

- **What**: the kg extraction pipeline no longer uses the SQLite
  prototype store (`results/kg_statements.sqlite`). `src/kg/kgStore.py`
  is rewritten as the typed **PostgreSQL store** over the existing
  `kg_*` tables (cached oparl-key → sid resolution, upsert-only writes
  with `lock_timeout 10s`, per-stage cursors via `record_stage_run`,
  grounding materialization via `upsert_grounding`, unified-store tag
  publisher wired to `pgTagMgr.TagManager`). All 16 kg stage/CLI
  modules were ported off `sqlite3`; `kgIdentify`/`kgChains`/
  `kgProtocols`/`kgAbstimmung` record their own `kg_ingestion_runs`
  cursor rows; `kgStatements` materializes `kg_groundings` in place;
  the tag stage writes the unified store directly (one publish per
  (doc, tag), first-wins). The chain (`scripts/kgUpdateVerify.py`) lost
  its migrate phase and the SQLite store-backup step (the kg layer is
  covered by the run's pg_dump snapshot). `kgMigrate` survives as the
  legacy backfill: `--import-sqlite` imports the retired store
  VERBATIM (import, never regenerate — real `pairs.status`/`pre_stage`,
  doc-level statements, verify_note) with the cutover gates
  (source-scoped per-table counts, per-status distributions, and the
  frozen golden sample: ~10 statement-bearing pairs selected
  deterministically BEFORE the apply, compared field-by-field
  afterwards, JSON canonical).
- **Data incident (dev DB, resolved in-session)**: a careless manual
  cleanup removed `kg_file_meta` rows with `chunk_count = 3` corpus-wide
  (the fixture teardown had intended only its two explicit file sids).
  Fully restored the same session by re-deriving the producer scope:
  every `kg_pair_documents.file_sid` missing from `kg_file_meta` was
  re-inserted with its `File_chunks` count (the same query `kgIdentify`
  uses) — 1,596 rows restored, table back to 28,013 rows, values
  verified against the chunk counter on samples. Lesson wired into the
  backfill fixture teardown: explicit file sids only, plus a round-trip
  guard that fails loudly instead of leaving leftovers.
- **Evidence**: unit sweep 903 passed / 1 skipped / 1 failed — the one
  failure is the PRE-EXISTING calendar-dependent
  `test_unit_pgIntentRouter.py::TestLiveDb::test_month_without_year_
  resolves_current_year` (todo §29 v5 note, fails identically on
  pristine origin/main). New suites green: `test_unit_kg_store.py`
  (legacy + pg store, 18), `test_unit_kg_cutover_ports.py` (17),
  `test_unit_kg_chains.py` (3, SqliteStore fixtures). RW-gated
  integration suites green with `RW_USER=dev RW_PWD=dev` exported:
  `test_integration_kg_migrate_backfill.py` (2 tests: freeze-then-land
  + tamper-gate + idempotent restore),
  `test_integration_kg_migrate_tags.py` (tag phase), grounding gates.
  Live smokes on the dev DB: identify resume + protocols/abstimmung
  verdict scans + chains (256 chains, 240 role outcomes merged via the
  priority gate) + `kgStats`/`kgExport` read CLIs +
  `kg_ingestion_runs` cursors recorded by the stages themselves.
- **Operator runbook (ka-ris deployment host)** — steps 1–3 DONE
  2027-01-02 (pull + preflight, snapshot, dry-run freeze + apply with
  `cutover gate ok`); steps 4–5 remain operator-side. Full migration
  reference: **`docs/kg-sqlite-migration.md`**; short form:
  1. ~~Pull this revision; `python3 src/riskiUpdate.py --check
     --phases grounding` (preflight green).~~ DONE
  2. Take a pre-run pg snapshot (standard `riskiUpdate` does it; for a
     manual run: the shared snapshot helper).
  3. Ensure NO kg chain/stage is running, then:
     `python3 -m src.kg.kgMigrate --import-sqlite` (dry-run: freezes
     `results/kg_backfill_golden_sample.json` — review it) then
     `python3 -m src.kg.kgMigrate --import-sqlite --apply`.
     Acceptance: `cutover gate ok: statuses={...} historical-surplus={...}`
     printed — per-status distribution equals the SQLite source (this
     REPAIRS the historical all-`identified` import), every source row
     landed verbatim, `golden_problems: []`, historical pre-cutover
     rows reported-and-retained, sqlite file hash unchanged.
  4. Run the full pipeline once (`python3 src/riskiUpdate.py`): expect
     the kg phases to complete WITHOUT a migrate phase, previously
     extracted pairs skipped without re-billing the deepinfra endpoint,
     and per-table row deltas only on genuinely new pairs.
  5. Archive cold with the hash anchor — a pre-backfill file md5 was
     never captured separately on the hosts; the recorded pre-state is
     the frozen golden manifest (proven unchanged since the freeze by
     the manifest-identity check, `docs/kg-sqlite-migration.md` §6):
     ```bash
     md5sum results/kg_statements.sqlite \
         > results/kg_statements.sqlite.retired-<date>.md5
     mv results/kg_statements.sqlite \
        results/kg_statements.sqlite.retired-<date>
     ```
     (never delete; the manifest + gate JSONs stay as evidence).
- **Deployment finding 2027-01-02 13:16 (ka-ris, gate v1 apply)**: the
  first production apply LANDED everything (tag gate 1075/1075 with
  `new_rows: 0`, grounding gate 6869 `failures: 0`, per-status repair
  landed) but failed the v1 gate semantics on a pre-populated kg
  layer: (a) SQLite ISO-timestamp `meeting_date` vs pg DATE day
  precision, (b) historical pre-cutover rows beyond the current source
  file (author statements, older statements/crosschecks/pair
  documents), (c) first-wins-stale staged tag confidences. FIXED
  in-repo (gate v2: deficit-strict counts + pre-run pg freeze in the
  manifest exposing historical rows + day-precision compare +
  `TagManager.add_tags(refresh=True)` value re-publish; selection is
  cross-host deterministic — the dev dry-run picked the SAME 10 pairs).
  **COMPLETED 2027-01-02 13:37 (ka-ris, gate-v2 apply)**: 
  `cutover gate ok: statuses={'identified': 71, 'statements': 8312}
  historical-surplus={pair_documents: 55, pair_links: 24, statements:
  7784, crosschecks: 1333}` — ledger cold-repair landed, every source
  row verbatim, tag gate 1075/1075 with in-place re-publish
  (`kg_tags_new_rows: 0`), grounding gate 6,869 `failures: 0`,
  sqlite file untouched. Remaining operator steps: the full pipeline
  run (steps 4 above — the one-snapshot-per-run amendment rides this
  run: `[snapshot] run snapshot adopted` in the `[kg]` stream, no second
  dump) and the cold archival (step 5).
- **Rollback**: revert the commit + restore the pre-run pg snapshot;
  the SQLite file stays untouched throughout (the old single-store
  path is one revert away).
- **Cost notes**: zero LLM cost for the backfill itself (model-free);
  the statements stage post-cutover resumes from `kg_pairs.status` —
  the SQLite source carried 8,383 pairs (8,312 extracted at
  `statements`, 71 pending at `identified`) while the pre-backfill pg
  `kg_pairs` layer held 8,400 rows ALL at `identified` (the historical
  import hardcodes the status). RESOLVED by the completed backfill:
  the ledger now governs (71 pending + new pairs only, no re-billing).
  The ~17 pg-resident pairs without a SQLite source row keep
  `identified` (live-delta adds) and re-extract normally.

## 20. env knobs default from config — change
##      `config-anchored-env-defaults` — DONE 2026-12-29 (archived)

- **What**: owner rule — env-controlled knobs (REMOTE_LLM_LOG,
  RISKI_GROUNDING_TIMEOUT, …) must never carry verbatim literal defaults
  at call sites; defaults live in `instanceConfig.DEFAULTS` (mirrored by
  `config/instance.yaml`), resolved via `flag()`/`setting()` with legacy
  env names declared in `ALIASES`.
- **Evidence**: 10/10 tasks done; unit suite 837 passed / 1 skipped.
  ~40 call sites migrated (remote, telemetry, search switches incl.
  ask pool, update orchestrator, pii erasure, stories, pgGen workers,
  pgChunks teaser ceiling, thread-token age); enforcement guard
  (`test_no_verbatim_env_defaults_outside_allowlist`) greps src/ +
  scripts/ for verbatim `getenv`/`environ.get` defaults outside
  `ALLOWED_ENV_BOOTSTRAP` and fails the suite. Two deliberate notes
  documented in design/tasks: `RISKI_GATE_VERIFY_FRACTION` maps to TWO
  anchors (drift check 0.01, crawl-side inline 0.0 — historical
  two-default contract preserved); `KG_APP_INTEGRATION` /
  `RISKI_STORY_*_FALLBACK` now parse the standard truthy set (relaxed
  from `== "1"` / narrow sets — None of today's deployments rely on the
  difference). Bootstrap/credentials exempt (`RISKI_INSTANCE_CONFIG`,
  `RISKI_DATA_DIR`, POSTGRES_*, `RISKI_USER`/`RISKI_PASSWORD` legacy
  analysis scripts, `RIS_DATABASE_URL`, `SYSONE_TIMEOUT`).
- **Full migration list**: `docs/config-migration-2026-12-29.md`
  (39 keys: 7 search, 8 remote, 2 telemetry, 17 update, 5 stories —
  incl. late catches `RISKI_API_TRACE` (variable-based getenv in
  apiTrace), `RISKI_CHUNK_HARD`, `RISKI_IMPORT_WORKERS`,
  `STATE_TOKEN_MAX_AGE`; absence-sentinel switches
  `RISKI_INGEST_GATE` / `RISKI_BM25_RECALL` stay un-anchored by
  design). Spec deltas synced to `openspec/specs/instance-config/`;
  suite 837 passed / 1 skipped at archive time.

## 19. interactive `/ask` latency: change `ask-parallel-recall` — DONE
##      2026-12-29 (archived; probe → model-dependent verdict)

- **Evidence**: change implemented (12/12 tasks; unit suite 826 passed /
  1 skipped, incl. 3 hermeticity fixes to `test_unit_remote.py` — the
  operator's private.py mistral-5 config made temperature tests
  environment-dependent). Probe history in
  `docs/llm-latency-report.md` (baseline + re-measure + update sections):
  (a) 13:59 A/B on mistral-small — sharding regressed (+0.4..+2.5 s),
  prewarm-addressable gap ~0.4 s, production rerank→summary gap is
  frontend-dispatch time; (b) 15:05–15:11 probes after the chat model
  switch to `mistral-5-0-nano` (reasoning) — reasoning scales with
  candidate count (shard pt 193…1388 → ct 121…525; single call ct
  1381–1522), sharded wall 2.36 / 5.20 s vs 4.75 / 5.99 s single-call.
- **Shipped state**: `search.listwise_shards: 4` (model-dependent
  default; 1 for non-reasoning chat models — documented in the yaml
  comment, `instanceConfig.DEFAULTS` parity, README, spec delta);
  summary-context prewarm on (behavior-neutral, kill-switchable);
  kill switches `RISKI_SEARCH__LISTWISE_SHARDS` /
  `RISKI_ASK_PARALLEL=0`. Spec deltas synced to
  `openspec/specs/semantic-search/` + `openspec/specs/staged-results/`;
  docs/sync crosscheck green (README/search-weights/llm-latency-report,
  module docstrings).
- **Learning for /ask latency work**: the prewarm cannot move the
  production rerank→summary latency (frontend dispatch dominates);
  remaining /ask latency levers are endpoint-side (model/effort) or
  frontend-side. Tail risk: a single shard can reasoning-spiral and set
  the wall (1365 ct observed); candidate cap `REASONING_EFFORT=low`
  (todo §17).

## 1. kgModelSelect nemotron leg on live riski pairs — DONE 2026-12-03

- **Evidence**: `results/kg_model_selection.md` — nemotron leg on 6
  hidden live pairs (statuses temporarily reset to `identified`, then
  restored): 6/6 request + 6/6 response ok, field fill 0.708,
  15.0 s/pair, 0 fails; crosschecks all `passed` with SystemOne noul
  0.137–0.146 (verdict upserts refresh those 6 rows — evidence policy
  respected). Recommendation `nvidia/NVIDIA-Nemotron-3-Super-120B-A12B`
  consistent with the 2026-11-29 ristuning gate → flip evidence is
  complete; `openspec/changes/nemotron-import/` is ready to archive.

## 2. Cheap alternative to the SystemOne route for bulk usage

- **What**: `SYSONE_*` in `src/private.py` (`SYSONE_MDL="metis"`,
  `https://api.greenpt.ai/v1/systemone`) is the decision/verdict protocol
  used by `pgIntentRouter` (intent decoding — **per /ask query, bulk,
  expensive**), `kgTagSystemOne` (document tagging, nightly), the inline
  crosscheck verdicts, and `kgTune` diagnose. Operator 2026-12-03: it is
  expensive; find an alternative for bulk usage. **Limited sets of tests
  may keep using SystemOne** until the alternative lands.
- **Candidates to evaluate** (parity gates required: deterministic
  answers, same noul/choice semantics):
  - `OLC_SYSONE_*` ollama cloud `clef:27b-cloud` (same protocol, budget
    already in use for kg tagging).
  - local `d3:2b` ollama route (known: 24 s/doc, poor token packing —
    only viable if latency budget relaxed for batch jobs).
  - HF `HF_SYSONE` (`vllm-d3-GGUF`) — **rejected for kg** 2026-11-19:
    truncates states >512 tokens (`docs/kg-hf-evaluation.md`); revisit
    only with a chunk-and-aggregate wrapper.
  - a plain chat "verdict" prompt on a cheaper cloud model (lossy:
    loses the noul/choice score contract; needs a mapping layer).
- **Scope**: the intent router is the priority (bulk); kg tagging can
  follow. Do NOT touch the greenpt route for the diagnose/ccllm role.
- **Acceptance**: parity report on a labeled sample (intent labels +
  tagging confidences vs metis baseline), cost per 1k calls, latency;
  documented decision in `docs/` + config switch in `private.py`.

## 23. web2 rejects recent timestamp baselines with 401 — fix landed
##      2026-12-30 (operator: reset the baseline ONCE on the deployment
##      host; upstream ticket recommended)

- **Finding** (live probes 2026-12-30, reproducible from any host):
  `web2.karlsruhe.de/ris/oparl` entity collections (`papers`, `files`,
  `consultations`, …) return **HTTP 401** for `modified_since`/`
  created_since` URLs whose baseline is younger than **~7 days**
  (−8 d 200 / −7 d 401 boundary, measured live). Older baselines are
  served; body-level `created_since` and plain collections stay 200.
  Previously (12-28 run) the same URLs returned 200 → upstream change,
  no announcement. Portal itself was ALIVE while tested (200s, healthy
  clock; day-time outage reported separately by the operator).
- **Impact**: `fetch_json` swallows HTTP errors → "No data … skipping" →
  sync completes and ADVANCES the baseline → every change of the window
  is permanently lost; with the daily cron the hole rolls forward until
  the baseline ages past the horizon. The 2026-12-30 18:xx run already
  poisoned its baseline this way (collections 401-skipped, 2
  "new_downloads", baseline → ~21:0x Dec 30).
- **Fix (in-repo, commit after this entry)**: `oparlUpdate.py`
  `_resolve_fetch_window()` — called at the START of `crawl_oparl`
  (before the walk; sync failures keep the baseline): one cheap probe
  (`papers?modified_since=<baseline>&limit=1`); on 401 the fetch window
  widens to a clamped superset baseline (`now - horizon`, knob
  `oparl.filter_horizon_min_days` default 8, config-anchored in DEFAULTS
  + template) with a SECOND probe proving acceptance — if even the
  widened baseline 401s, the sync TERMINATES BEFORE any crawl with a
  named error (no silent windows). Tracking baseline / `latest_ts` /
  ledger stay at the REAL baseline; URLs + page-filter validation use
  the effective one. Future-dated baselines are fixed by the same
  mechanism (negative age → widen prepends the horizon; server rejects
  future with 401, known since oparl-endpoint-web2). Tests:
  `TestResolveFetchWindow` (8 cases) + source-level wiring guard;
  related suites 126 passed. Live-verdict: probe run against
  web2 printed the widening warning and the 2026-12-22 clamp.
- **Operator actions**: (1) pull this repo state on the deployment host.
  (2) ONE-TIME baseline repair — the poisoned 12-30 baseline is still
  tracked; run
  `.venv/bin/python src/riskiUpdate.py sync --last-date 2026-12-28T17:00:00`
  (or the last known GOOD crawl date) to re-fetch the lost window
  through the idempotent import (enrichment re-passes automatically per
  stage ledger). (3) Recommend to the RIS backend owner: 401 for
  sub-7-day baselines is undocumented and silently breaking incremental
  consumers (traceId-bearing ASP.NET error body). (4) Manual runs from
  an interactive ssh: use nohup/tmux — today's run died mid-PASS-1 when
  the ssh connection was reset ("Connection reset by peer"), which is
  the "fails after some time … unclear disconnect" second half of the
  symptom (cron environment unaffected).

## 21. riskiUpdate `--check` hang after last preflight line — fix
##      landed in-repo 2026-12-30 (operator: pull on deployment host +
##      confirm DB host config there)

- **Symptom**: on the ka-ris deployment host, `python3 src/riskiUpdate.py
  --check` printed all `[preflight] ok:` dir lines (last: `kg verify
  results dir`) then hung silently. Dev box unaffected.
- **Root cause**: NOT the DB connect. After the dir probes the
  preflight provisions the ingest-gate DDL (`_preflight_gate_problems`
  → `pgIngestGate.ensure_gate_ddl`); `ensure_columns` ran
  `ALTER TABLE "File" ADD COLUMN IF NOT EXISTS …` on EVERY call, and IF
  NOT EXISTS still queues an ACCESS EXCLUSIVE lock each time — it
  blocked behind a leaked **idle-in-transaction** reader of `"File"`
  (search-path `File_chunks` query, xact open >1 day). Worse, once an
  ACCESS EXCLUSIVE request is queued, every later share-lock grab on
  `"File"` blocks too (the queued AEL poisons the whole relation), so
  `ensure_view` hung the same way; hung preflight processes left MORE
  queued AEL backends behind. Dev box showed the identical hang on
  2026-12-30 (reproduced, traced via faulthandler).
- **Fixes in-repo**:
  - `src/update/pgIngestGate.py` `ensure_columns`: column presence is
    checked first (information_schema / pragma) — in the steady state
    no ALTER runs at all; and the DDL transaction
    `SET LOCAL lock_timeout = '10s'` so real contention fails fast with
    a named error instead of hanging. Same lock_timeout guard added to
    `ensure_view`.
  - `src/db/__init__.py`: also added `CONNECT_TIMEOUT = 30`
    (`connect_args`) to both `get_engine` branches — bounds the
    handshake of an unreachable DB host (deployment-specific).
  - Regression test `test_ensure_columns_steady_state_adds_no_column`
    (gate suite 13 passed; the rismdl-synced-names test failure is
    pre-existing env gap, fails on stashed HEAD too).
- **Ops unblock applied on the dev DB 2026-12-30**: terminated the
  stale idle-in-transaction backend (pid 920122) and the 5 zombie
  queued-AEL preflight backends via
  `db.get_engine(access_level=999, autocommit=True)` +
  `pg_terminate_backend` on `pg_locks` rows for `"File"`. `--check`
  completes in seconds afterwards (exit code then reflects the bare
  shell's missing env exports, as designed).
- **Operator actions on the deployment host**: (1) pull this revision;
  rerun `--check` — it must either pass or fail WITH a message, never
  hang. (2) If it fails with the lock timeout, find/kill the stale
  _idle in transaction_ session holding `"File"`:
  ```sql
  SELECT l.pid, a.state, now()-a.xact_start, a.query
  FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
  WHERE l.relation='"File"'::regclass ORDER BY l.granted;
  SELECT pg_terminate_backend(<pid>);  -- stale xact, not an active job
  ```
  (3) prevent recurrence server-side:
  `ALTER SYSTEM SET idle_in_transaction_session_timeout = '60min';`
- **Follow-up 2026-12-31 (horizon MOVED — knob widened)**: measured
  live 12-30: −8d OK / −7d 401; today (12-31 15:4x): −8.00d/−7.98d 401,
  −9d 200 (items 6/12/60 at 9/14/21d). The daily deployment run
  aborted BEFORE any crawl (by design; baseline preserved). Supplied
  fix: shipped default + deployment live config
  `oparl.filter_horizon_min_days: 8 → 10` (live override
  `RISKI_OPARL__FILTER_HORIZON_MIN_DAYS` also works without a pull).
  Verified live: tracked baseline 15:26 → widened 2026-12-21T16:04 with
  a 200 second probe → the run proceeds. Note: the horizon moves
  without upstream announcements — if the run aborts again with "even
  with the widened baseline", re-probe (orders: papers
  `modified_since=now-Nd`) and bump the knob; if NOTHING below
  ~30d resolves the endpoint is in a server-side incident (contact
  upstream; the abort protects the baseline).
- (4) verify the DB host config (`DB_HOST`/`POSTGRES_URL` env or
  `src/private.py` — NOT `config/instance.yaml`, which only carries
  paths) is reachable, else the new 30 s connect timeout at least
  reports the problem instead of hanging.

- **Follow-up 2026-12-30 (ocr/sums dir derivation)**: `riskiUpdate` took
  PDF_DIR/MD_DIR/SUMS_DIR from the bare `RISKI_DATA_DIR`-env-or-
  `/mnt_ai`-default and skipped the instance.yaml layer — a host whose
  `config/instance.yaml` pins `/mnt_cloud` paths got the enrichment
  phases on `/mnt_ai` unless RISKI_DATA_DIR was exported (the preflight
  "path contract clash" the host showed). Fixed: the dirs now derive
  from `section("paths")` (precedence: `RISKI_PATHS__*` >
  `RISKI_DATA_DIR` > config file > defaults) — same source as the
  crawler's json_dir; the clash check stays as a regression guard. Same
  bug class fixed in `pgIngestGate._md_dir` and
  `oparlUpdate`'s hash-drift md unlink. Regression test
  `test_phase_dirs_follow_instance_config_paths` (preflight suite 25
  passed). NOTE: `test_unit_instanceConfig.TestDefaults`
  (shipped-file-equals-DEFAULTS, 2 cases) failed on the old working
  copy — RESOLVED by the template split below; the local pins live in
  the now git-ignored `config/instance.yaml`.

## 24. `pgGen` ran the full crawl cache per update (deployment never
##      completed) — change `windowed-oparl-import` implemented
##      2026-12-31 (operator: pull on the ka-ris host + validate once)

- **Symptom**: deployment run stopped after "Found 106070 JSON files to
  process" (PASS 1 enumerates the ENTIRE json_dir every run — the
  crawl is windowed, the import was not); on the shared FUSE tree the
  run never completed (the 106k listing is hours of metadata traffic;
  the dev box merely tolerates it from fast local disk).
  `Collection filter capabilities: {}` and the download-gate counters
  are the healthy pre-crawl printout — unrelated.
- **Root cause**: `pgGen.main` re-derives everything from the whole
  corpus per run: pass1 (entity+URL maps), pass2 (geometry from value
  shapes). The DB already retains each entity's FULL raw payload in
  the `data` JSONB column, so an update needs only the crawl window
  plus DB-resolved closures.
- **Fix (change windowed-oparl-import, in-repo)**: window scope by
  default — `syncIncremental` passes the crawl's own written-file
  list (`save_json` capture) to `pgGen.main(window_files=[...])`;
  `pgGenUrlResolver.WindowResolver` materializes references outside
  the window from the DB payloads (recursive embedded registration,
  newer-modified-wins), `url_to_key` therefore classifies geometry as
  legacy; anti-shrink guard `_drop_conflicting_window_scalars` keeps
  the realized link DDL authoritative; misses counted loud
  (`import.miss_budget`). Kill switch `RISKI_PGEN_IMPORT_SCOPE=legacy`
  (also the CLI/bulk path: window scope without a window list runs
  the full listing without seeding). Fixture wall-clock: 5k-file
  legacy pass1 2.23 s vs window 0.001 s (~1572×). Tests:
  `test_unit_pgGenWindowImport.py` (8) + `integration
  test_integration_pgGenWindowImport.py` (guards live-DB run: window
  import never enumerates the cache) + updated
  syncIncremental/scope wiring tests; unit suites green in both
  interpreters (840 passed 3.12).
- **Operator procedure on the ka-ris host**: (1) pull → (2) run
  `python3 src/riskiUpdate.py` (window import now the default; PASS 1
  must print "Found N JSON files" with N = this run's window, NOT
  106k) → (3) confirm the run COMPLETES end-to-end and record the
  durations in `results/update_summary.jsonl`. If reference misses
  appear over `import.miss_budget`, the log names them (no silent
  link loss); a one-off legacy full import backfills anything.
- **Deployment outcome 2026-12-31 (incident closed)**: live run on
  vmd98182 completed the windowed import — PASS 1 processed the window
  file set (100 items vs the historical 106,070 listing), FK/
  association resolution populated the link families, `Person
  privacy: ENCRYPTED (privacy mode)`, "Incremental sync finished
  successfully", baseline advanced. The run's final crash was ANOTHER
  share hiccup (FUSE stale file handle on the report at the very END
  — after every phase had succeeded), fixed in-repo
  (`d288231`: resilient report writer with local fallback) plus the
  snapshot retention policy (`eace718`: pre-run dump deleted after
  successful sync) and the deployment findings (`0a161ab`: DB-seeded
  table set + privacy enforcement) — `riskiUpdate` after these fixes
  is expected to exit 0 through the report render.
- **DONE 2026-12-31 (deployment)**: `person_privacy_migrate` completed
  on the ka-ris DB — snapshot
  `/mnt_cloud/…/snapshots/riski2_2026-12-31_1441.dump`, 720 names
  encrypted into `Person_meta`, 35 skipped (no display name), 755
  `Person.data` JSONB records redacted, legacy columns
  `name/givenname/familyname` DROPPED. The last pre-cutover artifact on
  this DB is retired; `person_privacy_mode()` resolves True naturally
  now. ✓ Post-check for the next update run: `Person privacy: ENCRYPTED
  (privacy mode)` (not ENFORCED).
- **First live run (update_report_2026-12-31_1112) — fixed in-repo**
  (commit `0a161ab`): (a) `KeyError: 'Body'` — DB-seeded closure
  entities referenced tables outside the window's own file set; the
  tables set now includes the seeded entities. (b) `Person privacy:
  LEGACY plaintext` — THIS database instance never got the
  person-privacy cutover (the 2026-12-04 run covered the original
  production DB only): `Person.name` still exists beside the
  provisioned `Person_meta` facade. Window imports enforce privacy
  mode there; **DONE 2026-12-31**: the cutover
  migration ran on the ka-ris DB (snapshot
  `/mnt_cloud/…/snapshots/riski2_2026-12-31_1441.dump`; 720 encrypted /
  35 skipped-no-name / 755 JSONB redacted; legacy columns DROPPED) —
  see §24 first-bullet "Operator procedure".


## 25. hard-coded host paths in module code — swept 2026-12-31
##      (guard: TestPathLiteralGuard)

- **What**: `scripts/pii_givenvocab_mask.py` bootstrapped
  `sys.path.insert("/mnt_ai/agent/riski…")`; `scripts/kgTopicStory.py`
  pinned `DEFAULT_NEWSLETTER_DIR="/mnt_ai/data/ka_data/…/output/"`;
  `scripts/kgUpdateVerify.py`+`src/db/db_snapshot.py` carried literal
  snapshot defaults; `pgOcr`/`pgChunks` argparse defaults were literal
  `/mnt_ai/...` paths. **Why missed before**: the config-anchored sweep
  (todo §20) watched `os.getenv` literal defaults only — plain module
  constants and `sys.path` bootstraps run without env vars.
- **Fixes**: `pii_givenvocab_mask` resolves its roots from
  `os.path.abspath(__file__)` (works wherever the checkout lives);
  `kgTopicStory` reads `paths.newsletter_dir` (env `NEWSLETTER_DIR`),
  new DEFAULTS key + template entry; `db_snapshot.DEFAULT_SNAPSHOT_DIR`
  reads `DEFAULTS update.snapshot_dir`; `pgOcr`/`pgChunks` argparse
  defaults resolve from the paths section; `oparlUpdate` constants read
  `DEFAULTS paths.*`; stale docstrings mention the anchors instead of
  host paths. Guard `TestPathLiteralGuard` fails the suite on quoted
  `/mnt_ai|/home/agent|/home/okl` literals in src/scripts outside
  `src/instanceConfig.py` (the DEFAULTS anchor).
- **Extension 2026-12-31 (owner follow-through)**: even the DEFAULTS
  anchor no longer carries path literals — `instanceConfig` derives
  `DEFAULT_DATA_DIR`, `paths.*` and `update.snapshot_dir` from the
  SHIPPED TEMPLATE (`config/instance.yaml.template`, tracked) via
  `_template_defaults()` at import; the template is now the single
  source of the deployment-shape default VALUES (code keeps no host
  path literal). Missing template degrades LOUD (logged warning +
  empty values, deployments must config). Guard exception list for
  instanceConfig removed (`ALLOWED = {}`).

## 26. defaults single source = instance.yaml — change
##      `defaults-single-source-instance-yaml` implemented 2026-12-31

- **Owner directive**: only ONE single source for defaults — the
  instance.yaml file (shipped as the tracked template). The code-side
  `DEFAULTS` dict was a full literal duplicate (verified: key sets
  already identical to the template — the dict was pure drift risk).
- **Shipped state**: `instanceConfig.DEFAULTS` is built by parsing
  `config/instance.yaml.template` at import (`deepcopy(_TEMPLATE_OPTS)` —
  the code-side literal dict is DELETED); structural wiring stays in
  code: `ALIASES`, `DATA_DIR_DERIVED_PATHS`, `_EXTRA_REQUIRED_DEFAULTS`
  → `_required_default_keys()` (44 dotted paths, derived from ALIASES +
  the direct-calls set) + `_require_completeness()` at import —
  missing/None/shape-wrong key ⇒ named RuntimeError (silent partial
  defaults never reach a deployment). `DEFAULT_DATA_DIR` derives from
  the template's paths.json_dir. Resolution order per knob unchanged:
  env > live instance.yaml > shipped defaults; template header text
  updated ("THIS FILE IS THE SINGLE DEFAULTS SOURCE"); README config
  row synced.
- **Tests**: `TestDefaultsSingleSource` (defaults == template parse;
  missing key fails named; mapping-leaf type inversion fails; empty
  file fails named) — 31 instanceConfig tests passed; full unit sweep
  844+ passed (only the pre-existing env-gap failures).


## 27. pre-run snapshot retention policy — implemented 2026-12-31
##      (`3ce927c`): removed after a SUCCESSFUL incremental sync

- **Amendment 2027-01-02 (single snapshot per run, change
  kg-store-postgres-cutover task 6.3)**: when the run SELECTS the
  `grounding` phase the retention window stays open past the sync —
  the pre-run dump is the kg chain's rollback anchor (the chain runs
  `--snapshot skip` and ADOPTS the dump via `RISKI_RUN_SNAPSHOT`,
  TOC-verified; NO second 1 GB+ pg_dump before grounding) and is
  deleted after a successful chain (`snapshot_removed_after_grounding`;
  retained with a reason on chain failure). Standalone
  `kgUpdateVerify.py` runs keep dumping their own snapshot.

- **Owner policy**: snapshots are 1 GB+; when the incremental sync
  finishes successfully the recovery window it was taken for is closed
  → delete the pre-run dump right after the sync phase (not at run
  end), so the share does not accumulate dumps. Historical/status never
  touched: ONLY the exact dump path this run's snapshot phase created
  (`ctx.snapshot`) — manual dumps and the person-privacy
  pre-migration snapshot (riski2_2026-12-31_1441.dump) are out of scope
  by construction. On failure of the sync phase the dump is retained
  (the recovery point stays valid); unlink errors are recorded
  (`snapshot_retained_reason`) and printed, never raised. The decision
  lands in the sync counters (`snapshot_removed` |
  `snapshot_retained_reason`) → update report + summary log. Tests in
  `TestSnapshotRetentionPolicy` (4 cases incl. a sync-failed /
  share-error scenario).


## 28. phases audited for the full-directory-listing share trap —
##      window-scoped 2026-12-31 (commit after audit) — see §29 for the
##      2027-01-01 v3 findings (tags window + kgStore migration)

- **Audit** (2026-12-31). Same failure type as the PASS-1/OCR symptom:
  any phase walking the shared cache (json_dir/pdf_dir/extracted_dir)
  hangs the deployment run. Verdict per phase after the fix:
  * `snapshot` — DB-side pg_dump + small report dir: no share scan;
    pre-run dump DELETED after a successful sync (§27)
  * `sync` — window-scoped crawl (401-horizon probe + json/pdf capture)
  * `ocr` — `find_missing_window` over the crawl's capture list;
    full-scan only for `import.ocr_scope=legacy` (backfills)
    env `RISKI_OCR_SCOPE`
  * `summaries` — this was THE remaining trap: the phase used to read
    the whole `ko_extracted` tree every run (100k+ files, plus per-file
    read for the corpus q98 statistic). Window mode: OCR md files of
    this crawl only; classification per-file `length > CUTOFF` → LLM
    summary, else copy verbatim (the corpus quantile is a full-scan
    concept; very-large docs belong to pgChunks, not this phase);
    `import.summarize_scope` env `RISKI_SUMMARIZE_SCOPE`
  * `content` + `protocols` — DB-driven but re-iterating the WHOLE File
    table every run (md reads + chunk-store upserts / per-file chunk
    classification over 52k rows — the "Reading from file" flood and
    the `scanned 53990` report line). Windowed since the 2026-12-31
    fix: File scan filtered by this run's stems (--stems-file) / sids
    (--sid-file); EMPTY window ⇒ empty pass (never the legacy path —
    see below), early-skip of already-embedded Files before any read.
    CLI runs keep the full-corpus behavior.
  * `teasers`/`geo`/`tags`/`pii_masks`/`grounding` — DB-driven (no
    directory walks).
- Defaults knobs live in the single-source template + live config:
  `import.ocr_scope` / `import.summarize_scope`, both added to the
  required manifest. Suites touched: pgSummarize (window) +
  riskiUpdatePreflight + instanceConfig — 82 passed.
## 29. windowed phases v3 (2027-01-01 deploy run) + tags windows +
##      kgStore verify_note migration

- **Third deploy finding (run 2027-01-01 16:08, tree with the windowed
  phases)**: the streaming works live — `[kg]` stage lines, protocol
  empty-window pass, snapshot deleted after the sync (§27), identify/
  chains/protocols visible.
- **tags was the last un-windowed pass**: `pgCategorise("all")`
  scanned 73k regex + 40k llm rows per run for a handful of new tags
  (`tags llm scanned=40052 tagged items=5`). Windowed now:
  `--sid-file` across papertype/regex/llm passes; knob
  `import.tags_scope` env `RISKI_TAGS_SCOPE` (window default, legacy =
  corpus-wide untagged scan — the first-deployment backfill, tab
  because that deployment still has 40k untagged teasers); from the
  40k-row iteration per run down to the window pass. Required-manifest
  updated. Unit wire: source guards + resolve; suites green
  (71 tests across the windowed family).
- **abstimmung crash** (`sqlite3.OperationalError: no such column:
  verify_note`): `ensure_verify_note` was only unit-test-wired — the
  store now self-migrates the additive column on OPEN
  (`kgStore.ensure_verify_note` in `__init__`; idempotent; the ka-ris
  deployment store gains the column at the next chain start).
- **Prior findings (deduplicated evidence)**:
  * v2 deploy run 2027-01-01 (tree with 52bc3ee, pre-6df192d): content
    died on the duplicated argparse block (`32fb636`); empty-window
    protocol pass live (`File: 0 scanned`).
  * second deploy finding (12-31 17:10, post-fix): EMPTY sync window
    omitted sid/stems files and both windowable phases silently fell
    back to FULL-corpus — fixed (`52bc3ee`): windowed behavior is
    EXPLICIT as soon as the run carries `ctx.pdf_window`; CLI-only
    stays legacy.


- **v2 deploy run 2027-01-01 (tree with 52bc3ee, pre-6df192d)**:
  `content` died on `ArgumentError: conflicting option strings: -e,
  --embeddings` — an editing accident left a DUPLICATED argparse block
  in `pgAddSummaries.main()` (extra `-e` + `--embed-missing` +
  `--dry-run` + a second `parse_args()` after the stems handling).
  Fixed fix-forward (`32fb636`); smoke-verified the block parses once.
  The run also showed the empty-window pass working (`protocol:
  sid-file empty`, `File: 0 scanned`). Grounding's 3h timeout remains
  the known chain workload issue — after pulling `6df192d` the next
  run's chain reports per-stage lines live (`[kg] …`) instead of
  standing invisible; markers for the validation run: content phase
  < a minute, no `Reading from file` flood, grounding `[kg]` lines.


- **Mid-run rescue recipe** (a run whose tree predates the fix, e.g.
  the deployment run that finished OCR but hung in the old
  `summaries`): terminate the phase, `git pull`, then replay ONLY the
  run's md window from the stage ledger (a fresh run would see OCR
  done and produce an empty summaries window, leaving this run's
  oversized docs unsummarized for days):
  ```bash
  .venv311/bin/python - <<'PY'
  from pathlib import Path
  from sqlalchemy import text
  from src.db import get_engine
  from src.instanceConfig import section
  from src.update.pgSummarize import _run_summarizer
  MD = Path(section("paths")["extracted_dir"])
  SUMS = Path(section("paths")["sums_dir"])
  with get_engine().connect() as c:
      keys = [r[0] for r in c.execute(text(
          "SELECT key FROM \"fileStageStatus\" WHERE stage='ocr' "
          "AND status='done' AND substring(updated::text,1,10)='2026-12-31'"
      )).fetchall()]
  files = [MD / f"{k}.md" for k in keys if (MD / f"{k}.md").is_file()]
  print("rescue window:", len(files), "md file(s)")
  files and _run_summarizer(MD, SUMS, files=files)
  PY
  ```
  then rerun `python src/riskiUpdate.py` — empty sync/ocr/summaries
  windows are the expected steady state of the resumed run.


## 30. pgAddSummaries md-map: explicit stems mapping — commit 8ed2fe7

- **v4 deploy finding (2027-01-01, tree with 52bc3ee)**: the content
  phase printed "Using file: …" per ko_sums file and still traversed
  the SUMS tree even with `window mode: 0 filename stem(s)` — the
  stems filter ran only AFTER the map was built (`iter_md_files`
  rglob'ed the whole ko_sums tree). Fixed: stem-mode mapping
  (explicit per-stem sums-vs-full copy choice with the same
  size rule, no directory enumeration; legacy untouched).
- Note: the run's steady state also confirms the empty-window content
  and protocol behavior (protocol: sid-file empty → 0 scanned).

## 31. dependabot/security sweep (python3.11 & npm) — 2027-01-01
##      (commit 8056d3b; two manual deletion steps remain)

- **Finding (pip-audit over both freezes)**: the ONLY open advisories on
  the python freeze sets are `soupsieve==2.10` CVE-2026-126190/126193/
  126191 (CSS selector parser recursion/ReDoS-class). **No fixed
  release exists on PyPI** (catalog tops out at 2.10); the old
  requirements.txt pin `soupsieve==4.1.4` was a NONEXISTENT version
  (broke fresh venv builds) — fixed to 2.10 on both freezes
  (requirement parity guard green).

- **Reachability**: bs4's only consumer in the repo is
  `utils/mandate/getMandates.py` (standalone scraper using
  `find_all`/class predicates) — the CVEs live in soupsieve's CSS
  selector engine paths (`.select()`/combinators), which the repo never
  uses. Not reachable from pipeline/runtime; keep watching for an
  upstream 4.x release.
- **npm**: `npm audit` on `app/` — 0 vulnerabilities (markdown-it
  15.0.2 already on main; the branch `dependabot/npm_and_yarn/app/
  markdown-it-15.0.2` is redundant).
- **v6 docs-sync sweep (2027-01-02)**: README grounding bullet carries
  the `[kg]` streaming contract + the `update.chain_phase_timeout`
  knob + the crosscheck-critic metis pin (greenpt `SYSONE_*`, 0.5
  threshold, `d3:2b` docstring-pin as the fallback); README
  update-workflow bullets list the windowed-family scopes incl.
  content/tags/teasers/geo/protocols with the empty-window=
  end-empty-pass rule; `docs/deployment-py311.md` step 5 carries the
  knob set; module docstrings name the verdict model inline
  (kgCrossCheck module + kgStatements endpoint paragraph); main spec
  gained the narrowed-phase + empty-window scenarios. Nothing else
  stale found in the sweep. Evidence: diff `62d43af`→`eea1245`
  (6 files, 53 insertions), validator 45/0, suites green (42 + 43).
- **Resume marker (run 2027-01-01 17:49, `d407042` tree)**: the
  statements stage CAME BACK clean from the kill — the queue line
  shows the resume-scope contract in action: `595 pairs with response
  docs, 6287 without, 71 informative skipped` (the response-bearing
  subset is exactly the 595 responses the previous run completed).
  Per-pair tick cadence: 3–4 pairs per ~12 s tick (two LLM calls per
  pair + inline verdict); request/response extraction errors 0 so far.
  Completed-pair budget line for the 6884 remaining: expect the stage
  to consume `update.chain_phase_timeout`-bounded 4h per run; repeated
  runs drain it (resume-safe).
- **Dependabot branches to CLOSE (manual, auth-needed from here)**:
  - `dependabot/pip/soupsieve-4.0` — unbuildable (4.0 does not exist on
    PyPI; the pandas-equivalent "CVE fix candidate" resolution is a
    pip-metadata artifact)
  - `dependabot/npm_and_yarn/app/markdown-it-15.0.2` — already
    superseded on main
  - `git push origin --delete dependabot/pip/soupsieve-4.0
    dependabot/npm_and_yarn/app/markdown-it-15.0.2` (or close the PRs in
    the GitHub UI).




- **v4 deploy finding (2027-01-01, tree with 52bc3ee)**: the content
  phase printed "Using file: …" per ko_sums file and still traversed
  the SUMS tree even with `window mode: 0 filename stem(s)` — the
  stems filter ran only AFTER the map was built (`iter_md_files`
  rglob'ed the whole ko_sums tree). Fixed: stem-mode mapping
  (explicit per-stem sums-vs-full copy choice with the same
  size rule, no directory enumeration; legacy untouched).
- Note: the run's steady state also confirms the empty-window content
  and protocol behavior (protocol: sid-file empty → 0 scanned).

- **v5 note (2027-01-01)**: the unit sweep's one NEW-looking failure
  `test_unit_pgIntentRouter.py::TestLiveDb::
  test_month_without_year_resolves_current_year` is
  calendar-dependent ("September" resolves to live meeting rows; after
  the year boundary there are no September rows in the resolved scope)
  — fails identically on pristine `origin/main` (verified via
  worktree) — not caused by the window work. Treat with the env-gap
  category (TestLiveDb should pin its meeting dates synthetic).
- **Final audit state (windowed family complete per owner rule "all
  phases only new/modified")**: the remaining corpus-wide pass was GEO
  (`pgAddFileGeoRefs._iter_files` full File walk + string_agg text
  assembly, 53k rows/run; street/district refs iterated the whole
  19k-AgendaItem set; teasers' missing-scan was corpus-wide).
  Windowed now: File walkers take `--sid-file`; ref matchers take
  `--items-file` (AgendaItem sids from THIS run's item log via
  `oparlUpdateRunItems`→`AgendaItem.oparlId` resolution —
  `run_items to sids` in `_phase_sync`); pgTeasers takes `--ids-file`
  (empty window = no work). CLI entries keep the legacy full pass.
  Everything else DB-driven and either the window item set or the
  incremental ledger/watermark semantics (content/stems, tags/
  sid-file, ocr/summaries window, pii/watermark, protocols/sid-file,
  grounding new-docs-only, snapshot retention after sync).


## 22. repos must not ship instance.yaml — template split — NEW
##      2026-12-30 (operator: pull on deployment hosts, then recreate
##      the live config)

- **What**: `config/instance.yaml` was tracked, so a deployment's local
  pins showed as uncommitted diff noise and pushes of instance-specific
  values leaked into the repo. Owner rule: the repo ships ONLY
  `config/instance.yaml.template` (git-tracked, parity-guarded = equal to
  `instanceConfig.DEFAULTS`); the live `config/instance.yaml` is
  deployment-local and git-ignored.
- **Shipped state (same session)**: `git mv` tracked template renamed +
  header note added (copy-to-live instructions); `.gitignore` entry
  `config/instance.yaml`; dev box's live config restored as untracked
  (pins: `/mnt_cloud` ko* paths + snapshot dir, `remote.llm_log: false`).
  Tests retargeted to the template: `test_shipped_example_file_equals_
  defaults` / `test_shipped_file_loads_identically` /
  `test_repos_yaml_mirrors_defaults` (configAnchoredEnv) + new guard
  `test_live_config_file_is_not_tracked` (template exists + ignore rule).
  Loader docstring + README (config table row, data-root bullet, second-
  deployment paragraph) + `docs/config-migration-2026-12-29.md` synced;
  runtime references (`DEFAULT_CONFIG_PATH = config/instance.yaml`,
  code comments) intentionally still name the LIVE path.
- **Amendment applied to the archived change** (owner instruction,
  2026-12-30): `openspec/changes/archive/2026-12-29-config-anchored-env-
  defaults/` — proposal gained an "Amendment (2026-12-30)" section, tasks
  an "Amendment tasks (4.1–4.4, done)" block, design amendment notes;
  the instance-config delta + MAIN spec
  (`openspec/specs/instance-config/spec.md`) carry the two new scenarios
  (one data-dir contract; deployment-local live file) and the
  template-split wording. `openspec validate --specs`: 45 passed,
  0 failed.
- **Suite**: related unit files pass 105 (deselect the pre-existing
  environment-dependent rismdl names test).
- **Operator actions on every deployment host (incl. ka-ris deploy box,
  cron host)** after pulling: git took the tracked file away — recreate
  the live config before the next cron run:
  `cp config/instance.yaml.template config/instance.yaml` then re-apply
  the instance pins (the ka-ris values: `paths.json_dir`/
  `pdf_dir`/`extracted_dir`/`sums_dir` + `update.snapshot_dir` under
  `/mnt_cloud/oklab-shared/odd26/ka-ris/…`, `remote.llm_log: false`).
  Verify: `python3 src/riskiUpdate.py --check` prints the `/mnt_cloud`
  dirs and exit 0. CI between pull and config recreation will run on
  pure DEFAULTS (/mnt_ai) — preflight will name the missing dirs rather
  than misbehave.

## 2. Ops: OLC (ollama.com) fallback credits exhausted — DONE 2026-12-03

- **What was open**: `KgRemote("olc")` fallback (kgTopicStory fallback
  chain; same budget serves kg tagging) returned `402 Payment Required` —
  ollama.com credits empty.
- **Evidence of resolution**: operator refilled ollama.com credits
  2026-12-03 (`log/llm_debug.log` kgTopicStory.filter.olc @ 18:43:20 was
  the failing call; change `topic-story-term-focus` task 4 noted it).
## 2b. kgTopicStory filter gate: generic terms intermittently all-false — NEW 2026-12-03

- **What**: for umbrella terms (`sanierung`, sometimes `kaiserstrasse`) the
  `story-relevance-filter` LLM (mistral-small, temperature 0) sometimes
  returns `related: false` for every candidate while still emitting one
  ad-hoc area label per candidate (observed: 60 areas / 0 related on 160
  candidates), yielding `stories=0` with `status=ok`. A retry of the same
  run can produce the story (morning run: first attempt all-false, later
  attempt related=true).
- **Candidate fix** (separate change, not urgent): adjust
  `PROMPT_FILTER` so the term itself defines the topical relation instead
  of demanding one cohesive shared theme under ≤3 areas.
- **Evidence**: `log/llm_debug.log` kgTopicStory.filter.1 @ 18:21:48
  (sanierung: 0/160 related) and @ 18:41:58 (kaiserstrasse: 0/160).

## 16. pii erasure: one-off full rebuild covers rows predating the stage
##    (change pii-person-erasure-mirrors archived 2026-12-28) — NEW 2026-12-28
##    (owner action)

- **What**: the update pipeline's `pii_masks` phase now runs the erasure
  stage (NER/LLM engine, change pii-person-erasure-mirrors) scoped to
  chunk-stale sids + new sids above the watermark
  (`tmp/pii_redact/backfill_watermark.json`). The FIRST stage run
  bootstraps the watermark to max(File.sid) — rows ingested AFTER the
  2026-12-01 manual erasure production runs (the 2026-12-27 sync window:
  ~780 PDFs / ~300 new chunks + teaser rewrites) keep their producer
  vocabulary mirrors unless re-derived once.
- **Owner action**: run `python -m src.update.pgPiiMask --force` once
  (uncapped full rebuild through the erasure engine, cache-driven, budget
  note:   note: do it under `.venv/bin/python` outside cron hours;
  spaCy-only re-derivation with cache hits is bounded but takes time — the
  2026-12-28 live probe wanted ~112 masks + 21 street restores on ONE
  post-cutover sid). Acceptance: afterwards
  `RISKI_PII_ERASURE_APPLY=0 RISKI_PII_ERASURE_NO_LLM=1 python -m
  src.update.pgPiiMask` reports zero would-modify rows (fixed point), and
  the `results/pii_erasure_updates/` artifacts show the expected masks.
- **Update runs are unaffected**: every scheduled run re-derives its own
  changed rows incrementally (budget 250 files/run, deferred roll over).

## 17. mistral-5 reasoning precautions in src/remote — DONE in-repo 2026-12-28
##      (operator: pull the revision on the deployment host)

- **What happened**: the deployment's remote chat hit
  `https://api.mistral.ai/v1/chat/completions` with a mistral-5 type
  reasoning model; the API refused the explicit `temperature` (HTTP 400,
  code 3051: "temperature is controlled by reasoning_effort") three times
  and `src.remote.chat` degraded to the dummy response.
- **Fix (ported from ../datencafe's agentChat relay precautions)**:
  `src/remote/__init__.py` —
  (a) known `mistral-5*` model ids on a mistral endpoint never receive an
  explicit `temperature` upfront (no guaranteed 3051 round-trip);
  (b) bounded 3051 safety-net retry (drop the field, resend once; the
  payload then stays temperature-free) for model chains that land on an
  unknown reasoning id;
  (c) optional `reasoning_effort` knob (`REASONING_EFFORT` in private.py /
  env `REMOTE_REASONING_EFFORT`, enum `none|minimal|low|medium|high|xhigh|max`)
  forwarded only to mistral endpoints, out-of-enum fails safe (omitted);
  (d) typed-block answers (`content` as `[{type:"thinking"...},{type:"text"...}]`)
  are flattened to the plain string every consumer expects.
- **Evidence**: `src/tests/test_unit_remote.py::TestMistralReasoningPrecautions`
  (10 tests: upfront omission, bounded retry, bounds, non-mistral URLs keep
  temperature, marker matching, knob enum/url gating, content flattening);
  unit suite 797 passed / 1 skipped. README Setup note updated.
- **Operator action**: pull this revision on the deployment host (no config
  change required); optionally set `REASONING_EFFORT = low` in the
  deployment `private.py` to cut mistral-5 reasoning latency.

## 18. ingest-gate DDL never applied on the deployment host — UPDATED
##      2026-12-28 (self-heal landed in-repo; operator pulls + optional
##      backfill)

- **Symptom**: deployment machine's riskiUpdate logs
  `download gate unavailable (... relation "file_ingest_state" does not
  exist ...)` at crawl start and then "runs normally". Cause: the gate
  DDL (`File.checksum/checksum_algorithm/ingested_at` + the
  `file_ingest_state` view) is not a migration file — it is idempotent
  DDL shipped in `src/update/pgIngestGate.py`, applied only by the CLI
  (`ensure` / `backfill-hashes`); this was done 2026-12-03 on the
  primary store (52,173 hashes, todo §8) but never on the deployment
  host's DB. The crawl degrades by design to pre-gate folder behavior
  (`src/update/oparlUpdate.py` ~:629, pgOcr.py:97): no skip decisions,
  no checksum stamping of new downloads (empty gate_index → no
  oparl_key), cleanup refused.
- **Self-heal landed in-repo 2026-12-28** (pull on the deployment host,
  no config change): the riskiUpdate preflight now provisions the gate
  DDL automatically when sync/ocr are selected (`_preflight_gate_problems`
  → `pgIngestGate.ensure_gate_ddl`, idempotent columns + view + zero-row
  probe; skipped when the DB is unreachable or
  `RISKI_INGEST_GATE=legacy`); a provisioning failure aborts the run
  pre-phase with a named message. Unit tests: 5 preflight cases + 3 gate
  DDL cases (suite 802 passed / 1 skipped). Verified live: dropped the
  runtime view → `--check --phases ocr` exit 0 re-created it and passed.
  Docs synced: README (gate + preflight bullets, --check comment),
  `docs/ingestGate.md`, riskiUpdate module docstring.
- **Still operator-side on the deployment host**: nothing mandatory —
  the first post-pull run provisions the DDL itself. Only if that host
  holds PRE-GATE PDFs in `ko_pdf` that should become cleanup-eligible
  and drift-protected, run once:
  `.venv/bin/python -m src.update.pgIngestGate backfill-hashes --apply`
  (with `RISKI_DATA_DIR` exported per todo §15).
- **Standing constraint (operator 2026-12-28): this dev box gets NO
  cron/scheduler for the update pipeline** — runs here are manual only;
  scheduled cron lives on the deployment host(s).
- **Acceptance**: next run logs `[preflight] ok: ingest-gate DDL`,
  `download gate index: N files` (N>0) and `download gate decisions: {...}`
  with nonzero `skipped_unchanged`; no `download gate unavailable` line.

## 3. Grounding verification completion (documentation trail) — DONE 2026-12-03

- **Evidence**: kgStatus.md build checklist hidden (all rows verified
  implemented; `kg_crosschecks` 8,139 verdicts carry the inline verdicts,
  kgModelSelect carries the deepinfra leg with a recorded live row,
  kgExport functional, the 2026-12-03 full-flow run = end-to-end). The
  remaining pair-only anchored grounding rows (13 of 8,314) are
  by-design evidence carriers, not a defect; re-anchoring happens
  automatically on pair churn via the gated upsert
  (`kgMigrate --apply --skip-tags`) if sids ever resolve.

## 4. Ops: dev-box interpreter gap for the update pipeline — DONE 2026-12-03
##    (extended 2026-12-31, change py311-requirements-freeze: per-minor
##    freeze matrix — 3.11 deployment hosts get
##    `requirements-py311.txt`)

- **Evidence**: project venv `.venv` (git-ignored) created with
  `/usr/bin/python3.12` (3.12.16 — same series as the production
  machine), so the freeze is prod-installable by construction.
  `requirements.txt` is now a pinned `pip freeze` (81 packages,
  `--exclude pip/setuptools/wheel`), regenerated with
  `.venv/bin/pip freeze --exclude pip --exclude setuptools --exclude
  wheel > requirements.txt`. Covers the whole import surface incl. the
  previously missing `spacy`, `nltk`, `pypdf`, `cryptography`,
  `rapidfuzz`, `beautifulsoup4`, `geopy`, `osmium` and the spaCy model
  `de_core_news_md` (pinned as a direct-URL wheel). Verified: all 18
  update-pipeline/kg modules import under `.venv/bin/python` (incl.
  `src.update.pgPiiMask` + `src.update.pgProtocolClassify` →
  `scripts/pii_person_mask`, the two formerly failing phases), and
  `pytest src/tests -m unit` is green (638 passed, 1 skipped).
  README Setup + cron section and the dev-box commands in
  `docs/kg*.md` now use `.venv/bin/python`. Prior workaround
  (`/home/agent/bin/python3.14`) no longer needed.
- **2026-12-31 deployment blocker chained here**: the sync import full
  scan of the shared crawl cache never completes on the ka-ris FUSE
  tree (106k files; the windowed import change `windowed-oparl-import`
  fixes the architecture — see that change for the todo-state).
- **2026-12-31 extension (change py311-requirements-freeze)**: the
  ka-ris deployment host runs Python 3.11, where the 3.12 freeze FAILS
  (live: `numpy==2.5.5` unresolvable, candidates end at 2.4.6). Added
  `requirements-py311.txt` (freeze on `/usr/bin/python3.11`; spaCy
  model pin identical, numpy→2.4.6, httpx-0.29.0 pulls +httpx2
  +httpcore2 +truststore transitives). Verified live on 3.11: import
  sweep 18/18 OK, unit suite 839 passed / 9 skipped, `pip install
  --dry-run -r requirements-py311.txt` resolves with zero errors.
  Guard: `src/tests/test_unit_requirements.py` (file presence, pin-only
  parsing, name-set subset with documented transitive additions, header
  interpreter note, identical spaCy model pin — 6 tests, green under
  both interpreters). README Setup carries the per-host install
  matrix; `.venv311` git-ignored.
- **Deployment steps for the ka-ris host (3.11)**: pull this revision →
  `python3.11 -m venv .venv && .venv/bin/pip install -r
  requirements-py311.txt` (must complete without the numpy 2.5.5
  failure) → sanity `--import` sweep once + `--check` from §22/§23
  (copy template config first). Change
  `py311-requirements-freeze` committed `7926a45`.

## 5. `test_integration_updateReport` hermeticity (pre-existing)

- **What**: `src/tests/test_integration_updateReport.py::
  test_report_collects_sync_stats_and_ledger_transitions` fails on clean
  HEAD too (verified via `git stash` A/B, 2026-12-03): the report's
  "Enrichment stages" summary line `teaser: done=0 failed=1 empty=0` is
  absent because the live-DB ledger state cooks the fixture; not
  hermetic, unrelated to any current change.
- **Fix idea**: the fixture should use an isolated ledger stage set or
  assert only against rows it recorded (the assertion predates the
  pii_masks/protocols phases); also align mock list with the phase set
  (new phases must be added to its mock tuple — done once in
  nemotron-import via `_phase_grounding`).

## 6. change archives — DONE 2026-12-03

- `update-summary-log` archived to
  `openspec/changes/archive/2026-12-03-update-summary-log/` (3/3 tasks;
  delta synced: update-orchestration now 8 requirements; docs crosscheck
  green — README + orchestrator docstring quote the JSONL path and
  `RISKI_SUMMARY_LOG` override).

## 7. nemotron-import archive — DONE 2026-12-03

- **Evidence**: archived to
  `openspec/changes/archive/2026-12-03-nemotron-import/` (all artifacts
  + 23/23 tasks done; delta specs synced to `openspec/specs/
  kg-statement-extraction/` (12 reqs) and `openspec/specs/
  update-orchestration/` (7 reqs); docs crosscheck green — kgMigrateKnit
  and the handoff header updated to the 8,314-rounding state).

## 8. db-ingest-gate follow-ups (change archived 2026-12-03 →
##    openspec/changes/archive/2026-12-03-db-ingest-gate)

- **Operator cleanup apply**: census dry-run reports 50,750 eligible
  files ≈ 22.4 GB PDF + 388 MB MD reclaimable
  (`python -m src.update.pgIngestGate cleanup` → review → `--apply`).
  Refuses until hashes are backfilled (they are: 52,173 stamped).
- **Drop the retired `File.content` column** (empty live; last reader
  queries moved to chunk presence by db-ingest-gate): sweep remaining
  readers, additive migration `ALTER TABLE "File" DROP COLUMN content`,
  only after the rismdl-migration boundary is clear (rismdl carries no
  content fields; the column is riski-legacy). **Boundary now clear**:
  person-privacy cutover complete 2026-12-04 (todo §10) — the drop is
  unblocked, run as its own small change.

## 9. schema-server upload to ris-ki.de — NEW 2026-12-04 (operator action)

- **What**: the live `https://ris-ki.de/ris/doc-types` page serves a
  prototype-era scheme (5 lowercase German concepts). The current schema
  (8 schemes, 102 concepts, both projects) is exported as a
  byte-deterministic, test-validated bundle in `exports/schema-server/`
  (per scheme: `index.php` + `.ttl`/`.json`/`.xml`; combined
  `schema.ttl`; generator `scripts/schemaExport.py`, validation
  `src/tests/test_schema_export.py`). Upload is a manual operator step
  on the remote host (Apache + PHP, AlmaLinux, SELinux, webroot
  `/var/www/html/ris-schema/ris/<scheme>/`): doc-types = single `.ttl`
  replacement (Option A) or full 8-scheme rsync + Apache RewriteRule /
  Directory blocks for the 7 new schemes (Option B, recommended).
- **Steps + verification matrix**: `docs/schema-server-upload.md`
  §3–§4 (incl. the `DirectoryIndex index.php` line for the
  `/var/www/html/ris-schema/ris` parent block so `https://ris-ki.de/ris/`
  stops 403ing and serves the generated overview page). Regeneration
  loop after registry changes: §5.
- **Acceptance**: per-scheme curl check on the live server returns the
  expected concept counts (doc-types 6: Motion/Information/Agenda/Result/
  Decision/Report instead of the old lowercase scheme); `https://ris-ki.de/ris/`
  returns 200 with the scheme list.

## 10. person-privacy live cutover (change `person-privacy-port`, task 7.3) — DONE 2026-12-04

- **Evidence**: `riski_agentic_2026-12-04_1728.dump` (pre-migration
  snapshot); 719/751 names encrypted into `"Person_meta"` (single shared
  `key_id 89abd181a50a0a67`), 32 whitespace-empty skipped, 751 records
  JSONB-redacted, `Person.name/givenname/familyname` dropped (0 name
  cols); reveal decrypts both states, gate verify exit 0, masking
  vocabulary 1710 names decrypted (mirrors rebuilt from decrypt), guard
  vocab live, privacy mode True, DDL snapshot regenerated (+ `--dry-run`
  ran). Residual: 32 skipped names were whitespace-only stubs, dropped
  unencrypted (deletion semantics).
- **Operator left-over**: cron (update pipeline) and apiServer
  environments need `PERSON_NAME_PUBLIC_KEY` + `PERSON_NAME_PRIVATE_KEY`
  (see `docs/todo.md` §12 and `docs/dataprotection.md` §trust matrix);
  a running apiServer should be restarted so the PII guard picks up the
  decrypted vocabulary.
- pg_dump got `--enable-row-security` + `PGOPTIONS app.access_level=999`
  in `src/db/db_snapshot.py` (FORCE RLS otherwise blocks snapshots —
  applies to every future snapshot/restore).

## 12. Configure person-privacy env on deployment hosts — PARTIAL (update env
##    wired 2026-12-07/27; apiServer side operator's call)

- **What/use-case split** (resolved 2026-12-04 after operator feedback):
  the PUBLIC website apiServer runs KEYLESS by design — `wiski` cannot
  reach `"Person_meta"` (verified live: privilege denied, mirrors visible:
  52,095 teaser + 96,087 chunk mirrors), the guard logs INFO "mirrors-only
  mode". `riski-api.supervisor.conf` documents this as the default and
  the guarded (bookkeeping/internal) opt-in. **Done (update side)**: the
  key pair is deployed at `~/.ris-keys/` (`person_names_public.pem` /
  `person_names_private.pem`, private mode 0600) and
  `PERSON_NAME_PUBLIC_KEY` / `PERSON_NAME_PRIVATE_KEY` are set in the
  update environment (pointing at the PEM files); verified live by the
  2026-12-27 pipeline run (see §14). **Remaining (operator, only for
  guarded/internal apiServer deployments)**: append the two vars to the
  apiServer process env and restart so the PII guard picks up the
  decrypted vocabulary (a keyless public apiServer is fine by design;
  no apiServer process was found running on this box 2026-12-27).
  Hallucination residual for keyless public serving registered in
  `docs/ai-transparency.md` §2. Runbook: `docs/dataprotection.md`.

## 11. PII residuals outside the person-privacy boundary — UPDATED 2026-12-28

- **State after the 2026-12-28 exposure audit** (vocabulary: 720
  decrypted display names; re-runnable via
  `PERSON_NAME_PRIVATE_KEY=~/.ris-keys/person_names_private.pem python
  scripts/audit_pii_surfaces.py`; artifact
  `tmp/pii_redact/audit_kg_fields.json`, PII-internal local-only):
  - `kg_statements.fields_json` (23,843 rows): 1,002 rows with hits
    (1,590 matches, 218 distinct names); `kg_groundings.facts_json`
    (8,341 rows): 498 rows with hits (791 matches, 218 names).
  - `File.name`/filename title strings — **DROPPED** (owner, 2026-12-28):
    verbatim public OParl metadata, exposure unit clearly referenced
    (oparlKey + download URL), no pipeline writer, no model-generated
    names; change `pii-filetitle-mirrors` archived unimplemented
    (`openspec/changes/archive/2026-12-28-pii-filetitle-mirrors/`).
  - kg statement/grounding fields — corrected finding: the kgAuthors
    stage writes PARTY labels only (fixed `party_variants` vocabulary,
    never-guess spec), but the kgStatements LLM extraction
    (`action_actor`/`actor`/`topic`/`impact`/`audience`, raw-text driven)
    carries person names as verbatim quotes of publicly printed
    authorship lines (e.g. "Stadträtin Rita Fromm (FDP)"), grounded via
    `source_refs` and served attached to the pair documents. Same owner
    assessment (public source, referenced unit) — no masking change
    planned unless the next data-protection review escalates it.
  - `Location` address fields (street/house number) — open residual,
    future change.
  Documented in `docs/dataprotection.md` §attacker model +
  `docs/ai-transparency.md` §6.

## 14. update pipeline broken post person-privacy cutover — DONE 2026-12-27
##      (first sync attempt after the 12-04 cutover failed)

- **Symptom**: `python src/riskiUpdate.py` exit 1 — `sync` (critical)
  failed at the pgGen import: `Person_meta` INSERT rejected by the
  FORCE-RLS gate ("neue Zeile verletzt Policy … »Person_meta«") because
  the import engine never presented the maintenance credential
  (`app.access_level=999`); the failure happened on the first person row
  (~2000/113,380 of the base upsert), so no sync ever succeeded after the
  2026-12-03 baseline.
- **Fixes** (verified live 2026-12-27: exit 0, end-to-end phases all ok,
  baseline advanced to 2026-12-27T17:21:45, `Person_meta` 719→720 rows):
  - `src/pgGen.py` `main()`: engine = `get_engine(
    access_level=MAINTENANCE_ACCESS_LEVEL)` (same pattern as
    `pgResultSummarizer` + the person scripts);
  - `scripts/kgUpdateVerify.py` `snapshot()`: delegate to
    `src.db.db_snapshot.create_snapshot` (carries `PGOPTIONS
    app.access_level=999` + `--enable-row-security`; the hand-rolled
    pg_dump hit the same FORCE-RLS error on the chain's pre-kg dump);
  - trust matrix row for the import corrected in `docs/dataprotection.md`.
- **Note**: today's sync window spanned 12-03→12-27 (~780 PDFs, 9
  modified papers, 308 new chunks) so the enrichment+kg chain did real
  LLM work (full run ~1.5 h incl. grounding 945 s). The `-prekg` dump
  name pattern of the kg chain is gone (now the shared
  `<db>_<date>_<HHMM>.dump` scheme); no consumer parsed it.

## 15. SystemOne EU choice limit broke the intent router — DONE 2026-12-27
##      (root-fix supersession 2026-12-28: change generic-gremium-routing)

- **Symptom**: every `/ask` decoded with
  "decision model unreachable: 422 Unprocessable Entity" (GreenPT
  `https://api.greenpt.ai/v1/systemone`) and degraded to the plain-search
  fallback. The endpoint now enforces
  `max 26 options per choice question` on the EU endpoint
  (docs.greenpt.ai/systemone "Limits"; body `{error, code: invalid_request}`);
  our `slot_gremium` choice question carried the whole gremium
  vocabulary = 31 options.
- **Fix** (`src/pgIntentRouter.py`): vocabularies over the limit are
  chunked into `slot_gremium_<n>` questions of <=26 options
  (`SYSONE_CHOICE_OPTION_MAX`; <=26 keeps the single `slot_gremium` id,
  wire-compatible) and answers merged by global probability argmax
  (each chunk normalises to 1 — cross-chunk comparable; no-probability
  d3-style answers fall back to their choice value). The decoder now
  surfaces 4xx response bodies instead of httpx's bare status line.
  Other SystemOne consumers (kg tagging/crosscheck) use per-question
  noul — unaffected.
- **Follow-up landed** (`openspec/changes/archive/2026-12-28-generic-gremium-routing`,
  2026-12-28): the gremium slot vocabulary is now kind-level (4 kinds,
  single un-chunked choice question); the concrete body resolves from the
  query text (compound containment + pg word_similarity against
  `Organization`). The chunking machinery stays as a safety net (still
  unit-tested with synthetic >26 vocabularies) but is no longer exercised
  by production vocabulary.
- **Evidence**: live probes (docs shape 200; 30-option choice 422; real
  payload 422 naming slot_gremium; post-fix decode OK: "letzter
  gemeinderat" → ask_gremium_recent + gremium=gemeinderat, bauausschuss
  query → bauausschuss slot). Unit tests: chunk boundary at 26/27,
  argmax merge, no-probability fallback; suite 718 passed, 1 skipped.

## 15. startup preflight + RISKI_DATA_DIR contract for foreign
##      deployment hosts — applied in-repo 2026-12-28 (operator: ship to
##      the ka-ris deployment host) — NEW

- **What was open**: on the ka-ris deployment host, exporting only
  `RISKI_DATA_DIR`/`RISKI_SNAPSHOT_DIR` + the two person-key paths left
  the crawler (oparlUpdate/syncIncremental) on the instance-config
  Karlsruhe defaults (`/mnt_ai/data/odd26/ris/...`) — `os.makedirs`
  crashed with `PermissionError: [Errno 13] '/mnt_ai'` in the sync
  phase, and `scripts/kgUpdateVerify.py` carried a second hardcoded
  `/mnt_ai/data/riski/snapshots` for the grounding phase.
- **Fixes in-repo (all unit-tested, 787 passed)**:
  - `src/instanceConfig.py`: `RISKI_DATA_DIR` now rewrites the implicit
    path defaults to `<data_dir>/ko{,_pdf,_extracted,_sums}`; precedence
    `RISKI_PATHS__*` env > `RISKI_DATA_DIR` > config file > Karlsruhe
    defaults (the shipped `config/instance.yaml` can no longer quarantine
    a foreign deployment onto `/mnt_ai`).
  - `src/riskiUpdate.py` startup preflight: before the phase loop (and
    before any DB access) every target directory of the SELECTED phases
    is created + probe-written, and the required exports are validated
    (PERSON_NAME_PUBLIC_KEY for sync, PERSON_NAME_PRIVATE_KEY for
    pii_masks via src.privacy PEM parsing; pg_dump/pg_restore for
    snapshot/grounding; DB reachability; pdf_dir/extracted_dir contract
    clash vs RISKI_DATA_DIR). `--check` runs exactly the same preflight
    without executing any phase (the ingest-gate DDL provisioning was
    added later — todo §18). `run_update(..., preflight_dirs=False)` default keeps old
    call behavior (tests/legacy callers unaffected).
  - `scripts/kgUpdateVerify.py` + `src/db/db_snapshot.py`: snapshot dir
    honors `RISKI_SNAPSHOT_DIR`/shared `DEFAULT_SNAPSHOT_DIR`.
- **Owner action**: pull this revision on the deployment host and run
  `python src/riskiUpdate.py --check --phases ocr` (dirs created, exit 0)
  followed by the full set it cron-runs. With this preflight live, a
  missing `PERSON_NAME_PUBLIC_KEY` (sync) or `PERSON_NAME_PRIVATE_KEY`
  (pii_masks) aborts at startup with a named message instead of failing
  mid-import (tightens the operator env wiring from todo §12/§14).
- **Stale-doc sweep**: none needed beyond README (`config/instance.yaml`
  comment block, README update-workflow bullets, riskiUpdate docstring
  updated in the same revision).## Deferred by design (keep visible, do not treat as bugs)

- rismdl's own `Grounding` table population — belongs to the future
  generic-datamodel migration (kg-tuning-import D5/D6).
- `Recurrent` reltype rows for recurring budget items and the deferred
  `skos:exactMatch` party/GND bridges (kg-tuning-import-handoff optional
  hooks; separate change).
- `document-teasers`/`kgTagSchema` stage docs still describe the retired
  local-tag seeding — cosmetic doc drift only (kgStatus.md pipeline
  block cleaned up 2026-12-03).

## 13. pdf-layout file-type eval (2026-12-06) — dataset built, follow-ups open

- **State**: feasibility run complete. 104-file stratified sample
  (8 pools: papertype Antrag/Beschlussvorlage/Anfrage/ÄA/Informationsvorlage
  + name-marker Niederschrift/Protokoll/Beschluss, non-Anlage,
  md5(oparlKey)-deterministic, tools in `tmp/layout_eval/`,
  `README.md` there documents the full pipeline). First-2-page PNGs
  transcribed with IONOS `lightonai/LightOnOCR-2-1B` (183/183 pages ok,
  11.5 min, ~0.53M tokens) + `Mistral-Small-24B-Instruct` type verdicts
  (104 ok) + LLM-free regex signal table. Artifacts (incl. PII — internal
  only, never git/public): `tmp/layout_eval/results/` +
  `/users/agent02/riski/layout_eval/` on HiDrive (PDFs checksum-verified,
  results synced 2026-12-06 16:50).
- **Key finding**: minutes family layout-separable (Niederschrift 14/15,
  Protokoll 15/15 label agreement, layout_form 'minutes' 30/30);
  DB labels are paper-typed and diverge from file-level layout in ~1/3 of
  the sample (per-TOP protocol excerpts typed 'Antrag', Anlagen/Anfrage/
  Stellungnahme files inside Beschlussvorlage packets, 'Beschluss'-named
  files = 10/12 Vorlage packets). 43 flagged suspects in
  `results/mislabeled_suspects.csv`; report:
  `results/layout_eval_report.md`.
- **Open (operator decision)**: (a) scale/confirm on a larger sample or the
  full pool (est. full corpus first-2-pages ≈ 100k pages ≈ 2.3 h vision at
  observed 4.3 s/page + classification pass); (b) decide whether to add a
  layout-based FILE-type column (e.g. `File.filetype_layout`) or correct
  the kgIdentify name rules with the per-TOP excerpt/packet semantics;
  (c) 'Stellungnahme zum Antrag' surfaced as a separate file type worth a
  class of its own.
- **Operator semantics confirmed 2026-12-06**: Beschlussvorlage* (plural +
  any spelling) = PROPOSAL, never a decision. Decision detection must
  anchor on decision-block layout or the link tables (Wortlaut series),
  never on the name stem; corpus spells the stem only in plain 'ss' ASCII
  (0 umlaut/old-orthography variants, verified).
- **Round 2 2026-12-06 (disjoint n=105, +link-based 'BeschlussLink'
  pool)**: minutes-family agreement stable across independent samples
  (Niederschrift/Protokoll 30/30 per round); proposal-family exact-match
  agreement consistently low (Antrag 0.28/0.33, Beschluss 0.17/0.12,
  Beschlussvorlage 0.28/0.13) — stable, not noise; 'BeschlussLink' decision
  records layout='minutes' 9/13 — first-2-page layout does NOT separate
  decision records from minutes (they are per-TOP excerpts; the decision
  text sits later); ÄA exact-match fragile 0.75→0.25 ('Ergänzungsantrag'
  variant guesses + shared Vorlage form header). Combined n=209.
  Artifacts: `tmp/layout_eval/r2/` + HiDrive `results_round2/`
  (checksum-verified); comparison: `compare_rounds.md`. Chain note:
  `AgendaItem__consultation__Consultation` link table is EMPTY — the
  AgendaItem FK columns `consultationSid`/`meetingSid` are the live route.
- **Round 3 / model comparison 2026-12-06 (LightOnOCR-3-1B grounding,
  HF Jobs)**: same 209 docs via 4 parallel a10g-small jobs (362 pages,
  0 failures, ~$3; prompt `grounding`; fine-grained token needs
  job.write + bucket scopes). Textual fidelity == v2; new structural
  signals (135 table blocks, 130 logo/stamp regions); classification
  verdicts 90% identical — the bottleneck is label semantics, not OCR.
- **Round 4 2026-12-06 (three-way model comparison + storage analysis)**:
  Qwen3-VL-30B-A3B via deepinfra (EMB_KEY) outputs STRICT-JSON layout
  feature vectors directly (362/362 ok, 7.6 min, ~1.3 s/page wall, 4
  workers); deterministic rule layer over v3 grounding
  (`derive_rules.py` → `layout_features_rules.csv`); comparison in
  `v3/results/results_v4_model_comparison.md`. Storage pattern:
  `results_pdf_storage.json` — 390-file sample: median 2 pages/158 KB;
  66% of files 1-2 pages; 8% >12 pages carrying 43% of the 24.7 GB
  ko_pdf bulk; all sampled files have chunk-store markdown. Storage
  feature set & PDF archive proposal: **`improvements/layout/layout-pattern-storage-proposal.md`**
  (change id `add-file-layout-storage`; implementation spec, tasks,
  acceptance criteria); evidence in `improvements/layout/layout-grounding-proposal.md`.
  OPEN OPERATOR DECISIONS (additions): adopt File.layout feature vector +
  backfill path; deep-OCR pass for >12-page docs; cold-storage tier
  policy (archive vs delete) — see the storage proposal §7.
- **Protocol chunk coverage (research 2026-12-06, not implemented)**:
  one-chunk-per-agenda-item does NOT exist today — `chunk_markdown`
  (target 7000 chars) merges 2–5 agenda items per chunk; agenda markup
  varies (plain `TOP n:` lines, `# TOP` headings, `## n.` numbered
  sections, TOC compression, no marker). Research + design in
  **`improvements/protocol-top-segments/RESEARCH.md`** (ground truth =
  meeting→AgendaItem FK list; `File_agenda_segments` offsets design;
  iterative page extension for the 8% truncated protocols; validation
  vs agenda count; open decisions: table vs JSONB, scope
  (1,912 MultiResult files first?), segment-then-complete vs reverse).
- **RAG hallucination hardening (research 2026-12-06)**: assessed
  FareedKhan-dev/rag-zero-hallucinations against our corpus —
  transferable: claim-level verification + calibrated abstention
  (targets the keyless-serving residual in docs/ai-transparency.md),
  multi-hop question decomposition adapted after the query rewrite;
  later: context prefixes (needs agenda segmentation). Write-up:
  **`improvements/rag-verification/RESEARCH-rag-zero-hallucinations.md`**.
- **BM25 signal — IMPLEMENTED, default OFF; change archived 2026-12-07**
  (change `add-bm25-hybrid-search` →
  `openspec/changes/archive/2026-12-07-add-bm25-hybrid-search/`,
  12/12 tasks, `semantic-search` delta synced to the main spec):
  generated `text_tsv`
  tsvector + GIN on `File_chunks` (migration
  `scripts/bm25_tsv_migrate.py`, 96,087 chunks, 79 s), fourth fusion
  signal `bm25` in `src/search/pgHybridSearch.py`, kill switches
  (`search.bm25_recall` default false / `RISKI_BM25_RECALL=0`).
  Golden-set gate says **stay off for now** — identifier-heavy queries
  gain nothing in the fused top-10 (trigram+phrase already cover),
   single-entity queries reorder strongly at weight 0.8 — details +
   acceptance thresholds in **`docs/bm25-golden-set.md`** (report moved
   out of gitignored `results/` 2026-12-07; query input tracked at
   `data/eval/bm25_golden_queries.json`; raw run artifacts stay on disc
   under `results/`, never git). Leftovers:
   labeled /ask golden set (queries are POSTed, not logged with text;
   labels attach to the tracked input `data/eval/bm25_golden_queries.json`),
   weight sweep for single-entity queries, recalibrate
   `bm25_floor`/`bm25_ceiling` after a weight choice; ParadeDB
   `pg_search` remains the escalation only if `ts_rank_cd` proves
   insufficient. Story-topic A/B (41 `stories/` headlines vs kg_groundings
   evidence recall, 2026-12-07, `results/bm25_stories_report.md` on disc):
   top-10 identical on 40/41 topics, recall unchanged — AND-matching
   empties on the 5.7-term-average topic class; confirms the OFF gate.

## 34. restart-api.sh preloads the local ollama embedding model — change
##      `restart-api-preload-ollama-embed` — DONE in-repo 2027-01-02 (live
##      evidence on this box)

- **What**: the API restart flow (`scripts/restart-api.sh`) now leaves the
  configured embedding model resident BEFORE uvicorn starts — but ONLY when
  `EMB_URL` (via `src.remote`: private.py → env → shipped-template anchor)
  resolves to a LOCAL (loopback) ollama endpoint. New helper
  `src/remote/ollamaPreload.py` (`python3 -m src.remote.ollamaPreload`),
  always-exit-0 with one decision line per path: knob off → disabled line;
  non-local origin (cloud APIs, remote/shared ollama servers) → ONE skip
  line and ZERO network I/O (a restart never pins a model on a server it
  does not run on — owner rule settled in the propose phase); loopback
  non-ollama service → skip line after the `/api/version` probe; model
  resident (`/api/ps`, `:latest`-normalized match) → confirm line, no
  load; `/api/ps` unavailable → idempotent-load fallback; cold model →
  native `POST /api/embed` with the `keep_alive` lease (the endpoint
  preloadModel.php's `/api/generate` would fail for an embedding-only
  arch); unreachable/load-failure → warning line, API starts anyway
  (`remote-llm-client` semantics preserved: no dummy vectors, caller owns
  degradation).
- **Knobs** (config-anchored, single source `config/instance.yaml.template`,
  ALIASES rows in `src/instanceConfig.py`): `remote.ollama_preload` (default
  true, `RISKI_OLLAMA_PRELOAD`), `remote.ollama_preload_timeout` (120 s,
  `RISKI_OLLAMA_PRELOAD_TIMEOUT`), `remote.ollama_keep_alive` (`"-1"` = pin
  in memory, `RISKI_OLLAMA_KEEP_ALIVE`).
- **Live finding (ollama wire form)**: ollama REFUSES `keep_alive` as a
  JSON string `"-1"` (Go duration parser: `missing unit in duration "-1"`,
  HTTP 400) — the helper maps numeric knob strings to JSON numbers (the
  preloadModel.php contract sends `-1` unquoted); duration strings
  `"5m"`/`"24h"` pass verbatim. Caught on the first live run, fixed, and
  covered by `TestKeepAliveWireForm`.
- **Reference**: `/var/www/html/llama/platane/php/preloadModel.php` (same
  ollama server, chat model granite4.1:3b, unconditional `/api/generate`
  + `keep_alive: -1` + die-on-error) — our differences are deliberate:
  embedding-native endpoint, conditional on non-residency, non-blocking.
- **Evidence (2027-01-02, `.venv311`)**: cold case — `ollama stop
  bge-m3:latest` (empty `ollama ps`) → `./scripts/restart-api.sh` printed
  `loaded and pinned: bge-m3:latest (keep_alive=-1)` BEFORE the API start
  line, `ollama ps` UNTIL **Forever** (vs the former ~5-minute countdown),
  `/health` ok; resident case — repeat run printed `already resident:
  bge-m3:latest (until …) — no load issued`. Unit:
  `src/tests/test_unit_ollamaPreload.py` 26 hermetic tests (per-path
  decisions, remote-origin ZERO-HTTP assertion, wire forms, exit-0 CLI);
  instanceConfig sweep 35 passed (4 new alias/anchor tests); full unit
  sweep 937 passed / 9 skipped / 1 failed — the failure is the PRE-EXISTING
  calendar-dependent `test_unit_pgIntentRouter.py::TestLiveDb::
  test_month_without_year_resolves_current_year` (todo §29 v5, fails
  identically on pristine origin/main). Guards green (verbatim-env-default,
  shipped-template parity, path-literal).
- **Docs synced**: README Setup (new "Local ollama embedding + API-restart
  warmup" bullet incl. knob aliases + `ollama pull` runbook), `API.md`
  restart step list (warmup is step 2 of 5), helper module docstring
  (decision catalog).
- **Operator actions**: hosts serving the API with a local-ollama
  `EMB_URL`: pull this revision (live `config/instance.yaml` needs NO edit —
  the three keys ship in the template; add pins only for a non-default
  lease/timeout), then the next `./scripts/restart-api.sh` pins the model.
  If the load warns "model not found": `ollama pull bge-m3` on that host.
  Cloud (deepinfra/ionos) or legacy `:8085` instances: behavior unchanged,
  one skip line extra in the restart output.
- **Rollback**: revert the commit — the script loses the warmup block and
  the ALIASES rows/template keys die with it (knobs are only read by the
  removed helper).
