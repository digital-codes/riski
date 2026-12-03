# Design

## Context

The orchestrator (`src/riskiUpdate.py`) already aggregates everything needed in `RunContext` at run end: `phases` (name/criticality/status/duration), `sync_stats` (retrieval counters from `oparlUpdateRuns`), `stage_summaries` (ledger done/failed/empty), `row_deltas`, `snapshot`, exit codes. Reports render to per-run markdown in `SNAPSHOT_DIR`. See proposal for motivation; no new data collection is required.

## Goals / Non-Goals

**Goals:**
- One append-only JSONL line per run with date + per-stage processed counts.
- Log-only failure semantics (append errors never break the run).

**Non-Goals:**
- Rewriting/squeezing history (append-only by contract; the per-run markdown reports stay untouched).
- Any log rotation/retention (plain file grows; the operator trims).

## Decisions

**D1 — JSONL in `results/update_summary.jsonl`, appended in the orchestrator's finally block.** One helper (`append_summary_log(ctx, exit_code, registry, all_results)`) builds the record from existing `RunContext` fields (phases, sync_stats, stage_summaries via the ledger, row_deltas) and appends a single compact line (`ensure_ascii=False`). JSONL chosen over CSV/markdown: ordered key-value growth per record, grep+`jq` friendly, no schema migration when phases change. Alternative (extend `oparlUpdateRuns`) rejected: that table is the sync crawler's run log — mixing orchestrator-wide summaries into it couples two components; the file keeps the DB contract untouched.

**D2 — Failure semantics are log-only.** The append sits behind try/except that logs a warning; exit codes are computed before the append and never altered. Test asserts a read-only target still yields success exit.

## Risks / Trade-offs

- [Concurrent runs corrupt the line] → the orchestrator is flock-guarded (`run_update` holds the lock through the finally block), so appends are serialized by construction.
- [Phase set evolves → old records lack new keys] → accepted: consumers read keys per record; the doc notes phases may be absent in older lines rather than null-filled.

## Migration Plan

1. Helper + call in finally block (after final `render_report`), unit tests (record shape, partial run, append-failure semantics, append-only growth).
2. Docs: README pointer + note in `docs/` (update report section).

## Open Questions

(none)
