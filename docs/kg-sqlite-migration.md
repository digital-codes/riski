# kg SQLite migration — drop the prototype store, live in PostgreSQL

> Change `kg-store-postgres-cutover` (implemented + verified on the dev
> database, 2027-01-02). This is the single reference for the ONE-TIME
> migration of the retired SQLite kg store
> (`results/kg_statements.sqlite`) into the main PostgreSQL database
> (`riski_agentic`, `kg_*` layer).

## 0. TL;DR

The kg pipeline used to write everything into a SQLite prototype store
and publish it into PostgreSQL through `kgMigrate --apply` after every
chain run. Since the cutover, the kg stages write the `kg_*` layer
**directly** and the SQLite file is retired. The existing SQLite
contents are the **source of truth for the one-time migration** — they
are imported verbatim (import, never regenerate; nothing is re-run over
the OParl documents and no model endpoint is billed). The migration is
run by `kgMigrate --import-sqlite` (dry run first) and gated by
per-table counts, status distributions and a frozen golden sample of
statement-bearing pairs.

## 1. Why

- One store: no duplicated data, no SQLite WAL/backup story, no
  dual-store drift (the per-pair status ledger lived in SQLite while
  every consumer read PostgreSQL).
- The pg layer already existed with the right schema (`kg_pairs`,
  `kg_pair_documents`, `kg_pair_links`, `kg_statements`,
  `kg_crosschecks`, `kg_file_meta`, `kg_groundings`,
  `kg_ingestion_runs` — provisioned idempotently by `ensure_ddl`,
  single source in `src/kg/kgStore.py`).
- Durability: the kg layer is inside the regular `riskiUpdate` pg_dump
  snapshot; the former store-backup step (SQLite Online Backup API,
  7-copy rotation) is retired with the file.
- Status repair: the historical interpreter imported every pair at
  `status='identified'` while the SQLite ledger carried the real
  per-pair stage state (8,312 extracted pairs). A cutover WITHOUT the
  backfill would re-extract all of them (≈4 h of deepinfra tokens).
  The backfill repairs the statuses (verbatim) before the chain runs.

## 2. Architecture after the cutover

```text
kgIdentify ─┐                      ┌── kg_crosschecks   (verdicts in place)
kgChains ───┤  typed KgStore (pg)  ├── kg_statements    (request/response/
kgProtocols ┤  upsert-only writes  │                     grounding/author/link)
kgAbstimmung┤  + per-stage cursor  ├── kg_groundings    (materialized by the
kgStatements┤  record_stage_run    │                      fold in the statement run)
kgTagSystemOne ── unified tag store └── kg_ingestion_runs (stages self-record)
```

Nothing writes SQLite in the active pipeline; `src/kg/kgStore.py`
exports `KgStore` (pg-backed default) and `SqliteStore` (legacy reader
for the migrator only). `kgMigrate` survives as the legacy backfill
tool — it is NOT a chain phase anymore (`scripts/kgUpdateVerify.py`
phases: identify → chains → protocols → abstimmung → statements → tags
→ authors → crosscheck-tune; no migrate step, no store-backup step).

## 3. One-time migration runbook (`kgMigrate --import-sqlite`)

Preconditions:

1. **Idle chain** — no kg stage/chain process is running (the layers
   must not change while the resume ledger is read).
2. **Pre-run PostgreSQL snapshot** — the standard `riskiUpdate` run
   takes ONE snapshot per run (2027-01-02: when grounding is selected
   the snapshot is retained past the sync and the chain ADOPTS it via
   `--snapshot skip`/`RISKI_RUN_SNAPSHOT` — no second 1 GB+ dump; for a
   MANUAL backfill take the pg_dump first, rollback point).
3. Credentials: the shared `src.db` engine (RW) — same env/private.py
   contract as every update-pipeline stage.

Commands:

```bash
# 1) freeze + plan — NO pg writes. Deterministically selects the
#    golden sample (≈10 statement-bearing pairs) into
#    results/kg_backfill_golden_sample.json and prints the plan
python3 -m src.kg.kgMigrate --import-sqlite

# 2) review the frozen pre-state evidence (SQLite rows of the sample)
less results/kg_backfill_golden_sample.json

# 3) apply — verbatim import + cutover gates; any gate mismatch fails
#    loudly with the problem list; the SQLite file stays untouched
python3 -m src.kg.kgMigrate --import-sqlite --apply
```

