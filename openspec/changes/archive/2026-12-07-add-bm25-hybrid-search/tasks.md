# Tasks — add-bm25-hybrid-search

## 1. Schema

- [x] 1.1 DDL migration: generated `text_tsv tsvector` column
  (`to_tsvector('german'::regconfig, "text_pii")`) + GIN index on
  `File_chunks`; run within the update-window practice (no concurrent
  idle-in-transaction sessions); verify row count == chunk count and
  spot-check stemmed lexemes.
- [x] 1.2 Regenerate `docs/riski_ddl.sql` snapshot + keep
  `docs/search-weights.md` in sync (Signals table + new section) in the
  same commit (doc-sync rule).

## 2. Signal implementation (`src/search/pgHybridSearch.py`)

- [x] 2.1 `bm25_candidates()`: `websearch_to_tsquery('german', …)` +
  `ts_rank_cd` scoring, File join with `extra_where` parity, per-file
  collapse (best chunk witness), empty-query guard (no candidates on
  pure-stopword queries), `LIMIT search.per_signal` budget.
- [x] 2.2 Kill switch: `search.bm25_recall` config flag (default false)
  + env override path consistent with `RISKI_PHRASE_RECALL`; disabled =
  zero queries, zero latency.
- [x] 2.3 Wire into weighted fusion + RRF mode: signal key `bm25`,
  score normalization via a calibration block, fusion weights default
  (medium slot 0.8) in `src/instanceConfig.py DEFAULTS["search"]`;
  `per_signal` budget knob for the signal (default = shared).

## 3. Tests

- [x] 3.1 Unit tests: candidate SQL shape + collapse (multi-chunk file
  → one row, best rank wins), empty-query guard, kill-switch fast path,
  fusion participation (scores + RRF modes), calibration normalization.
- [x] 3.2 Integration test: end-to-end `/search` with the signal
  enabled reproduces the spec scenarios (all-terms vs partial ranking,
  disabled → unchanged ordering, masked-mirror source assertion).
- [x] 3.3 Fixture guard: registry/config tables enumerate signals —
  extend the fixture name lists in the SAME change (no real-adapter
  leakage into unit tests).

## 4. Evaluation (adoption gate)

- [x] 4.1 Golden-set harness (script under repo `tmp/`, results under
  `results/`): 30–50 queries from logged `/ask` traffic (identifier-
  heavy multi-term, entity, paraphrase classes), fixed order,
  signal-on/off comparison, recall@10 + fused-order delta report.
- [x] 4.2 Record the adoption decision (thresholds from design.md D4)
  in the run log; enable `bm25_recall` per instance only on a pass.

## 5. Docs & handoff

- [x] 5.1 `docs/search-weights.md`: Signals table gains the `bm25`
  row; new section documents ranking basis, quote-ignoring semantics,
  kill switch, tuning knobs (same commit as code — doc-sync rule).
- [x] 5.2 `docs/todo.md`: strike the BM25 research row once the change
  lands; keep the ParadeDB escalation note and golden-set results
  pointer.
