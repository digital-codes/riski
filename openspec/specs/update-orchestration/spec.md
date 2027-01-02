# update-orchestration Specification

## Purpose

Define the one-command update pipeline that keeps the database current:
phase-based execution (snapshot → sync → enrich → report) with per-phase
criticality, pre-run backup snapshots with verification, per-File stage
tracking with retry-on-next-run semantics, cron-safe operation, and a
machine- and human-readable run report.

## Requirements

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

### Requirement: Cumulative summary log
The pipeline SHALL append exactly one summary record per run to a cumulative machine-readable log (`results/update_summary.jsonl`, JSON lines): run date, exit code class, sync retrieval counters (new/modified/errors, baseline → end_state), per-phase status and duration, and processed-item counts per stage where the phase provides them (e.g. OCR ok/failed/empty, row deltas). The record SHALL be appended once, after the run's final report render; an append failure SHALL be logged and never fail the run. Re-runs and partial runs each append their own record — the log is append-only history, never rewritten.

#### Scenario: Full run appends one record
- **WHEN** a pipeline run completes (any exit class)
- **THEN** the summary log gains exactly one line carrying the run date, exit code, sync counters and per-phase statuses with processed counts for the executed stages

#### Scenario: Partial run still logs
- **WHEN** a run ends with the partial-success exit class after a best-effort phase failure
- **THEN** the appended record marks that phase's status and the run remains fully auditable from the log alone

#### Scenario: Append failure does not break the run
- **WHEN** the summary log cannot be written (e.g. path not writable)
- **THEN** the failure is logged as a warning, the run exits with its original code, and no error surfaces to the caller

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

### Requirement: Run report

At the end of every run — success or failure — the system SHALL write a
markdown report to the snapshot directory and print its path to stdout. The
report SHALL be re-rendered after every phase so an interrupted run still
leaves a usable report.

#### Scenario: Report survives an interrupted run
- **WHEN** a run is killed during a long phase
- **THEN** a report exists that reflects all phases completed so far

### Requirement: Run report content

The report SHALL contain: phases executed with duration, criticality and
status; sync phase counts (new/modified per element type, errors, baseline,
end state); enrichment counters per stage (files OCR'd, summaries written,
contents updated, embeddings added, teasers generated, geo links added, tags
added) split into succeeded/failed/empty; per-stage failure details with
error reasons; items whose stage has failed on `attempts >= 3` consecutive
runs (poison items, listed explicitly); database row-count deltas for the
main tables; and the exit-code semantics.

#### Scenario: Successful run report
- **WHEN** a run completes all selected phases
- **THEN** the report lists every phase with duration and status and the
  per-step counters and row-count deltas

#### Scenario: Failed run report
- **WHEN** a phase fails
- **THEN** the report names the failing phase, its criticality, the error,
  the item-level failures, and the phases not executed

#### Scenario: Repeat offenders are visible
- **WHEN** a stage failure has been recorded on three or more consecutive
  runs for the same item
- **THEN** the report lists the item under a poison-items section with its
  error history so the operator can intervene

### Requirement: Cron-safe operation

The entry point SHALL be safe for unattended scheduled execution: an
exclusive-run lock SHALL prevent overlapping invocations (a second
invocation SHALL exit immediately with a log line, without starting work);
each phase SHALL enforce a configurable timeout so a hung phase cannot block
future runs; and the process SHALL exit with distinct codes (0 = all stages
done, 1 = critical failure, 2 = partial success with recorded stage
failures) so schedulers and mail(1) can act on them.

#### Scenario: Overlapping invocation exits immediately
- **WHEN** the entry point is invoked while another run holds the lock
- **THEN** the second invocation logs the conflict and exits without
  touching the database

#### Scenario: Hung phase is bounded
- **WHEN** a phase exceeds its configured timeout (e.g. a stuck LLM call)
- **THEN** the phase is recorded as failed (timeout), remaining best-effort
  phases still run, and the failed items retry on the next run

#### Scenario: Exit codes distinguish outcomes
- **WHEN** a run finishes
- **THEN** the exit code is 0 when every executed stage is done or empty,
  2 when stage failures were recorded but the run completed, and 1 when a
  critical phase failed

### Requirement: Geo inference consumes raw pipeline text

The geo-referencing phases (file geo refs, street links, district links)
SHALL run against raw text only: per-file text assembled from `File_chunks`
and `AgendaItem.name`. Stored pipeline text (`File.content`, `File_chunks`,
teasers, document summaries) SHALL NOT be masked or pseudonymized by any PII
mechanism — PII controls are request-path controls only. If a future
ingest-level PII mechanism is introduced, the geo phases SHALL still see the
unmasked raw text.

#### Scenario: Geo matching sees street-name compounds intact
- **WHEN** a document chunk contains "Marie-Alexandra-Straße" or
  "Karolinenstraße"
- **THEN** the geo-referencing phase matches the full compound against the
  street vocabulary, because the input text is raw, not PII-masked

#### Scenario: Stored pipeline text is never masked
- **WHEN** an update run touches `File.content`, `File_chunks`, teasers or
  document summaries
- **THEN** the written text is the raw, unmasked source text (no
  "[PERSON_n]" pseudonyms, no "(Name entfernt)" markers)

### Requirement: Module layout for pipeline, database and search

The codebase SHALL separate pipeline/update modules, database utilities and
search/analysis modules into distinct packages, with the previous top-level
module paths preserved as re-export shims so existing command lines and tests
continue to work. The knowledge-graph layer (`src/kg/`) and shared
infrastructure modules (`pgGen`, `instanceConfig`, `remote/`, `timing.py`,
entity-clustering passes) remain outside this split.

#### Scenario: Old entry points keep working
- **WHEN** an existing command line (e.g. `python src/pgOcr.py --help`) or
  test import (`from src.pgOcr import run`) is used after the restructure
- **THEN** it behaves identically via the re-export shim
