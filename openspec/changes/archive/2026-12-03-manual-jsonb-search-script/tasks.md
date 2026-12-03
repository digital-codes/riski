# Tasks

## 1. Script implementation

- [x] 1.1 Create `scripts/kgJsonbSearch.py` scaffold: module docstring with
  usage examples, script-mode import bootstrap (runs as
  `python scripts/kgJsonbSearch.py`), argparse with positional search terms,
  `--table {all,groundings,statements}` (default `all`), `--limit N` (default
  50), `--count`, `--raw`; verify `.venv/bin/python scripts/kgJsonbSearch.py
  --help` renders and unknown `--table` values are rejected by argparse.
- [x] 1.2 Implement the search core: readonly engine
  (`src.db.get_engine(readonly=True)`), per-table SELECT matching
  `<payload>::text ILIKE :pattern` with one AND clause per term, `%`/`_`/`\`
  escaped as literal characters (ILIKE `ESCAPE '\'`), identity columns
  selected (`pair_id`, `file_sid`/`doc_sid`, `stage`, `updated_at`); verify
  with a unit test (`src/tests/test_unit_kgJsonbSearch.py`) pinning the built
  SQL pattern escaping and table/column selection against synthetic args.
- [x] 1.3 Implement output modes: readable block per row (table label +
  identity headers + `json.dumps(payload, indent=2, ensure_ascii=False)`),
  `--raw` JSON Lines (flat object incl. `table` and payload),
  `--count` totals, per-table `matched/scanned` summary line, display cap
  via `LIMIT :limit + 1` with "display capped" truncation note; verify with
  the same unit test asserting block/raw-line rendering on synthetic rows and
  the truncation-and-exactness behaviour split (display mode approximate,
  `--count` exact).

## 2. Live verification

- [x] 2.1 Smoke-test against the live DB (`.venv/bin/python`, readonly):
  common-term search on both tables (blocks render, summary lines correct),
  `--table statements` restriction, `--raw` piped into `jq .table`,
  `--count` with an exact known total, a no-match term (exit 0 + zero-match
  summary), missing term (non-zero + usage), and confirm the session issues
  SELECTs only (script audit + readonly role connect).

## 3. Documentation and final checks

- [x] 3.1 Add a short usage pointer to `docs/kgMigrateKnit.md` (inspection
  utilities section) covering the exact invocation, both tables, and
  read-only guarantee; verify the documented command runs as written.
- [x] 3.2 Run `.venv/bin/python -m pytest src/tests -m unit -q` and the new
  test file specifically; confirm both green and no existing tests broken.
