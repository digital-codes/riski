# kg-postgres-store

## ADDED Requirements

### Requirement: Direct stage writes over the kg layer
Every kg stage SHALL write its outputs directly into the typed `kg_*`
tables of the main PostgreSQL database (pairs, pair documents, pair
links, statements, crosschecks, grounding records, file meta) through
the shared database access layer, and SHALL NOT create or write any
SQLite file in the active pipeline.

#### Scenario: Stage writes land directly
- **WHEN** the identification stage reports newly identified pairs
- **THEN** those pairs already exist as `kg_pairs` rows (with their attachments in `kg_pair_documents`) without any subsequent publication or import phase

#### Scenario: No SQLite artifacts in the chain
- **WHEN** the full kg stage chain runs end-to-end
- **THEN** no SQLite file in the results directory is created or modified, and the store resolves exclusively through the shared PostgreSQL engine

### Requirement: Direct tag and qualifier writes to the unified store
Tag and qualifier assignments by kg stages SHALL be written directly
into the unified assignment store (registry pair validation applied),
and stage writes SHALL stay upsert-based so an interrupted stage is
recoverable by re-running it without duplicating rows.

#### Scenario: Tag writes bypass any staging store
- **WHEN** the SystemOne tagging stage classifies a document
- **THEN** its tag/qualifier assignments appear directly in the unified assignment store (registry pair validation applied), with no staging copy awaiting a later import

#### Scenario: Interrupted stage re-run recovers
- **WHEN** a kg stage is terminated mid-run and re-launched
- **THEN** its writes resume as upserts and re-running the stage produces no duplicated rows

## MODIFIED Requirements

### Requirement: Idempotent migrator with verification gates
The migrator (`kgMigrate.py`) SHALL be the legacy one-off backfill tool
that imports a retired SQLite staging store into the kg layer
(selected by its explicit `--store <path>` argument): it SHALL run
dry-run by default, apply only on an explicit flag, upsert every row
(ON CONFLICT semantics), resolve sids before writing, abort on
pair-parent resolution misses in apply mode, and verify per-table row
counts against the SQLite source after import; the backfill SHALL
import the SQLite store's contents as-is (evidence rows, verdicts,
provenance inside stored fields, the pair status ledger, and tag rows)
— migration SHALL NOT regenerate evidence from source documents, and
regeneration is reserved to the stages' own increment rules after the
cutover; before an apply, the migrator SHALL freeze a deterministic
golden sample of statement-bearing pairs from the SQLite source
(~10 pairs, stratified across statement stages, grounding bags,
author rows, verify_note attachments, chain members and both pending
vs extracted statuses, chosen reproducibly so the same set is
comparable across dry-run and apply) into a manifest file INCLUDING
the pre-run freeze of the sampled pairs' current PostgreSQL rows, and
after
the import SHALL compare the landed PostgreSQL rows field-by-field
against that frozen sample — JSON payloads compared canonically
(parsed content equality, not raw text bytes) with NULL-aware
doc-key semantics and day-precision date comparison (pg `session_date`
is a DATE; the SQLite ledger may carry ISO timestamps) — and SHALL
fail verification on any mismatch EXCEPT rows that are extra in pg
but byte-identical to the pre-run freeze (historical pre-cutover rows
the current source file no longer contains); such historical extras
SHALL be reported as retained evidence while a pg row that is in
NEITHER the source NOR the pre-run freeze fails (regeneration guard);
the count gate SHALL be scoped to the source pair keys, fail only on
a deficit (a landed source row missing) and report a historical
surplus; the
tag phase SHALL
remain an explicit, idempotent import of SQLite staging tag rows into
the unified tag assignment store (registry pair validation as the
authority, its own verification gate with rejects counted) whose
staged values are re-published in place on the same stable row (value
refresh; re-runs never add duplicate rows); the full
grounding import with its validation gates SHALL remain available
inside the same backfill. The migrator SHALL NOT be part of the
regular update chain, and once a backfill run has verified cleanly the
retired SQLite file SHALL not be re-imported.