Optional flags: `--store <path>` (source file, default
`results/kg_statements.sqlite`), `--golden-manifest <path>` (default
`results/kg_backfill_golden_sample.json`), `--golden-sample-size N`
(default 10), `--skip-tags`, `--skip-grounding`, `--skip-statements`
(partial phases — but a REAL cutover runs the default full set).

### 4. What the backfill imports (fidelity inventory)

| SQLite table | PostgreSQL target | Notes |
|---|---|---|
| `pairs` (incl. `status`, `pre_stage`) | `kg_pairs` | verbatim statuses/pre_stage (the resume ledger); whole-row overwrite on conflict; sid resolution via `"Paper"/"Meeting" oparlId` joins |
| `pair_documents` (roles + `verify_note`) | `kg_pair_documents` | `doc_key` → `file_sid` via `"File".oparlKey`; verify_note OVERWRITES (source is authoritative) |
| `pair_links` | `kg_pair_links` | relation upserts |
| `statements` (all stages) | `kg_statements` | deterministic order `(pair, stage, doc_key, fields_json)`; doc-level rows resolve `doc_sid`, pair-level rows keep NULL (matches the unique index `(pair_id, stage, COALESCE(doc_sid,0))`); fields land as JSONB |
| `crosschecks` | `kg_crosschecks` | verdict/reason upserts |
| `file_meta` | `kg_file_meta` | chunk counts per file_sid |
| `file_tags` + `doc_qualifiers` | unified assignment store (`TagManager`, scheme `file-tags`) | gated tag import (`verify_tag_counts`: unresolved docs / pair-invalid qualifiers counted, coverage deficit fails); staged values RE-PUBLISH in place on the same stable row (`refresh=True` — the source is authoritative over historical imported confidences; no duplicate rows) |
| `tags` / `qualifiers` | registry (authority) | concepts created on demand by assignment writes; no mirror tables |
| grounding-stage bags | `kg_groundings` | gated import (`verify_grounding_counts`: vocabulary re-validation, response→first-attachment→pair-only anchoring, provenance carried) |

Import is idempotent end-to-end — re-running the apply over the same
SQLite file re-verifies green (the tamper test in
`test_integration_kg_migrate_backfill.py` proves the gate catches a
post-import mutation and the re-import repairs it).

### 5. The cutover gates (what "success" means)

> Gate v2 (deployment finding 2027-01-02, ka-ris host): the first
> deployment run failed on a PRE-POPULATED kg layer — historical
> pre-cutover rows (older statements/crosschecks/pair documents) exist
> there but are absent from the current SQLite source file, and the
> SQLite ledger carries ISO timestamps while pg `session_date` stores
> day precision. The gates were tightened for these facts; semantics
> below.

1. **Source-scoped per-table counts, deficit-strict** — for `kg_pairs`,
   `kg_pair_documents`, `kg_pair_links`, `kg_statements`,
   `kg_crosschecks`, the landed rows for the SOURCE pair keys must
   never be BELOW the run's landed-distinct report (data loss fails);
   a SURPLUS beyond the landed report is historical pre-cutover
   evidence (rows this run did NOT create) and is REPORTED per table
   (`historical-surplus`) without failing.
2. **Status distribution equality, per status** — the pg count of
   `identified`/`statements`/etc. rows scoped to the source pair keys
   must equal the SQLite distribution exactly (the status cold-repair
   in §1 rides on this).
3. **Golden sample (field-by-field)** — the frozen manifest (~10 pairs,
   deterministic md5-ranking over stratified buckets) compares against
   the landed pg rows: pair scalars (with pg `session_date` compared at
   day precision), every document row incl. verify_note, EVERY
   statement row (fields compared **canonically** — parsed JSON
   equality; pg JSONB normalizes key order/whitespace — and compared to
   the `pg_before` freeZe for extras), crosscheck verdict, and the tag
   assignments with confidence/qualifier/source. The manifest carries a
   **pre-run pg freeze** (`pg_before`, captured before any write):
   - a pg row present in NEITHER the source NOR the pre-run freeze
     ⇒ **FAIL** (regeneration guard);
   - a pg row byte-identical to the pre-run freeze and absent from the
     source ⇒ tolerated and reported as historical (e.g. author rows
     from pre-cutover chain imports);
   - all source rows must land verbatim (MISSING ⇒ FAIL).
   `golden_problems: []` + no deficit + statuses exact ⇒ the run
   prints `cutover gate ok: statuses=? historical-surplus=?` and
   records the `backfill` cursor row.

