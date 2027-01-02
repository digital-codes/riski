# oparl-import Specification

## Purpose

Covers acquisition of OParl open-data into the `riski_agentic` database: full schema generation/import of OParl entities with relationship and typed-column detection, plus incremental crawling of the Karlsruhe RIS OParl API.

## Requirements

### Requirement: Full schema generation
The schema generator SHALL crawl the OParl API starting from the system root, detect entity types and their relationships, create main tables plus many-to-many association tables (typed scalar columns derived from observed JSON, JSONB payload preserved), and import all discovered entities. Re-runs SHALL detect pre-existing tables and preserve existing data instead of dropping them, recording a preservation snapshot of what was found. For person records the PRIVACY boundary (capability `person-privacy`) modifies this contract: the stored JSONB payload SHALL be redacted of name-bearing keys, the name columns `name`, `givenname`, `familyname` SHALL be left without values, and the display name SHALL be encrypted into `"Person_meta"` with the configured public key — after the migration cutover an import of name-bearing person records without a configured public key SHALL fail loudly instead of silently storing or dropping plaintext names.

#### Scenario: Import into empty database
- **WHEN** the generator runs against a database without OParl tables and a reachable OParl endpoint
- **THEN** main and association tables for the OParl entity types exist and contain the imported entities with their `oparlKey`/`oparlId` and JSON payload

#### Scenario: Re-import preserves data
- **WHEN** the generator is run a second time on a database that already contains imported entities
- **THEN** existing rows are preserved (not dropped) and the run reports the preserved state

#### Scenario: Person import stores no plaintext names
- **WHEN** a person record with display name is imported and the public key is configured
- **THEN** the person row is name-free, the stored JSONB payload carries no name-bearing keys, and the encrypted name is present in `"Person_meta"` for that person

#### Scenario: Person import convergence on re-import
- **WHEN** the same person is re-imported with an updated display name
- **THEN** the existing `Person_meta` row is updated in place (same person reference, new ciphertext and `key_id`), not duplicated

### Requirement: Project schema maintenance
The generator SHALL be able to ensure the project's own tables and indexes (streets, districts, content embeddings and related semantic-layer tables) exist without importing OParl data, via a schema-only mode.

#### Scenario: Schema-only migration
- **WHEN** the generator runs in schema-only mode against a database lacking the project tables
- **THEN** the project tables and indexes are created and no OParl crawling happens

### Requirement: Incremental update
The incremental updater SHALL crawl the OParl API from the last recorded run state, download new or modified JSON/PDF documents, upsert changed entities, and store the new run state (baseline for the next crawl) in the tracking table. Every crawl run SHALL additionally be recorded in the database: one run row (with timestamps, the crawl baseline, success state and totals) plus a per-element log of every new or modified entity (element type, `oparlId`, `oparlKey`, status `new` or `modified`) and per-type counts of new and modified elements. The `last_run.txt` file SHALL be ignored completely: the tracking table is the sole source of the crawl baseline, and when the table has no rows the updater SHALL fall back to an epoch baseline, fetching everything. The timestamp filter SHALL be applied to **every** crawled collection — using the OParl 1.1 spelling `modified_since` (so entities modified after creation are included; the API silently ignores the camelCase variant) with `created_since` as fallback, requesting large page sizes. Every fetched collection page SHALL be validated against the baseline: an honouring filter can never return items older than it, so a violating page triggers the fallback chain (next filter parameter, then a full fetch), and the run record SHALL mark full-fetched collections (`full_fetches`). Per the OParl 1.1 update mechanism, only the filtered collections, their pagination and PDF downloads SHALL be fetched — resource references inside items SHALL NOT be dereferenced (all entity types are covered by their collections).

#### Scenario: First run records state
- **WHEN** the updater runs and the tracking table has no rows (`last_run.txt` is ignored regardless of its content)
- **THEN** the crawl uses an epoch baseline, fetching everything, and the run is recorded in the table with that baseline and totals

#### Scenario: Second run only fetches changes
- **WHEN** the updater runs again after at least one recorded run and the API reports entities modified after that run's state
- **THEN** only those entities are fetched and upserted, the baseline comes from the latest table row (no file-based state is consulted), and each fetched entity appears in the run's item log with status `new` or `modified`

#### Scenario: All collections are filtered
- **WHEN** an incremental run starts with a tracked baseline
- **THEN** every collection request (consultations, papers, agendaItems, meetings, people, files, memberships, organizations, locations, bodies) carries a timestamp filter (`modified_since` or `created_since`), not only the bodies collection

