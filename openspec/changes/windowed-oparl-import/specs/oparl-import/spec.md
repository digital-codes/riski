# Spec Delta

## MODIFIED Requirements

### Requirement: OParl import consumes the crawl window by default

`pgGen` SHALL run the import against the sync WINDOW (new/modified
entities of this run) when invoked by the update pipeline, and SHALL
NOT enumerate the full crawl cache (`json_dir`) upfront. Resolution
order per reference URL: window-internal map first, then the ingested
database state (`oparlId` universe), then a bounded lazy per-file read
of the crawl cache for explicit misses; misses SHALL be counted and
loudly reported, never silently dropped. The legacy full-directory
scan SHALL remain reachable via `RISKI_PGEN_IMPORT_SCOPE=legacy`
(initial bulk import, `DROP_ALL` rebuild) with today's exact behavior.

#### Scenario: Update import reads only interesting files
- **WHEN** the sync window contains N new/modified entities ( periodic
  update; no prior full listing in the process)
- **THEN** PASS 1 reads exactly the N window files (plus lazily
  resolved miss files, bounded by `import.miss_budget`) and never
  calls a full `json_dir` enumeration

#### Scenario: DB-resolved links stay intact without filesystem reads
- **WHEN** a windowed Paper references an AgendaItem/Consultation whose
  JSON card was crawled months earlier (not in the window files)
- **THEN** the association resolves from the ingested DB row and the
  link is written without any per-file read

#### Scenario: Geometry inherited from the database
- **WHEN** the window covers entities whose tables/columns/link
  geometry already exist in the DB
- **THEN** the windowed derivation is SEEDED from the live DB geometry
  (existing assoc-link fields cannot shrink to single-FK or vanish)
  and only genuinely new fields/types derive from window samples

#### Scenario: Legacy mode keeps byte-equal behavior
- **WHEN** `RISKI_PGEN_IMPORT_SCOPE=legacy` (or the initial bulk import
  path with `DROP_ALL`)
- **THEN** the full-directory parallel-stopgap scan, its geometry
  derivation and its skip semantics run exactly as before (no DB
  seeding; guard asserts legacy imports never touch the resolver)

### Requirement: DB-reconstructable reference resolution via data JSONB
Resolution of any reference URL SHALL prefer the window's internal
maps, then the ingested DB state — the per-row `data` JSONB carries the
FULL raw OParl payload of every ingested entity and a referenced
entity SHALL be materialized into the import model from it (recursive
embedded sub-entities, idempotent upsert on oparlId). Any URL that
resolves from neither window nor DB SHALL trigger a bounded lazy read
of the crawl cache for that URL (single file; never a full
enumeration); failures SHALL count and be reported, never silently
dropped.

#### Scenario: Reference resolves from the data payload alone
- **WHEN** a windowed Paper references an AgendaItem/Consultation whose
  raw payload exists in the DB `data` column (its JSON file need not be
  re-read)
- **THEN** the association resolves by materializing that entity
  (recursively registering its embedded sub-entities), the link is
  written without any crawl-cache read, and the merge rule
  (`modified` newer-wins) applies against window copies

#### Scenario: Filesystem never enumerated in the steady state
- **WHEN** the sync window contains N new/modified entities and every
  associated reference resolves from window or DB state
- **THEN** neither a full `json_dir` listing nor ANY non-window file
  access happens

#### Scenario: Bounded fallback for genuine misses
- **WHEN** a required reference has neither a window copy nor a DB row
  (over `import.miss_budget`)
- **THEN** the import reports the distinct miss URL per table, keeps
  the rest of the import data, and its counts land in the phase
  counters (no silent drop; reportable, budget-bounded)

