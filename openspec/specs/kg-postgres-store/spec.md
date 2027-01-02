# kg-postgres-store Specification

## Purpose

The typed `kg_*` layer in `riski_agentic` — pair records with verified
outcomes, role-tagged document attachments, item history chains,
statements (JSONB field bags), cross-check verdicts — plus the
ingestion contract that keeps it current: an idempotent migrator with
verification gates, a per-stage run cursor, and upsert-merge priority
rules so new documents and better evidence refresh the layer without
destructive writes.

## Requirements

### Requirement: Typed kg schema integration
The system SHALL store kg pair data in dedicated `kg_*` PostgreSQL tables keyed on PostgreSQL-native identifiers (`File.sid`/`Paper.sid`/`Meeting.sid` FKs) with oparlId columns retained for cross-checking, with `pair_documents` roles (request/modification/response/attachment) with verification notes preserved per pair such that pair evidence links to the existing `File.sid` key space. The `kg_*` layer SHALL cover pair/statement evidence only: tag vocabulary and grounded qualifier assignments SHALL be owned by the registry and the unified assignment store alone, and the former tag mirror tables (`kg_tags`, `kg_qualifiers`, `kg_doc_qualifiers`) SHALL be retired out of the active schema once the row-level mirror verification evidence stands.

#### Scenario: Pair row with resolved identifiers
- **WHEN** the migrator imports a SQLite pair whose key is `<paper_oparlId>|<meeting_oparlId>` and both ids resolve to existing `Paper`/`Meeting` rows
- **THEN** one `kg_pairs` row exists with the resolved sids, unique per (paper_sid, meeting_sid), and its `kg_pair_documents` rows carry the resolved `file_sid` per document plus role and verify_note

#### Scenario: Existing association tables stay unmodified
- **WHEN** the migration runs
- **THEN** no existing riski association table (e.g. `File__paper__Paper`, `Paper__consultation__Consultation`) is repurposed or altered; the kg role matrix lives in `kg_pair_documents`

#### Scenario: Tag mirrors retired out of the active schema
- **WHEN** the retirement step runs after the row-level mirror verification (kg_doc_qualifiers 2,455/2,455 matched with 0 differing; `kg_tags`/`kg_qualifiers` mirrored exactly by the registry `file-tags`/`tag-qualifiers` pair set)
- **THEN** `kg_tags`, `kg_qualifiers` and `kg_doc_qualifiers` are moved with contents preserved via `ALTER TABLE ... SET SCHEMA tag_retired`, no longer exposed in the active schema, and the migrator neither creates nor writes them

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

### Requirement: Per-pair grounding facts folded to anchor documents
The kg layer SHALL materialize the validated grounding-stage fact bags (`stage='grounding'`, 15-key grounding-keys vocabulary) as grounding records in a dedicated `kg_*` table, one record per pair anchored at the pair's response document, falling back to the pair's first attached document, and keeping the pair-only key instead of dropping the record when no anchor resolves.

#### Scenario: Pair facts become one anchored record
- **WHEN** a pair carries a grounding-stage fact bag and its response document is imported into the kg layer
- **THEN** exactly one grounding record exists for that pair carrying the folded 15-key facts and the response document's `file_sid`

#### Scenario: Pair without response document anchors at attached document
- **WHEN** a grounding-stage fact bag exists for a pair whose document set has no response-role document
- **THEN** the record anchors at the pair's first attached document's `file_sid` rather than being dropped

#### Scenario: Unresolvable anchor keeps pair-only key
- **WHEN** a pair's grounding-stage fact bag resolves no PostgreSQL document sid
- **THEN** the record is persisted keyed on the pair alone (anchor NULL) and counted in the run statistics

### Requirement: Registry-validated grounding facts with provenance
Every grounded facts JSONB SHALL be valid against the grounding-keys vocabulary: keys outside the vocabulary SHALL be dropped before import per the registry validation semantics and logged, a fact bag that fails validation SHALL not be imported, and each record SHALL carry provenance (stage, method, confidence, updated_at) inside the facts JSONB.

#### Scenario: Invented key dropped before import
- **WHEN** a grounding-stage fact bag contains a key that is not part of the grounding-keys vocabulary
- **THEN** the key is dropped with a log entry and the remaining valid facts are imported

#### Scenario: Invalid fact bag not imported
- **WHEN** a grounding-stage fact bag fails vocabulary validation outright (no valid facts remain)
- **THEN** no grounding record is imported for that pair and the failure is counted in the run statistics

### Requirement: Idempotent grounding import within the migrator
Grounding record import SHALL be part of the migrator's phase chain (dry-run default, apply on explicit flag, upsert on the stable pair/anchor key so re-runs refresh facts in place without duplicating) and SHALL be covered by a verification gate comparing grounding-stage source rows against imported records with validation failures counted.

#### Scenario: Re-run refreshes without duplicating
- **WHEN** the grounding import phase applies twice over the same staging store with the apply flag
- **THEN** each pair keeps one grounding record whose facts reflect the latest validated bag

#### Scenario: Grounding gate counts source and records
- **WHEN** the grounding import phase applies and the post-import verification runs
- **THEN** the run reports the grounding-stage source count, imported records, and validation failures separately, and a deficit between expected and imported counts fails verification instead of reporting success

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
