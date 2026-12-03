# Proposal

## Why

Operators occasionally need to grep the raw kg JSONB payloads in `riski_agentic`
("which groundings mention `<term>`?") the way one would `SELECT * FROM
kg_groundings WHERE facts_json ILIKE '%<term>%'`. That query fails outright on
JSONB columns (`operator does not exist: jsonb ~~* unknown`), and hand-writing
`::text` casts, table selection, and readable output each time is error-prone.
A dedicated low-friction inspection script closes this gap; it is low-frequency,
manual use, so no indexing or performance work is warranted.

## What Changes

- Add a standalone CLI script (module home: `scripts/kgJsonbSearch.py`) that
  searches the JSONB columns of `kg_groundings.facts_json` and
  `kg_statements.fields_json` by treating the payload as text
  (`col::text ILIKE '%<term>%'`), case-insensitively.
- Selectable table(s): both by default, or one via flag; optional term as
  positional argument (plain substring; multiple terms allowed, AND-combined).
- Results are printed in a readable, operator-friendly format: one block per
  matching row with the identity columns (`pair_id`, `file_sid`/`doc_sid`,
  `stage`, `updated_at`) and the pretty-printed JSON payload; a `--raw` mode
  emits JSON Lines for piping into `jq`.
- Limit/mismatch ergonomics: `--limit` cap (default 50), `--count` for
  match-count-only output, and a summary line per table (rows matched / rows
  scanned).
- Read-only by construction: the script uses the readonly engine
  (`src.db.get_engine(readonly=True)`) and only executes SELECTs; no writes.

## Capabilities

### New Capabilities

- `kg-jsonb-inspection`: manual, low-frequency CLI inspection of the kg JSONB
  payload columns (`kg_groundings.facts_json`, `kg_statements.fields_json`) —
  text-cast ILIKE search semantics, table/term selection, readable and raw
  output modes, limits and count-only mode, read-only access.

### Modified Capabilities

- (none — the store schema, migrator, and ingestion contract of
  `kg-postgres-store` are unchanged; this adds only an operator inspection tool)

## Impact

- New file `scripts/kgJsonbSearch.py` (self-contained; reuses the existing
  `src.db` connection factory, no schema/DDL changes, no new dependencies).
- No pipeline, API, or UI impact; the script never writes to the database.
- Documentation: usage docstring in the script + a short pointer in the
  relevant kg docs.
