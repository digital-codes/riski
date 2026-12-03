# Spec Delta

## ADDED Requirements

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
