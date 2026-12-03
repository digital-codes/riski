# Tasks

## 1. Summary log append

- [x] 1.1 Add `SUMMARY_LOG` path constant + `append_summary_log(ctx, exit_code, registry, all_results, ledger)` to `src/riskiUpdate.py`: builds one JSONL record (date/started/finished, exit_code, snapshot file name, sync_stats, per-phase name/status/duration, stage_summaries, row_deltas) from existing `RunContext` fields and appends it after the final report render in the orchestrator's finally block; failure to append logs a warning and never changes the exit code; verify a full-run fixture appends exactly one line and a second run appends a second line (pytest `-k summary_log`)
- [x] 1.2 Unit tests: record shape (required keys present, JSON-parsable), partial-run record carries the failed phase status, append failure (monkeypatched unwritable path) keeps the original exit code and logs a warning; verify `pytest src/tests -k summary_log` passes
- [x] 1.3 Docs: `README.md` update section pointer (log path, line format, append-only note) and `docs/kgStatus.md` cross-reference dropped if irrelevant — final doc touch limited to README + orchestrator module docstring; verify documented path matches the constant

## Workflow follow-up

- Crosscheck docs before archiving (per project AGENTS.md: sync docs/todo.md — this change adds no open items; strike nothing).


## Implementation notes

- Implemented 2026-12-03: `SUMMARY_LOG` constant (repo-anchored
  `results/update_summary.jsonl`, env override `RISKI_SUMMARY_LOG`),
  `append_summary_log(ctx, registry, all_results)` called once in the
  orchestrator's finally block after the final report render (flock
  serializes appends). Record keys: date/started/finished, exit_code,
  snapshot, sync, phases (merged executed+skipped, sorted), stages,
  row_deltas (delta values only). Tests: `test_unit_update_summary_log.py`
  (one-record full run, append-only growth on re-run, partial-run failed
  phase status, append failure → stderr warning + original exit code).
  Run summary-log unit set + full unit suite green (809+13).
