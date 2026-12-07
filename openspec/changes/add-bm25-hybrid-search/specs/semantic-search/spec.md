# Spec Delta — add-bm25-hybrid-search

## Purpose

Give hybrid search a term-rank signal over stored chunk text so that
unquoted multi-term queries get IDF-weighted, length-normalized ranking
instead of saturated trigram scores, without changing the one-line-per-
file result contract or any existing signal.

## MODIFIED Requirements

### Requirement: Signal fusion

Hybrid recall SHALL fuse per-signal ranked lists with weighted fusion
using signal-type weights, applied to the default fusion in the API
search path: the lexical signal SHALL receive the highest weight, the
name-vector signal a medium weight, and the content-vector signal the
base weight (defaults 1.5 / 0.8 / 1.2, configurable). Fusion SHALL
support two modes — normalized per-signal score blending (default,
with configurable calibration anchors) and rank-only reciprocal-rank
fusion — and SHALL NOT change the result-contract shapes. All fusion
weights SHALL be deployment-configurable via the instance config
`search` section (env → config file → code defaults); reverting to
unweighted RRF SHALL be possible per instance via the config kill
switch. Each signal SHALL be individually disableable. Any listwise
chat rerank or cross-encoder reranker, when configured, SHALL act as the
final reordering step over the fused candidates; when reranking is
dropped, fused ordering SHALL stand.

#### Scenario: Weighted fusion ranks lexical hits above weak vector hits
- **WHEN** a File has a direct lexical hit and other files rank higher only by content-vector proximity
- **THEN** the lexically-matching File outranks the vector-only files in `file_candidates`

#### Scenario: Score blending preserves within-signal strength
- **WHEN** two candidates match the same signal with clearly different raw scores (e.g. cosine distance 0.35 vs 0.47)
- **THEN** the score-blend fusion ranks the stronger match above the weaker one

#### Scenario: Weights tuned per instance
- **WHEN** an instance config (or `RISKI_SEARCH__FUSION_WEIGHTS__LEX` env override) sets custom fusion weights
- **THEN** fusion uses those weights and the code defaults are untouched

#### Scenario: Kill switch restores unweighted behaviour
- **WHEN** `search.weighted_fusion: false` is set for the instance (or `search.fusion_mode: "rrf"` selects rank-only fusion)
- **THEN** fusion uses plain unweighted RRF as before and no other stage changes

#### Scenario: Fusion completes with partial signals
- **WHEN** one signal returns no candidates
- **THEN** fusion completes with the remaining signals

#### Scenario: Disabled term-rank signal leaves fusion untouched
- **WHEN** the content-text term-rank signal is disabled (`search.bm25_recall: false` or env kill switch)
- **THEN** fusion runs over the pre-existing signals only and produces the same ordering as before the signal existed

#### Scenario: Enabled term-rank signal participates like any signal
- **WHEN** the term-rank signal is enabled and returns fewer candidates than its configured `per_signal` budget
- **THEN** its candidates enter weighted fusion (or RRF) under the signal key `bm25` with the instance-configured weight, and a missing `per_signal` entry for it changes nothing

## ADDED Requirements

### Requirement: Content-text term-rank signal

Search SHALL offer a bm25-style term-rank signal over STORED CHUNK TEXT
of files, driven by a german-configured full-text match on the PII-masked
chunk mirror, ranked by a term-frequency/IDF-style rank function with
length normalization, and collapsed to one candidate per file carrying
the best chunk as witness.

#### Scenario: All-terms match outranks partial match
- **WHEN** an unquoted query contains several substantive terms and one file's chunk matches all of them while another matches only a subset
- **THEN** the all-terms file ranks above the partial file within the signal's candidate list

#### Scenario: No substantive terms yields no candidates
- **WHEN** the parsed query has no substantive terms for a full-text match (only quoted spans handled elsewhere, or pure stopwords)
- **THEN** the signal returns no candidates and fusion completes without it

#### Scenario: Masked mirror is the only text source
- **WHEN** the signal indexes or queries chunk text
- **THEN** it reads exclusively the PII-masked mirror column and never raw chunk text

#### Scenario: Write-time parity with chunk updates
- **WHEN** chunks are (re)stored for a file
- **THEN** the term-rank index is current for that file's chunks within the same update pass, without a separate manual rebuild

#### Scenario: Kill switch disables the signal
- **WHEN** the instance config disables the signal (`search.bm25_recall: false`, env override supported)
- **THEN** no term-rank candidates are produced and no related latency is spent on any search path

#### Scenario: Index-backed candidate latency
- **WHEN** the signal runs with its GIN index present on the full-text column
- **THEN** candidate retrieval stays comparable to the other signals (no sequential scan of the chunk table in the search path)

#### Scenario: Per-file collapse with best witness
- **WHEN** multiple chunks of the same file match the query terms
- **THEN** the signal returns one candidate per file scored by its best-matching chunk and carries the chunk reference as provenance
