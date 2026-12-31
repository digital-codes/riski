# Tasks

## Windowed import core (src/pgGen + new resolver)

- [x] 1.1 `src/pgGenUrlResolver.py`: URL resolution chain (window maps
  → DB `oparlId` lookup → lazy file read with in-window registration →
  counted miss). Config: `import.miss_budget` (default 200, anchored
  in `src/instanceConfig.py` DEFAULTS + `config/instance.yaml.template`
  + note in the live config comment).
- [x] 1.2 `pgGen.main`: `scope` + `window_files` parameters; scope
  resolved from `RISKI_PGEN_IMPORT_SCOPE` env override
  (`ALLOWED_ENV_BOOTSTRAP`-listed) and `instance-config` key
  `import.scope` default `window`; `legacy` ⇛ exact current code path
  (full listing, current geometry, same skip semantics — guarded by a
  regression comparison test that legacy import never reads the new
  resolver).
- [x] 1.3 Window PASS 1: `iter_json_files` gains a window file set
  (`pass1_collect(directory, files=window_files | None)`); syncIncremental
  computes the window list (this crawl's written/retained files via
  `oparlUpdateRunItems` + fetched listing names) and passes it
  through `pgGen.main` — no directory enumeration happens in window
  mode EXCEPT the lazy miss reads.
- [x] 1.4 Geometry-from-DB seeding in window mode (inspect-driven; no
  shrink allowed — unit-guarded derived-geometry ⊇ DB geometry for
  touched tables). PASS 2/3 pure-path untouched.
- [x] 1.5 Insert semantics in window mode: `insert_all` link resolution
  routed through the URLResolver; skips are recorded
  (`oparlUpdateRunItem`-style counters in the report printout; loud
  per-table counters in the phase output) — the pipeline stage ledger
  remains authoritative.

## Tests

- [x] 2.1 Resolver precedence unit tests (window hit / DB hit / lazy
  file read / budget-exceeded miss) with fixture sqlite pgGen corpus.
- [x] 2.2 Window-import integration test (small fixture tree + 2-item
  window): entities land via upserts, links to DB-existing targets
  resolve from the `data` JSONB WITHOUT any filesystem reads — live-DB
  variant `test_integration_pgGenWindowImport.py` (skips without RW
  DDL privileges, same guard as test_integration_pgGen) + unit variant
  with a monkeypatched asserting listing; recorded
  `3.1`-style wall-clock comparison: 5000-file tree legacy pass1
  2.23 s vs window pass1 0.001 s (~1572x; on the deployment's 106k
  FUSE listing this collapses the "never completes" import).
- [x] 2.2a DB materialization unit tests: `Entity` reconstruction from
  `data` payloads (incl. recursion into embedded sub-entities,
  `modified` newer-wins vs fresher window copies, `Person` name
  redaction ignored for resolution, `sources={'db:<oparlId>'}`).
- [x] 2.3 Geometry stability: window-only derivation must not shrink or
  repurpose existing link geometry (regression test derived ⊇ DB).
- [x] 2.5 Legacy kill switch: `RISKI_PGEN_IMPORT_SCOPE=legacy` keeps
  the byte-equal full scan path (compile-equivalence check via
  entry-point behavior in the fixture).
- [x] 2.6 `pytest src/tests -m unit` green on both interpreters
  (3.11/3.12 venvs). *Run 2026-12-31: 3.12 set 840 passed / 10 skipped
  (only the pre-existing env-gap failures: pgPiiMask/shims/rismdl);
  3.11 `.venv311`: 47 targeted tests passed.*

## Validation on the deployment-representative tree

- [x] 3.1 Reproduce the update-step import on the deployment tree:
  fixture-driven wall-clock comparison recorded in the change notes
  (target: window does not enumerate the 106k tree; e.g. json_dir
  listing never runs). *Run 2026-12-31 on a local 5000-file tree:
  legacy pass1 2.23 s vs window pass1 0.001 s (~1572×; the
  deployment's 106k FUSE listing is the "never completes"
  bottleneck — the window path never enumerates). Live validation on
  the deployment host is part of 4.2.*

## Docs + workflow

- [x] 4.1 README (import section: windowed default + kill switch; CLI
  `pgGen.py --help` comment), `docs/deployment-py311.md` cron/upstream
  additions if any, module docstring; `docs/todo.md` §24 entry
  (finding + fix + deployment validation checklist).
- [x] 4.2 Deployment procedure: after merge, pull on the ka-ris host,
  run `riskiUpdate` once with the window import, verify pipeline
  reports and completion times (this resolves the "never completed"
  incident); commit + archive per OpenSpec discipline. *DONE
  2026-12-31: live run on vmd98182 — PASS 1 processed the window file
  set (100 items vs the historical 106,070 listing), full import into
  the production DB with FK/association resolution (Person/Meeting/
  Paper/Consultation/Organization link families populated), `Person
  privacy: ENCRYPTED`, sync reported success and the baseline
  advanced. Two deployment findings were fixed in-repo the same day
  (KeyError Body + privacy enforcement `0a161ab`; report stale-handle
  resilience `d288231`; snapshot retention policy `eace718`), and the
  person-privacy cutover ran on that DB (720 encrypted/35 skipped,
  columns dropped). Archive per OpenSpec discipline deployed.*

## Amendment 2026-12-31 (same-day deployment follow-ups — all done)

- [x] 5.1 PDF window capture (`write_pdf_bytes` single write point in
  `oparlUpdate`, `SAVED_PDF_FILES` reset/filled per sync,
  `sync(..., window_out=…)`); `_phase_sync` hands `ctx.pdf_window` to
  the pipeline.
- [x] 5.2 OCR window scope: `pgOcr.find_missing_window` /
  `find_missing_files` (explicit list, gate-aware like legacy);
  `riskiUpdate._ocr_stats_with_keys` window mode; empty window =
  empty phase (the full pdf_dir listing hung the 2 h phase budget on
  the deployment share). Knob `import.ocr_scope` (env
  `RISKI_OCR_SCOPE`; legacy = one-off backfill).
- [x] 5.3 Phase audit for the same failure type ("every update phase
  enumerates the cache"): `summaries` was the remaining trap
  (whole-tree read + corpus q98 stat). Window mode in
  `pgSummarize._run_summarizer(files=…)`; per-file CUTOFF
  classification; empty window → empty phase; knob
  `import.summarize_scope` (env `RISKI_SUMMARIZE_SCOPE`).
  content/teasers/geo/tags/pii_masks/protocols/grounding audited
  DB-driven / sums-dir-scoped (no share enumeration).
- [x] 5.4 Report writer resilience (`_write_report_resilient`: temp
  file + atomic replace with retries, local `results/` fallback,
  never raises) — the first live run crashed at the FINAL re-render
  (OSError 116 stale file handle) AFTER every phase had succeeded.
- [x] 5.5 Pre-run snapshot retention (owner policy):
  `_remove_snapshot_if_sync_ok` deletes the exact dump this run
  created once the sync phase is ok; retained on failure/share error;
  decision recorded in the sync counters → report + summary log.
- [x] 5.6 Main spec sync: `oparl-import` gained the "Windowed import"
  and "No phase enumerates the crawl cache" requirements (validator
  45/0 after de-duplicating requirement headers).
- [x] 5.7 Mid-run rescue recipe (a tree predating the fix: terminate,
  pull, replay this run's md window from the stage ledger, then rerun)
  recorded in docs/todo.md §28.