#### Scenario: Resource references are not dereferenced
- **WHEN** a fetched collection page contains URLs of unchanged resources
- **THEN** only pagination links and PDF downloads are enqueued; individual resource references are not fetched (the filtered collections cover all entity types)

#### Scenario: Modified-after-creation entities are captured
- **WHEN** an entity was created before the baseline but modified after it, and the endpoint supports `modifiedSince`
- **THEN** the entity is fetched and logged with status `modified`

### Requirement: No phase enumerates the crawl cache
Every update phase SHALL touch only the crawl window (the files/named
paths this run produced) or the DB — never a full listing of
`json_dir`/`pdf_dir`/`ko_extracted` over the shared cache. Overrides:
`import.ocr_scope` / `import.summarize_scope` = `legacy` for explicit
one-off backfills (env `RISKI_OCR_SCOPE` / `RISKI_SUMMARIZE_SCOPE`).

#### Scenario: OCR phase with no writer traffic
- **WHEN** the crawl wrote no PDFs (empty window) in window scope
- **THEN** the OCR phase is empty (a full enumeration of the pdf cache
  would have hung the run on the deployment share)

#### Scenario: Summaries phase in window scope
- **WHEN** the OCR phase produced K markdown files for this run
- **THEN** the summaries phase reads only those K files (per-file
  CUTOFF classification) — a corpus-wide read of ~100k markdown files
  over the FUSE share no longer happens

#### Scenario: Enrichment phases narrowed to the run's items
- **WHEN** the update run carries a sync window (content/tags/
  teasers/geo file+item lists; the item log resolves AgendaItem sids
  via `oparlUpdateRunItems`)
- **THEN** the content phase maps ONLY the window stems (no `ko_sums`
  tree listing), the tags passes scan only the window sids
  (`--sid-file` across papertype/regex/llm), teasers process only the
  window Files (`--ids-file`), and geo matches only the window Files
  (`--sid-file`) plus the window AgendaItems (`--items-file`)

#### Scenario: Empty window means empty pass
- **WHEN** a run's sync window carried no items (or the list resolved
  to zero sids/stems)
- **THEN** every such phase is an EMPTY pass with a loud summary
  (never a full-corpus/fallback rescan); the CLI-only paths (no
  window attribute) keep the legacy full behavior for backfill runs

### Requirement: Windowed import (change windowed-oparl-import, 2026-12-31)
The import SHALL consume the sync WINDOW — the file list the crawl wrote
in this run (captured per file) — and SHALL NOT enumerate the full
crawl cache (`json_dir`) upfront. Resolution order for reference URLs:
(1) window-internal maps, (2) the ingested database — every main-table
row keeps the FULL raw OParl payload in its `data` JSONB column, so a
referenced entity materializes back into the import model (recursive
embedded sub-entities, `modified` newer-wins, sources `db:<oparlId>`),
(3) misses counted loudly (per-table `import.miss_budget` escalation)
and never silently dropped. Window-derived geometry SHALL be guarded
against shrink: a field whose `*Sid` column exists in the realized DDL
cannot fabricate a same-named scalar column. The pre-run snapshot dump
SHALL be deleted when the incremental sync finishes successfully
(owner retention policy — recovery window closed; only this run's
exact dump file). The legacy full-directory scan SHALL remain reachable
via `RISKI_PGEN_IMPORT_SCOPE=legacy` (initial bulk
import/rebuild).

#### Scenario: Update import reads only its window
- **WHEN** the sync window contains N new/modified entities
- **THEN** PASS 1 parses exactly the N window files (plus DB-resolved
  closures), never a full `json_dir` enumeration

#### Scenario: DB-resolved links without cache reads
- **WHEN** a windowed Paper references a Consultation crawled months
  earlier (payload exists in the DB `data` column)
- **THEN** the association resolves from the data payload without any
  crawl-cache read and the FK/association rows land through the DB
  `oparlId → sid` map

#### Scenario: Geometry stays realized-DDL-stable
- **WHEN** the window fails to resolve a field the realized DDL already
  wired as a link (`<field>Sid` exists)
- **THEN** the conflicting window scalar candidate is dropped with a
  loud counter (no schema fork), and misses are budget-bounded
  (`import.miss_budget` name in the report)

#### Scenario: Pre-run snapshot retention follows sync success
- **WHEN** the incremental sync finishes successfully (or fails)
- **THEN** this run's pre-run dump is deleted (resp. retained on
  failure/share-error), recorded in the sync counters; other dumps are
  untouched

