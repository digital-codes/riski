# Design

## Context

The kg tables carry their business payloads in JSONB columns:
`kg_groundings.facts_json` (one grounding record per pair, see
`src/kg/kgMigrate.py` DDL) and `kg_statements.fields_json` (one row per
pair/stage/document). Asking Postgres for a plain `ILIKE '%term%'` over a
JSONB column fails (`operator does not exist: jsonb ~~* unknown`); the
standard workaround is a `::text` cast, which serializes the JSON and matches
keys and string values alike. Database access follows the shared factory
`src.db.get_engine(readonly=True)` (env/`private.py`-driven URL resolution)
plus SQLAlchemy `text()` statements — the same read path other inspection
tools use. This is a low-frequency manual tool; performance is a non-goal
(sequential scans are acceptable).

## Goals / Non-Goals

**Goals:**

- One standalone script that answers "which kg rows mention `<term>` in their
  JSON payload?" in a single command, with readable output for eyeballing and
  `--raw` JSON Lines for piping.
- Exact parity with the mental model `SELECT * FROM <table> WHERE
  <payload>::text ILIKE '%<term>%'`, extended to several terms (AND) and both
  tables.
- Strictly read-only: readonly engine connection, SELECTs only.

**Non-Goals:**

- No GIN/trigram indexes, no structured JSONB operator queries (path probes,
  `@>` containment) — payload shapes are heterogeneous key bags, and the tool
  is for free-form inspection.
- No pagination beyond the simple limit (no cursoring/offset fidelity).
- No integration with the API server or update pipeline.

## Decisions

- **D1 — Script placement and bootstrap**: new file
  `scripts/kgJsonbSearch.py` following the existing scripts/ convention
  (module docstring with usage examples, `try: import _bootstrap` /
  `sys.path` shim so it runs both as `python scripts/kgJsonbSearch.py` and
  `python -m ...`), importing `src.db.get_engine` for connectivity.
  Alternative: a `src/kg/kgJsonbSearch.py` pipeline module — rejected because
  `scripts/` already hosts manual, operator-run utilities.

- **D2 — Matching via text cast, client-side simplicity**: per-table query
  `SELECT ... , <payload>::text AS payload_text FROM <table> WHERE
  <payload>::text ILIKE :pattern` with one parameter per term. Rationale: the
  cast reproduces exactly what the operator sees when reading the JSON, so a
  hit is always verifiable in the printed payload; ILIKE handles
  case-insensitivity server-side. Alternatives considered: JSONB `@>`
  containment queries (needs JSON-shaped terms, not substring search),
  `pg_trgm` GIN index (wasted effort for a manual tool), and fetching all
  rows to filter in Python (duplicated logic, more I/O). With small multi-term
  AND searches the SQL is simply `AND <col>::text ILIKE :t_i` per term.

- **D3 — Two-pass trace-free printing**: rows are fetched with
  `fetchmany`/iteration incrementally; identity columns plus the *real* JSONB
  value (re-selected, not re-parsed from the text cast) are pretty-printed
  with `json.dumps(..., indent=2, ensure_ascii=False)`. In `--raw` mode, one
  flat JSON object per line: `{"table": ..., "pair_id": ...,
  "file_sid"/"doc_sid"/"stage"/"updated_at": ..., "payload": {...}}`.
  Alternative: reuse `payload::text` and parse it back — rejected; selecting
  the JSONB column directly lets psycopg2 deliver a dict losslessly.

- **D4 — Counting vs display**: the summary must report true match counts
  even when `--limit` truncates the display. Implementation: display-mode runs
  apply `LIMIT :limit + 1` and infer "more available" from the extra row
  (scanned-row accounting is approximate in display mode — acceptable for
  inspections); `--count` runs use `COUNT(*)` only, no payload fetch, so
  totals are exact there. Mitigating exactness in display mode (a second
  counting query) was judged unnecessary for the use case; both modes print
  the per-table `matched/scanned` summary line.

- **D5 — Read-only by construction**: `get_engine(readonly=True)` resolves the
  RO role URL; only `SELECT` statements exist in the script; no DDL, no
  upserts. This matches the readonly convention of the kg import/read
  tooling and cannot block or dirty the write path.

- **D6 — Term handling**: terms are plain substrings (no regex, no quoting
  gymnastics); on the SQL side ILIKE metacharacters (`%`, `_`) inside terms
  are escaped with `ESCAPE '\'` so a literal backslash/percent search just
  works. Multiple positional terms are AND-combined, narrowing the search —
  the intuitive operator behaviour.

## Risks / Trade-offs

- [Sequential scans on each search; table sizes are ~8k pairs / ~multiple
  statements rows → sub-second] → Accepted; no indexing (explicit non-goal).
- [Text-cast matches can surface keys as well as values (e.g. searching
  `method` hits every record carrying the provenance key)] → Documented in
  the docstring as useful, expected behaviour; exact `--count` mode plus
  readable output lets operators judge matches immediately.
- [`LIMIT + 1` display mode under-reports a precise matched count when
  truncated] → The summary labels the number as "≥ N matches (display capped)"
  when truncated; `--count` gives exact totals.
- [Non-ASCII escapes in payloads] → `ensure_ascii=False` in both output modes
  keeps German text legible.

## Migration Plan

Single additive file; deploy by copying the script. Rollback = delete the
file. No schema, config, or pipeline involvement; docs pointer update only.

## Open Questions

None.
