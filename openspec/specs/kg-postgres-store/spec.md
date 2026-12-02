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
The migrator (`kgMigrate.py`) SHALL run dry-run by default, apply only on explicit flag, upsert every row (ON CONFLICT semantics), resolve sids before writing, abort on pair-parent resolution misses in apply mode, and verify per-table row counts against the SQLite source after import. The tag phase SHALL be an explicit, idempotent import of the SQLite staging tag rows into the unified tag assignment store (registry pair validation as the authority; the SQLite `qualifiers` FK gate is extraction-time sanity only) and SHALL be covered by its own verification gate comparing SQLite source rows against published store rows with rejects counted, instead of writing the retired `kg_*` tag mirrors.

#### Scenario: Dry run lists without writing
- **WHEN** kgMigrate runs without the apply flag against a fresh database
- **THEN** it reports planned inserts per table and row-resolution misses, and no `kg_*` table gains rows

#### Scenario: Verification mismatch aborts apply
- **WHEN** a post-import row-count check finds a table where PostgreSQL rows differ from source rows
- **THEN** the migration reports the mismatch table and does not report success

#### Scenario: Tag import gate counts source and store rows
- **WHEN** the tag import phase applies SQLite `file_tags`/`doc_qualifiers` rows into the unified assignment store and the post-import verification runs
- **THEN** the run reports the SQLite source count, the published store rows, and the rejected (pair-invalid) attempts separately, and a deficit between expected and published counts fails verification instead of reporting success

#### Scenario: Tag import re-run does not duplicate
- **WHEN** the tag import phase runs twice with the apply flag over the same staging store
- **THEN** the store keeps one row per item-tag stable key (first-wins semantics preserved) and the gate reports issuer and store counts without counting re-writes as new rows

### Requirement: Incremental ingestion contract
The kg layer SHALL remain current as new documents arrive through the regular update workflow: each stage records its progress in a per-stage cursor (`kg_ingestion_runs` with `last_synced_at`, `last_status`, `last_count`), re-runs merge via upserts, new pairs start at `identified`, outcomes upgrade only by evidence-signal priority, refreshes peg on OParl `modified` timestamps, and source deletions map to `status='retired'` without deleting statement/evidence rows.

#### Scenario: New documents join on the next run
- **WHEN** `syncIncremental` adds new papers/consultations and a kg pipeline run follows
- **THEN** kgIdentify creates new `kg_pairs` rows for the new documents without duplicating existing rows, and the cursor table records the stage's completion

#### Scenario: Better evidence upgrades the outcome
- **WHEN** a pair's outcome was derived from partial signals (`db-partial`) and a later run attaches a verified protocol (signal `protocol`)
- **THEN** the outcome and signal upgrade to the stronger evidence and the earlier weaker value is not restored by subsequent weaker runs

#### Scenario: Source deletion retires rather than deletes
- **WHEN** a paper or meeting is flagged deleted at the source
- **THEN** the pair's `status` becomes `retired` and its statements/crosscheck rows remain in place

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
