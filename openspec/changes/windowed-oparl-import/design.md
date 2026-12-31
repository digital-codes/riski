# Design

## Context

`pgGen.main` re-derives navigation/schemas and import data with three
full-corpus contracts (see proposal `Why` + code refs):
1. `pass1_collect` (pgGen.py:314-361) parses ALL files →
   `entities[(table,oparl_id)]` + `url_to_key[URL]`,
2. `detect_relationships` (367-409) infers per-table FK geometry from
   the VALUE SHAPE of entities (url string / dict-with-id / list),
3. `insert_all` (776+) resolves association targets via `url_to_key`
   and upserts by `oparlId` (each main table carries an indexed
   `oparlId` column; association resolution is idempotent for
   already-ingested entities).

On the deployment share (106k FUSE files) 1 alone is prohibitive; the
DB has all previous rows+links, so for an UPDATE only the window plus
miss-closure can be authoritative.

## Approach: DB-anchored window import (default), legacy full scan fallback

### 1. Import scope abstraction

`pgGen.main(directory, window_files: list[str] | None = None,
scope: 'window'|'legacy')` (syncIncremental passes
`window_files`, CLI solo keeps legacy `directory` unless
`instance-config/import.scope = window` with move semantics later).
Legacy mode = today's code path, byte-equal: full listing, full
geometry derivation, same resolve order.

### 2. Windowed PASS 1

- `pass1_collect(directory)` gains `file_filter: Callable[[str],
  bool] | None` — in window mode the `iter_json_files` listing walks
  ONLY the window file set (no full glob; the window list comes from
  the run's crawl output — `oparlUpdateRunItems` rows / the sync runs
  retained window file names, not a directory enumeration).
- Window completeness: a windowed file set MUST retain each touched
  listing file (pagination files of filtered collections fetched in
  this run) so embedded entities of changed listings arrive together —
  same "listing saves individually" dedup semantics as today, with
  `modified` newer-wins INSIDE the window.

### 3. UrlResolver (new, `src/pgGenUrlResolver.py`)

Resolution order for ANY reference URL `u`:
1. window `url_to_key` (already covers embedded objects of window
   files);
2. **DB `data`-JSONB reconstruction**: the reference's row is
   materialized back into the in-memory model — every main table
   stores the full raw payload in its `data` column (pgGen.py:480,
   written at :725; Person payload is name-redacted at :750 which is
   resolution-irrelevant). Reconstruction: `Entity(key, raw,
   sources={'db:<oparlId>'}, …)` + RECURSIVE registration of its
   embedded sub-entities in the window maps (same collect path as
   file parsing — no second traversal model), so `url_to_key` grows
   DB-side as the import walks; `modified` newer-wins compares
   against the window copy (the DB raw payload carries the orginal
   `modified` timestamp, enabling the same dedupe rule as file-based
   merging).
3. **Lazy full-cache read** (third tier, bounded): locate the file
   that contains `u` only for URLs that have NO DB row — a full
   read of `url → file` DID exist: a lightweight per-collection
   candidate scan from the URL path is enough (Karlsruhe layout
   `/bodies/0001/<collection>/<id>`); parse ONLY that file, register
   its embedded entities in the window maps (miss-closure), repeat
   once;
4. still unresolved ⇒ counted miss; association SKIPPED but LOUD
   (report line + per-table counters), never silent.

### 4. PASS 2/3 geometry from the DB in window mode

`detect_relationships`/`detect_scalar_columns` remain pure functions
(unchanged for legacy). Window mode keeps their derivation for
NEW/in-window tables but seeds it with DB state first:
- existing table/column/association DDL is read live (inspect) and
  DOMINATES (a field already wired as assoc-link cannot silently
  become single-FK or disappear because the window blurs its
  geometry);
- historical value shapes for type inference: `data` payloads are the
  same shape-mining feed `detect_relationships` uses on files —
  sampled for the touched tables from the DB rows (cheap JSON extract
  per type histogram; no crawl-cache access);
- only genuinely new fields derive types from window samples;
- conservation tests
  (`migration_preservation_snapshot`/`verify_preservation`) already
  guard the run; add a unit guard asserting window geometry ⊇ DB
  geometry for the touched tables (no shrink).

### 5. Bounds and failure semantics

- Distinct miss-URL budget per pass (default 200, knob
  `import.miss_budget`): under budget → lazy file reads; over → the
  import logs louder but CONTINUES with planned skips (report-only
  counters) — silent link dropping never re-enters in window mode (the
  legacy skip of a whole URL-missing entity remains only in legacy
  mode).
- The window module keeps `sources` provenance so the consistency
  helpers (stage ledger, run counters) behave unchanged.

## Trade-offs / risk notes

- DB-reconstructed entities may be staler than the disk copies (their
  JSONs could hold fresher `modified` syncs from side updates) — that's
  harmless because the file-based window entities merge with
  `modified` newer-wins (same rule as the on-disk merge), so the
  winner never regresses.
- The window file list must be exact; the crawl-side
  `oparlUpdateRunItems` rows + listing names suffice (sync computes
  it — no new listing-cache state).
- The bulk import (`DROP_ALL`, `--force`) keeps the legacy full-scan
  explicitly; risk of divergence contained to one code path — the
  architecture difference is what the kill switch exposes.
- Resolved-from-DB URLs regenerate `sources` provenance as
  `db:<oparlId>` so the consistency helpers (stage ledger, run
  counters) behave unchanged.

## Open Questions

(none — direction fixed by owner 2026-12-31; performance target: no
run on the deployment host ever enumerates the full json_dir.)
