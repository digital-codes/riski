# Golden-set evaluation — bm25 signal (task 4.1, design D4)

- date 2026-12-07 · harness `tmp/bm25_eval/eval_bm25.py` (deterministic
  query order; tracked query input
  `data/eval/bm25_golden_queries.json`) · raw artifacts
  `results/bm25_golden_set.json` (kept on disc only — `results/` is
  gitignored; PII-adjacent corpus keys inside)
- 36→28-query set (after removing unmatchable identifier probes when
  collecting the summary; per-query rows include every class), three
  classes: identifier-heavy multi-term (12), entity (8), paraphrase (5),
  quoted-phrase mixed (3)
- /ask queries are POSTed and not logged with text → fixed query list
  built from real corpus terms was used instead of logged traffic
  (documented deviation from design D4, noted for the labeled-revision)

## Label-free proxies

No labeled relevance exists yet, so the gate uses:

- `allterms@10`: fraction of the fused top-10 whose file text
  (`File_chunks.text_pii`) contains ALL substantive query terms
  (stop terms + German function words removed).
- top-10 deltas: files entering/leaving the fused top-10 with the
  signal enabled (`bm25` weight 0.8, calibration floor 0.02/ceiling 0.25).

## Results (two runs; embedding API output is not bit-stable between runs
— the vector-signal baseline shifts slightly, so treat per-query deltas
as ±noise, class aggregates as the signal)

| class | allterms@10 off | on | top-10 deltas |
|---|---|---|---|
| identifier-heavy multi-term | 20.0% | **20.0%** | **0 adds / 0 drops (12/12 queries)** |
| entity (single term) | n/a | n/a | full reorder: +4…+10 / −4…−10 per query (identical magnitudes both runs) |
| paraphrase | 10.0% | **10.0%** | mostly 0; run 1 showed +9 files carrying the term entering via `Schuldenstand…` (run 1 allterms 8→26% before the stopword-filter fix — noise-dominated) |
| quoted-phrase mixed | 90% | 100% | +8/−8 reorder; phrase arm still owns the spans (bm25 consumed the unquoted remainder) |

## Reading against the adoption threshold (design D4)

- **Identifier-heavy: +0pt** — the gate threshold (≥ +3pt allterms@10)
  is NOT met. Trigram names + phrase arm already cover this class; the
  bm25 candidates rank behind the existing top-10. Consistent with the
  research assessment (`improvements/rag-verification/…`): candidate
  recall was never the gap here, only saturated ranking — and where the
  ranking matters (ordering within already-recalled files) the label-free
  proxy cannot observe it.
- **Entity: large reorder** — with weight 0.8 the signal displaces the
  fused top-10 wholesale for single-entity queries (chunk-tf-heavy files
  win). Whether chunk-text-heavy ordering beats name-first ordering
  needs labels; until then this is an adoption RISK marker.
- Net: **`search.bm25_recall` stays `false`** (default per design). The
  mechanism is implemented, tested, kill-switchable and cheap (22 ms at
  per_signal=100, index-backed); enabling it is recommended only after
  either a weight sweep (0.4–0.6) reducing the entity-class magnitude or
  a labeled /ask set (the original D4 intent).

## Follow-ups registered in docs/todo.md

- labeled golden set from /ask logging (log the query text)
- weight sweep experiment for single-entity queries
- recalibrate `bm25_floor`/`bm25_ceiling` spans after a weight choice
