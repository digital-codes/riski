# Proposal — add-bm25-hybrid-search

## Why

Hybrid search's lexical slot ranks by pg_trgm similarity. Trigram
similarity **saturates on long text**: almost every chunk shares enough
3-grams with a multi-term query for scores to become indistinguishable.
The codebase already acknowledges this
(`pgHybridSearch._phrase_candidates`: "word_similarity(saturating) against
chunks cannot discriminate") and works around it by normalizing verbatim
body hits to a constant top score with a meeting-date tie-break. There is
NO term-frequency/IDF-weighted ranking anywhere: unquoted multi-term
queries (the common case beyond quoted phrases and entity names) get
either a saturated lexical score or a vector proximity score, and partial
multi-term candidates cannot be told apart from exact ones.

Research assessment (`improvements/rag-verification/RESEARCH-rag-zero-hallucinations.md`,
2026-12-06): a term-rank signal adds **ranking discrimination** where
trigram and vector signals are weak — expected +3–8pt recall@10 on
identifier-heavy multi-term queries and a real relevance order replacing
the saturation workaround; ≈0 additional gain on short entity queries
(name trigram is already strong) and semantic paraphrases (vectors own
those). PostgreSQL ships the needed primitive (`tsvector` + `ts_rank_cd`
with the `german` text-search config) — no new extension, no superuser.

## What Changes

- Add a content-text term-rank signal (`bm25`) as a fourth candidate
  signal to hybrid search: a generated `tsvector` column over the
  PII-masked `File_chunks.text_pii` (german config) with a GIN index,
  queried with `websearch_to_tsquery('german', …)` and scored with
  `ts_rank_cd`, collapsed per file (best chunk) like the vector signal.
- Wire the signal into the existing weighted fusion / RRF fusion as a
  configurable participant with its own calibration; each existing
  signal and the fusion modes remain untouched in behaviour.
- Kill switches consistent with existing practice
  (`search.bm25_recall` config + env override), plus a golden-set
  adoption gate: the signal ships behind the switch and is enabled for
  an instance only after a measured evaluation.
- Out of scope: ParadeDB `pg_search` / external BM25 extensions
  (superuser install — revisit only if `ts_rank_cd` proves
  insufficient); re-embedding or changing retrieval grain; changing the
  per-file collapse contract.

## Capabilities

### Modified Capabilities

- `semantic-search`: the signal-fusion requirement gains the fourth
  signal as a fusion participant; a new requirement specifies the
  content-text term-rank signal's observable behaviour (ranking basis,
  masking source, kill switch, write-time parity, latency guard).

### Unmodified behavior (retained by this change)

Lexical trigram recall, quoted-phrase recall (including its
containment-scoring workaround), name-vector recall, content-vector
recall with oversampling/collapse, recall depth, rerank gating, listwise
rerank and all structured faceted filters keep their current
requirements; the new signal is additive and individually disableable.

## Impact

- Schema: one generated column + one GIN index on `File_chunks`
  (DDL snapshot + migration/backfill task; table size grows by the
  tsvector — roughly comparable to the existing trigram GIN).
- Code: `src/search/pgHybridSearch.py` (new candidates arm + fusion
  wiring), `src/instanceConfig.py` defaults, `docs/search-weights.md`
  (same-commit sync rule with the module docstring).
- Ops: index build on ~96k chunk rows (minutes), no extension install,
  no new external dependency; kill switch for instant rollback.