### 6. After the migration

- Run the regular pipeline once (`python3 src/riskiUpdate.py`): the kg
  phases write pg directly — no migrate phase in the log, previously
  extracted pairs skipped without re-billing, row deltas only on
  genuinely new pairs.
- Pre-state evidence — two layers (a plain pre-backfill file md5 was
  NOT recorded on the deployment hosts; the manifest IS the recorded
  pre-state and the file is verbatim-frozen by the gates):
  1. **Manifest-identity check** (proves the SQLite file is unchanged
     since its freeze; run with the chain idle):
     ```bash
     cp results/kg_backfill_golden_sample.json /tmp/kg_manifest_ref.json
     python3 -m src.kg.kgMigrate --import-sqlite \
         --golden-manifest results/kg_backfill_golden_sample_check.json
     python3 - <<'PY'
     import json
     ref = json.load(open('/tmp/kg_manifest_ref.json'))
     chk = json.load(open('results/kg_backfill_golden_sample_check.json'))
     for k in ('counters', 'status', 'sample'):
         assert ref[k] == chk[k], f'{k} differs'
     print('sqlite pre-state identical:',
           ref['counters']['pairs'], 'pairs', ref['status'])
     PY
     ```
     (`pg_before` is intentionally NOT compared — after the apply it
     legitimately reflects the repaired pg state.)
  2. **Archive hash** — record the file digest AT ARCHIVE TIME as the
     cold-recovery anchor:
     ```bash
     md5sum results/kg_statements.sqlite \
         > results/kg_statements.sqlite.retired-<date>.md5
     mv results/kg_statements.sqlite \
        results/kg_statements.sqlite.retired-<date>
     ```
- Archive cold (never delete). The manifest + gate JSONs stay in
  `results/` as migration evidence.

### 7. Rollback

Revert the cutover commit and restore the pre-run pg snapshot. The
SQLite file is never modified during the migration (the store class
opens it read-only in spirit — no SQLite write happens in the
backfill) — the old SQLite-based pipeline path is exactly one revert
away, with the manifest + archive hash as the file-integrity anchors.

## 8. Verification evidence

- **Deployment finding (ka-ris host, 2027-01-02 13:16 run, gate v1)**:
  the first production apply landed everything (tag gate, grounding
  gate, status repair green) but failed the v1 gates on the
  pre-populated kg layer: day-precision `meeting_date` strings,
  historical author/statement/crosscheck rows beyond the current
  source file, and first-wins tag confidences. `docs/` gate semantics
  above (v2) were shipped in response; the identical dry-run golden
  selection on the dev DB (10 pairs) proved the deterministic
  selection cross-host.
- **Dev-DB full run (gate v2)**: `cutover gate ok` with per-status
  distribution exactly equal to the SQLite source (identified 71 /
  statements 8,312), historical surplus reported (pair_documents +55,
  pair_links +24, statements +7,784, crosschecks +1,333), tag gate
  green with the staged values re-published in place
  (`kg_tags_new_rows: 0`), and the SQLite file hash UNCHANGED
  end-to-end (import, never regenerate).
- Unit suites: `test_unit_kg_store.py` (legacy + pg store, 18 tests),
  `test_unit_kg_cutover_ports.py` (17 wiring/guard tests),
  `test_unit_kg_chains.py` (SqliteStore fixtures).
- Integration (RW-gated): `test_integration_kg_migrate_backfill.py` —
  freeze-then-land over a live fixture store (REAL Paper/Meeting/File
  parents), real-status landing, verify_note/chain-link/file_meta
  assertions, gates green, tamper caught, idempotent re-import green;
  `test_integration_kg_migrate_tags.py` (gated tag phase), plus the
  kgMigrate grounding gates.
- Full unit sweep on the dev box: 903 passed / 1 skipped / 1 failed —
  the pre-existing calendar-dependent `pgIntentRouter` live test
  (documented in `docs/todo.md` §29).

## 9. Related documents

- `docs/kgMigrateKnit.md` — the migrator history + the same runbook
  (this file is the migration reference).
- `docs/kgStatus.md` — live store census (pg-based since the cutover).
- `docs/kg-extraction-structure.md` — architecture map with the store
  rows updated to the cutover state.
- `docs/todo.md` §33 — the change's operator checklist (deployment
  host: ka-ris).