#### Scenario: Dry run lists without writing
- **WHEN** kgMigrate runs without the apply flag against a fresh database
- **THEN** it reports planned inserts per table and row-resolution misses, and no `kg_*` table gains rows

#### Scenario: Verification mismatch aborts apply
- **WHEN** a post-import check finds a landed source row missing on a sampled pair (or a source row count deficit)
- **THEN** the migration reports the deficit/problem list and does not report success

#### Scenario: Historical pre-cutover rows are retained, not gated away
- **WHEN** the deployment kg layer carries rows from historical pre-cutover imports that the current SQLite source file no longer contains (e.g. older statements, crosschecks, pair documents), and the backfill runs
- **THEN** the count gate reports the per-table surplus as `historical-surplus` evidence, the per-status distribution equals the source exactly, every source row lands verbatim, and the gate passes — provided no row changed that was not in the pre-run freeze

#### Scenario: Tag import gate counts source and store rows
- **WHEN** the tag import phase applies SQLite `file_tags`/`doc_qualifiers` rows into the unified assignment store and the post-import verification runs
- **THEN** the run reports the SQLite source count, the published store rows, and the rejected (pair-invalid) attempts separately, and a deficit between expected and published counts fails verification instead of reporting success

#### Scenario: Tag import re-run does not duplicate
- **WHEN** the tag import phase runs twice with the apply flag over the same retired staging store
- **THEN** the store keeps one row per item-tag stable key (first-wins semantics preserved) and the gate reports issuer and store counts without counting re-writes as new rows

#### Scenario: Imported evidence is never regenerated
- **WHEN** the backfill applies a store carrying extracted statements, grounding bags, cross-check verdicts and the pair status ledger
- **THEN** the rows land as-is (fields and statuses preserved, a sampled fields_json comparison matches the SQLite source, pairs marked extracted stay out of the statements queue), and no stage re-runs over pre-cutover pairs except through its own post-cutover staleness rules

#### Scenario: Frozen golden sample verifies verbatim landing
- **WHEN** the dry run freezes a pre-selected sample of statement-bearing pairs into a manifest before any write, and the apply migrates the store
- **THEN** every sampled pair row, document attachment, statement row (request/response/grounding/author/link stages), cross-check verdict and status field in PostgreSQL equals the frozen sample content (JSON compared canonically, NULL-aware doc keys), and any mismatch fails the verification gate instead of reporting success

#### Scenario: Migrator is not a chain phase
- **WHEN** the regular update chain's kg phases run end-to-end
- **THEN** no migration phase is invoked; the kg layer row deltas are produced directly by the stages

### Requirement: Incremental ingestion contract
The kg layer SHALL remain current as new documents arrive through the
regular update workflow: each stage writes the kg layer directly and
records its progress in a per-stage cursor (`kg_ingestion_runs` with
`last_synced_at`, `last_status`, `last_count`), re-runs merge via
upserts, new pairs start at `identified`, outcomes upgrade only by
evidence-signal priority, refreshes peg on OParl `modified`
timestamps, and source deletions map to `status='retired'` without
deleting statement/evidence rows.

#### Scenario: New documents join on the next run
- **WHEN** `syncIncremental` adds new papers/consultations and a kg pipeline run follows
- **THEN** kgIdentify creates new `kg_pairs` rows for the new documents without duplicating existing rows, and the cursor table records the stage's completion

#### Scenario: Better evidence upgrades the outcome
- **WHEN** a pair's outcome was derived from partial signals (`db-partial`) and a later run attaches a verified protocol (signal `protocol`)
- **THEN** the outcome and signal upgrade to the stronger evidence and the earlier weaker value is not restored by subsequent weaker runs

#### Scenario: Source deletion retires rather than deletes
- **WHEN** a paper or meeting is flagged deleted at the source
- **THEN** the pair's `status` becomes `retired` and its statements/crosscheck rows remain in place

#### Scenario: Stage cursor reflects direct writes
- **WHEN** a kg stage completes
- **THEN** `kg_ingestion_runs` records the stage's status and last_count from the stage run itself, with no separate import step doing the recording
