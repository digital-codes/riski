# update-orchestration

## MODIFIED Requirements

### Requirement: Snapshot as manual recovery point

Before any phase that writes to the database, the system SHALL create a
custom-format database dump in the configured snapshot directory, named with
the date (and time when needed to avoid collisions), and SHALL verify the
dump is readable (e.g. list its table-of-contents) before continuing. If the
snapshot cannot be created or verified, the run SHALL abort before writing.
Restore tooling SHALL be provided for the operator (restore into a verified
fresh target before the live database is replaced), but the pipeline SHALL
NOT automatically restore or replace the live database — recovery from
failure is retry-on-next-run via idempotent phases. The run SHALL produce
ONE snapshot per run: when the grounding phase is selected, the post-sync
deletion of the pre-run dump is held back (the dump is the kg chain's
rollback anchor), the grounding phase's chain runs in snapshot-skip mode
and ADOPTS the run's dump (TOC-verified, no second pg_dump), and the dump
is deleted after a successful chain (retained on chain failure like the
sync rule; unlink failures are recorded, never fatal).

#### Scenario: Snapshot precedes all writes
- **WHEN** an update run starts with the snapshot phase
- **THEN** a verified dump exists in the snapshot directory before the sync
  or enrich phases touch the database

#### Scenario: One snapshot per run with grounding selected
- **WHEN** the run selects the grounding phase and the sync completes
- **THEN** the pre-run snapshot is NOT deleted after the sync (retention reason recorded), the chain runs `--snapshot skip` and adopts the run dump via `RISKI_RUN_SNAPSHOT` (TOC-verified, no second dump line), and the dump is deleted after the chain exits successful (retained with a reason when the chain fails)

#### Scenario: Unusable snapshot aborts the run
- **WHEN** the dump cannot be created or fails verification
- **THEN** the run exits non-zero without modifying the database and the
  report records the snapshot failure

#### Scenario: Operator-initiated restore
- **WHEN** the operator invokes the restore helper with a snapshot
- **THEN** the snapshot's table of contents is verified (extension
  statements filtered), other client sessions are terminated, the dump is
  replayed into the live database (in place on this deployment —
  pg_hba.conf only admits the app role to the app database), the main
  tables are verified afterwards, and the snapshot file is kept as the
  rollback artifact (never dropped by the pipeline)

### Requirement: One-command update with criticality classes

The system SHALL provide a single entry point that, by default, executes the
update pipeline in order: snapshot, sync (incremental crawl + import),
enrichment (OCR, summaries, content, teasers, geo references, tags, grounding, pii masks, protocol classification), and report. Each phase SHALL reuse the existing pipeline components and their
idempotency guarantees (re-runs never duplicate rows and skip completed
work). Phases SHALL declare a criticality class: `critical` (snapshot, sync)
and `best-effort` (all enrichment phases). A critical phase failure SHALL
stop the run; a best-effort phase failure SHALL be recorded and the
remaining phases SHALL still run. The grounding phase SHALL re-use the gated kg chain runner (pair identification, statements extraction, SystemOne tagging, author extraction, cross-check tuning) whose stages write the PostgreSQL kg layer directly and which, in-run, adopts the run's snapshot instead of pg_dumping a second one, instead of re-implementing its stage order, and the tags phase SHALL skip files already carrying an LLM-derived assignment in the unified assignment store.

#### Scenario: Default run executes all phases in order
- **WHEN** the entry point is invoked without phase arguments
- **THEN** snapshot, sync, enrich and report phases run in that order, each
  starting only after the previous phase has finished (successfully, or —
  for a best-effort phase — with recorded failures)

#### Scenario: Phase selection
- **WHEN** the entry point is invoked with a phase selection (e.g. only
  `sync`, or `snapshot` + `sync`)
- **THEN** exactly the selected phases run, in pipeline order, and the report
  states which phases were skipped

#### Scenario: Best-effort phase failure does not block the pipeline
- **WHEN** an enrichment phase fails (partially or entirely), e.g. the OCR
  backend is down or the remote extraction provider is unreachable
- **THEN** the failure is recorded with its error details, the remaining
  phases still run, and the run exits with the partial-success code

#### Scenario: Critical phase failure stops the run
- **WHEN** the sync phase fails
- **THEN** the run stops, the failure is reported, the tracked baseline
  remains unchanged so the next run re-fetches the same window, and the
  run exits with the critical-failure code

#### Scenario: Grounding phase runs new pairs only
- **WHEN** the grounding phase runs on a pipeline whose kg layer already contains processed pairs from previous runs
- **THEN** only pairs newly identified since the last run are statement-extracted and tagged, the stage writes upsert their rows idempotently and directly, and no already-processed pair is re-billed to the remote provider

#### Scenario: Tags phase skips LLM-tagged files
- **WHEN** the tags phase runs and a file already carries an LLM-derived assignment in the unified assignment store
- **THEN** that file is skipped by the LLM classification pass regardless of the retired legacy mirror tables

#### Scenario: Chain runs without a migration phase and without a second snapshot
- **WHEN** the grounding phase's kg chain completes its stages as part of an update run
- **THEN** no SQLite→PostgreSQL migration phase is invoked, no store-backup step runs, and the chain does not pg_dump a second snapshot — the run's pre-phase dump (retained past the sync because grounding was selected) is its TOC-verified rollback anchor
