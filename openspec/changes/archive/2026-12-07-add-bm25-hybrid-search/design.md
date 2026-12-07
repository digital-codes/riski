# Design — add-bm25-hybrid-search

## Context

Hybrid search fuses four signals (trigram lexical, quoted-phrase
lexical, name vectors, content vectors) per item table with weighted
score blending (default) or RRF, followed by gating/rerank. The lexical
slot saturates on chunk text (measured; documented in
`pgHybridSearch._phrase_candidates` and `docs/search-weights.md`);
multi-term unquoted queries cannot be discriminated lexically today.

Evidence and expectations live in
`improvements/rag-verification/RESEARCH-rag-zero-hallucinations.md`;
this design adds the PostgreSQL-native term-rank signal only.

## Goals / Non-Goals

**Goals**
- Ranking discrimination for unquoted multi-term queries (IDF-style,
  german stemming, length normalization) as a fourth signal.
- Postgres-native implementation: no extension, no superuser, instant
  rollback, per-instance adoption gating.

**Non-Goals**
- True BM25 via ParadeDB `pg_search` (extension/superuser; revisit
  later if measurements demand it).
- Any change to chunking grain, embeddings, result shapes, or rerank.
- Serving raw chunk text (signals read masked mirrors only).

## Decisions

### D1. Storage: generated tsvector column + GIN

`File_chunks` gains `text_tsv tsvector GENERATED ALWAYS AS
(to_tsvector('german'::regconfig, "text_pii")) STORED` with a GIN index
over it. Rationale: writes stay transactional with chunk updates
(spec scenario "write-time parity" falls out of the generated column),
the two-arg `to_tsvector` is immutable so the generated column is
allowed, and the mirror (`text_pii`) is the only text source (PII
rule). Backfill is free — the column materializes on migration; the
GIN build is the only cost (minutes at ~96k rows).

Alternative rejected: a trigger-maintained column (more moving parts,
no benefit over GENERATED) and app-side tsvector computation per query
(no index support).

### D2. Candidates arm

New `bm25_candidates()` mirrors the structure of the vector arm:
`websearch_to_tsquery('german', <effective query text>)` against the
generated column, `LIMIT search.per_signal` (default budget like other
signals), scored with `ts_rank_cd(...)` normalized into the fusion
calibration scale, joined to File for metadata/extra_where parity,
collapsed to one row per file — best `ts_rank_cd` (provenance:
`chunk_index`). Empty-tsvquery guard: if `websearch_to_tsquery` yields
an empty lexeme set (pure stopwords/quotes), return no candidates
(spec scenario) instead of a table-wide scan.

Ranking note: `ts_rank_cd` is rank-quality adequate for fusion
(weighted blend cares about within-signal order and rough spread, not
exact probabilistic BM25); true BM25 semantics are deliberately out of
scope (D5).

### D3. Fusion wiring

Signal key `bm25` joins the fusion tables:
- weights default in `src/instanceConfig.py`
  `DEFAULTS["search"]["fusion_weights"]` — medium slot (0.8), between
  name-vector and content-vector; deployment-configurable as usual.
- calibration for the score-blend mode: normalized into [0,1] via a
  calibration block (`bm25_floor`/`bm25_ceiling` pattern, consistent
  with the vector distance calibration); RRF mode needs no calibration.
- individually disableable: `search.bm25_recall` (default FALSE —
  adoption is a measured operator decision) with the standard env
  override path (`RISKI_SEARCH__BM25_RECALL`), mirroring
  `RISKI_PHRASE_RECALL`.

### D4. Golden-set adoption gate (measured, not vibes)

A small evaluation harness (script under `tmp/<feature>/`, results
under `results/` per repo convention) runs a fixed query set (30–50
queries drawn from logged `/ask` traffic, covering identifier-heavy
multi-term, entity, and paraphrase classes) against
signal-on/signal-off and reports recall@10 and fused-order deltas.
Adoption = enable `bm25_recall` only if multi-term recall@10 improves
by the agreed threshold (target ≥ +3pt) with no regression > 1pt on the
other classes. The kill switch makes adoption reversible per instance.

### D5. Escalation path (documented, not implemented)

If ts_rank_cd proves insufficient (golden set shows residual ranking
misses), the escalation is ParadeDB `pg_search` (true BM25, needs
superuser + ops approval) — explicitly out of scope here; the change
leaves the fusion contract unchanged so the signal's SCORER can be
swapped behind the same interface.

## Risks / Trade-offs

- Index size + write amplification on `File_chunks` (tsvector roughly
  doubles index footprint vs the existing trigram GIN) — accepted;
  table is ~96k rows.
- German config normalization (`Bewilligungsbeschluss` → stems) may
  surprise vs trigram verbatim matching — acceptable; the trigram and
  phrase arms keep covering verbatim.
- `websearch_to_tsquery` quoting semantics differ from the phrase
  parser — the bm25 arm intentionally ignores quoted spans (they are
  the phrase arm's job); document in search-weights.md.

## Migration Plan

1. DDL migration adds the generated column + GIN (transactional, brief
   ACCESS EXCLUSIVE on `File_chunks` — schedule with the update-window
   practice: terminate same-role idle-in-transaction sessions first).
2. Deploys code with the signal DISABLED by default.
3. Golden-set evaluation per instance → operator enables via config.
4. Rollback: env/config kill switch (instant), column/index can remain
   (drop in a later cleanup if desired).

## Open Questions

- Backfill scheduling window for the DDL (update-window practice).
- Whether `search.per_signal` for `bm25` gets its own knob or rides the
  shared budget (design: own knob, default = shared budget).
