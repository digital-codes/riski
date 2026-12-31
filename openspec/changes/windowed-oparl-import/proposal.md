# Proposal

## Why

`riskiUpdate` never completed on the ka-ris deployment host. Root cause:
the crawl is fully windowed (incremental, healthy download-gate
counters), but the import phase (`pgGen.main(json_dir)`) re-scans the
ENTIRE crawl cache every run — `pass1_collect` enumerated 106,070 JSON
files for a window of ~50 downloads. On the dev box (local disk) that
still completes; on the shared `/mnt_cloud` FUSE tree the pass crosses
every budget and the whole update never finishes. `pgGen`'s
full-directory contract exists for three reasons (schema-dynamic
derivation stays stable, association URLs resolve across older files,
in-run dedup) — all three are satisfiable from the DATABASE for an
update: the DB retains every ingested oparlId, its fields and its
link geometry. Owner decision 2026-12-31: `pgGen` SHALL run windowed
by default and touch `RISKI_DATA_DIR` only for items that do not
(fully) resolve from the database.

## What Changes

- **Windowed PASS 1**: the import consumes only the files of the sync
  window (new/modified entities fetched by the incremental crawl —
  tracked per-run by the sync, e.g. `oparlUpdateRunItems`/staging file
  list). Default behavior: NEVER enumerate the full `json_dir`.
- **DB-anchored resolution — `data` JSONB as the chief source**:
  association/url resolution and FK link targets resolve in this order:
  (1) window files, (2) the ingested database — every main-table row
  carries the FULL raw OParl payload in its `data` JSONB column, so a
  referenced entity can be materialized back into the importer's
  in-memory `Entity` model VERBATIM (recursively, embedded
  sub-entities included, `modified` newer-wins vs. window copies;
  person-name redaction inside `Person.data` is
  resolution-irrelevant), (3) a bounded lazy per-URL read of the crawl
  cache ONLY for explicit misses — a URL that exists neither in window
  nor DB (expected near-zero in steady state). The full corpus is
  never listed.
- **Schema derivation from DB geometry**: for the update path, the
  accumulated DB table/column/link geometry IS the schema (knocked
  from DDL; historical value shapes seed type inference from `data`
  payloads), the corpus derivation (PASS 2/3) runs only over the
  window and only ADDS new columns/tables (create_all /
  add_missing_scalar_columns are already additive). Kill switch
  `RISKI_PGEN_IMPORT_SCOPE=legacy` restores the full-directory scan
  (used by the initial bulk import and `--force`) — **BREAKING for the
  import CLI default flags, none for the pipeline**.
- **Fallback budget + loud logging**: distinct unresolvable miss URLs
  are counted; a per-table miss cap (default 200 distinct URLs/rerun
  batch) turns into a logged, bounded lazy read of the crawl cache —
  and if EVEN THAT fails to resolve a required reference, the import
  records the miss loudly rather than silently dropping links.
- Import maintenance identity unchanged (access_level 999, RLS),
  stage ledger semantics unchanged.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `oparl-import`: gains the windowed import contract (PASS 1 scope =
  sync window; DB-anchored resolution order; fallback bounds; legacy
  kill switch; initial-bulk-import unaffected).

## Impact

- `src/pgGen.py` — windowed scope plumbing (window file list input =
  unchanged CLI when invoked solo; syncIncremental passes the window),
  DB-resolver (`src/pgGenUrlResolver.py` new module: window map → DB
  lookup → lazy file read), PASS 2/3 geometry-from-DB mode, upsert
  semantics unchanged.
- `src/update/syncIncremental.py` — passes the window file list into
  the import phase (files written/retained by this crawl + previously
  unresolved from the run's misses), no other flow change.
- `src/riskiUpdate.py` — unchanged orchestration (phases already
  idempotent).
- Tests: resolver precedence unit tests; PASS 2 schema-stability tests
  (window-only derivation must not shrink existing geometry —
  snapshot-compare vs the DB state before the import); e2e: sync with a
  2-day window imports EXACTLY those items without listing json_dir
  (fixture: force gate `legacy` + 2-item window file).
- No DB migration; no config template change (single env knob +
  instance-config-anchored default `import.scope: window|legacy`).
