# Proposal

## Why

Every pipeline run already renders a dated markdown report per run, but there is no single appended summary log: answering "what did the nightly run process, when, per stage?" means opening N daily reports. The operator wants one cumulative log with date and processed-item counts per stage (retrieval, OCR, …).

## What Changes

- Append one summary record per pipeline run to a cumulative log (`results/update_summary.jsonl`, JSONL = greppable, append-safe, one line per run): run date, exit code/semantics, sync retrieval counters (new/modified/errors, baseline→end_state), per-phase status + duration, per-stage processed counts (OCR ok/failed/empty, ledger stage summaries, row deltas for the kg tables already tracked).
- Written by the orchestrator at run end (after the final report render), append-only, atomic per line; failures to append never break the run (log-only warning).
- **BREAKING** (spec-level only, no runtime break): none — new ADD on `update-orchestration`.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `update-orchestration`: ADD "Cumulative summary log" (one appended JSONL record per run with date, exit state and processed-item counts per stage, next to the per-run markdown report).

## Impact

- `src/riskiUpdate.py` — small `append_summary_log` helper called from the orchestrator's finally block (data already exists in `RunContext`).
- `results/update_summary.jsonl` — new appended file (created on demand).
- `README.md` + `docs/updateReport` doc pointers.