#### Scenario: Endpoint ignoring the filter falls back
- **WHEN** a collection returns the same unfiltered result set despite a timestamp filter (or rejects the request)
- **THEN** the collection is fetched in full for this run, a warning is logged, and the run record marks the collection as full-fetched

### Requirement: Run tracking tables
The system SHALL maintain additive tracking tables for crawl runs: `oparlUpdateRuns` (one row per run: timestamp, start/end, baseline, success flag, totals), `oparlUpdateRunItems` (one row per new/modified element: run reference, element type, `oparlId`, `oparlKey`, status `new`/`modified`), and per-run, per-type summary counts (`new_count`, `modified_count`). The tables SHALL be created automatically if missing and SHALL be readable by the read-only role.

#### Scenario: Tables created on first tracked run
- **WHEN** the updater runs against a database without the tracking tables
- **THEN** both tables are created and the run's rows are inserted

#### Scenario: New and modified elements are distinguishable
- **WHEN** a run fetches a resource whose output file did not exist and another whose stored copy is older than the fetched version
- **THEN** the item log contains a row with status `new` for the first and status `modified` for the second, and the per-type summary reflects both counts

#### Scenario: Run without database access reports the failure
- **WHEN** the database is unreachable during a crawl
- **THEN** the crawl completes its fetches with an epoch baseline, the missing run record is clearly reported (error, not silent), and the next run retries baseline resolution from the table

#### Scenario: Counts per type are queryable
- **WHEN** a run recorded 3 new and 2 modified `Paper` elements
- **THEN** the summary row for that run and type shows `new_count = 3` and `modified_count = 2` without requiring aggregation over the item log

### Requirement: One-command synchronisation
The system SHALL provide a single entry point that performs an incremental crawl followed by importing the fetched data into PostgreSQL (reusing `pgGen`'s additive upsert import), so that one command brings the database from the last tracked baseline to the current API state. The crawl's end state SHALL only be recorded as advanced when the import phase completed successfully.

#### Scenario: Single command updates the database
- **WHEN** the synchronisation entry point runs against a tracked baseline
- **THEN** the incremental crawl fetches changed resources and the import upserts them into PostgreSQL without a separate manual `pgGen` invocation

#### Scenario: Import failure does not advance the baseline
- **WHEN** the import phase fails after a successful crawl
- **THEN** the error is reported, the run row is finished with `success=false`, and the tracking table's end state is not advanced, so the next run re-fetches the same resources

### Requirement: Instance-configured crawl targets and transport
The incremental updater SHALL take the crawl root (OParl system URL), the
bodies to crawl, page size, request delay and URL-rewrite rules from the
instance configuration (see the `instance-config` capability) instead of
module constants; the CLI flags SHALL override the config, and absent both,
today's Karlsruhe defaults apply. The bodies SHALL be enumerated from the
OParl system object (optionally filtered by configured body IDs) rather
than a hardcoded body ID.

#### Scenario: Crawl against another backend
- **WHEN** the updater runs with an instance config naming a different
  OParl system URL and data directories
- **THEN** all 9+ collections of every discovered body are crawled with the
  same incremental mechanics (modified_since-first, page validation,
  fallback ladder) into the configured directories

#### Scenario: Karlsruhe default unchanged
- **WHEN** no instance config and no CLI flags are given
- **THEN** the crawl targets today's Karlsruhe system, folders and
  transport parameters exactly

### Requirement: Database-backed download gate
The crawler's file download layer SHALL consult the database ingest gate instead of trusting download-folder existence alone, and SHALL NOT require API modification timestamps (they are not reliably present across deployments): known, fully ingested, past-classified files with a known checksum are not re-downloaded (rolling verification re-hashes a bounded sample), future/unknown files download for checksum comparison, and new files download as before; where the deployment provides `modified` timestamps they refine the past-skip, never gate it. The download decision counters (skipped unchanged, downloaded for checksum, hash changed, rolling-verified) SHALL be reported per run. Folder existence remains a cache speed-up for new/changed files, never the skip authority.

#### Scenario: Known past file not re-downloaded
- **WHEN** the crawl reaches the PDF download of a past-meeting file that is fully ingested with a known checksum
- **THEN** the PDF is not downloaded and the run counters record the skip

#### Scenario: Timestamp accelerator where available
- **WHEN** the deployment's payloads carry `modified` and a fully ingested past file reports a newer timestamp than its stored ingest date
- **THEN** the file downloads, checksums, and reprocesses on hash change

#### Scenario: Deployment without timestamps still gates correctly
- **WHEN** the API pays no modification timestamps for a collection
- **THEN** the skip decision falls back to classification + checksum + rolling verification, and the run still completes with correct counters
