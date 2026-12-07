# Research: FareedKhan-dev/rag-zero-hallucinations — what transfers to riski

- **Date**: 2026-12-06 · Status: RESEARCH (assessment only)
- Source: https://github.com/FareedKhan-dev/rag-zero-hallucinations
- Caveat confirmed: their corpus is a curated, English, machine-readable
  20k-passage set (later projected to 10M vectors on one H100); ours is
  ~52k German municipal council documents, OCR-derived markdown with a
  12-page cap, PII-masked mirrors, PostgreSQL storage. Several of their
  components do NOT transfer as-is; four do, and two of those address
  known riski residual risks.

## 1. Their architecture (four control layers)

1. Retrieve: MinHash-LSH near-dup removal, structure-aware chunks with a
   one-line context prefix, hybrid dense (LanceDB) + BM25 index,
   reciprocal-rank fusion, 150→20 rerank.
2. Constrain: route + decompose multi-hop questions; generate strictly
   from context with a citation on EVERY sentence, else abstain token.
3. Verify: split the answer into atomic claims; a faithfulness judge
   checks each claim against its cited passage.
4. Abstain: calibrated combination of judge signals + retrieval
   confidence; a CRAG loop re-retrieves on weak evidence.
Evaluation: golden question set, hallucinations counted per answer.

## 2. Transferable to riski (with evidence from our own docs)

| component | our status | transfer verdict |
|---|---|---|
| **Sentence-cited generation + atomic-claim judge** | answers cite documents already; no per-claim check | ADOPT: add a faithfulness check of the summarizer/answer text against the cited chunks (German judge prompt, batch ≤8 sentences — measured LLM contention behavior applies); maps 1:1 onto `pgResultSummarizer` output and the `/ask` path |
| **Calibrated abstention** | result-only summarizer falls back to 'read the document' (protocol branch); keyless public serving has a documented hallucination residual (`docs/ai-transparency.md`) | ADOPT: general 'not supported by retrieved documents' answer with a confidence gate — directly targets the documented residual; threshold tuning needs our golden set |
| **Multi-hop query decomposition** | static person→institution rewrite (`config/queryRewrites.yaml`), no decomposition | ADAPT: municipal questions are often multi-hop (person → gremium → session → result); decompose AFTER the rewrite layer, reuse the rewrite output as the seeded chain |
| **Hybrid retrieval (dense + BM25 + RRF)** | ALREADY hybrid: pg_trgm lexical (similarity + word_similarity + ILIKE phrase-recall arm, GIN trgm indexes) fused weighted with HNSW dense vectors; SystemOne decision model re-ranks in production. Known weakness (own code comment): trigram word_similarity SATURATES against chunks and cannot discriminate → verbatim hits normalize at 1.0 with date tie-break instead of real relevance ranking; no tsvector/ts_rank layer exists at all | EXPECT MODEST GAINS ONLY: candidate recall is already covered by trigram+phrase+vector; what BM25/tsvector adds is RANKING DISCRIMINATION for unquoted multi-term queries (IDF weighting + german stemming + length norm) — realistic +3–8pt recall@10 on identifier-heavy multi-term queries, ≈0 on short entity queries (name trigram is strong), and it would replace the saturation workaround (1.0 + date tie-break) with true relevance scoring. Prototype: tsvector GIN (german config) + websearch_to_tsquery + ts_rank_cd as a THIRD fusion signal — pure PG, no new extension; ParadeDB pg_search (true BM25) only if ts_rank_cd proves insufficient (superuser install, ops approval) |
| Contextual chunk prefixes | none | ADOPT LATER, synergistic: prefix = doc title + agenda item — depends on the per-agenda-item segmentation (see `improvements/protocol-top-segments/RESEARCH.md`) |
| MinHash near-dup removal | none | ADAPT: series/parallel public-nonpublic files create near-dups; worth a dedupe pass on embedding inputs, low priority |

## 3. Not transferable / different regime

- LanceDB disk index + 10M-scale projections — we are 100× smaller with
  PG storage; irrelevant until the corpus changes shape.
- Golden-set methodology transfers, the specific 200-question set does
  not (ours must be built from real /ask logs + KG spot checks).
- Their 'structured 10M documents' assumption hides their hardest
  problem (chunk context) — our analog is the chunk↔agenda-item
  mapping, which their corpus trivially has and ours lacks (research
  doc above).
- The H100/vLLM setup: our LLMs are remote (IONOS/deepinfra/HF) — the
  judge/verification calls must respect measured batch limits (batch 8,
  contention behavior).

## 4. Suggested order (decision input, no commitment)

1. Hybrid retrieval layer (BM25+RRF over existing chunk store) — small,
   testable, immediate recall win on identifier queries.
2. Calibrated abstention + claim-verification on the answer path —
   closes the documented transparency residual.
3. Multi-hop decomposition experiment on logged queries.
4. Chunk-context prefixes after agenda segmentation lands.
