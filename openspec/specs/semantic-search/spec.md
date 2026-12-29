# semantic-search Specification

## Purpose

Covers the read/query paths over the imported data: structural graph queries about files and their relations, pgvector-based semantic search, and the interactive semantic search/timeline CLI — all using read-only database access. Recall signal fan-out is concurrent, and facet/query-embedding results are cached.

## Requirements

### Requirement: File relation queries
The query module SHALL report which `File` rows are not referenced by any meeting, paper, or agenda-item association table, and SHALL return the related meeting, agenda-item, and paper identifiers for a given file or agenda item. These read-only queries SHALL use read-only credentials when available.

#### Scenario: Find unreferenced files
- **WHEN** the unreferenced-files query runs on a database where some files have no association rows
- **THEN** exactly those files are returned

#### Scenario: Related ids for a file
- **WHEN** the related-ids query runs for a file linked to meetings, agenda items, and papers
- **THEN** the corresponding identifier sets are returned for each relation kind

### Requirement: Vector search
The vector search module SHALL embed a query text via the shared remote
client (one embedding per query, shared across recall signals), search the
content-embeddings table by cosine similarity at chunk granularity, and
return the closest files with their similarity scores, limited by a
configurable maximum count and optional score cutoff. Files SHALL be
represented by their best-matching chunk (lowest distance per file); the
matched chunk SHALL be available as provenance for reranking and citation.

#### Scenario: Search returns ranked files
- **WHEN** a query is embedded and searched against a populated embeddings
  table
- **THEN** results are files ordered by descending similarity of their best
  chunk and capped at the requested maximum

#### Scenario: Score cutoff filters weak matches
- **WHEN** a minimum similarity is configured
- **THEN** results below that similarity are excluded

#### Scenario: Matched chunk provenance

- **WHEN** a file is recalled via a specific chunk
- **THEN** the result exposes that chunk's index (and/or character range)
  for downstream use

### Requirement: Semantic timeline CLI
The timeline CLI SHALL combine vector search with reranking, resolve related meetings/agenda items/papers for the matched files, build a timeline grouped into fixed windows (30 days) around matched files, optionally summarize the top files via the chat client, and save the results as JSON.

#### Scenario: Timeline is grouped and saved
- **WHEN** the CLI runs with a search phrase against a populated database
- **THEN** a JSON result file exists containing matched files with related entities grouped into 30-day windows

#### Scenario: Summarization is optional
- **WHEN** summarization is disabled
- **THEN** the CLI completes without any chat-model calls and still writes the timeline JSON

### Requirement: Lexical name recall
Search SHALL produce lexical candidates using trigram similarity over the
indexed `name` columns of Paper, File, AgendaItem, and Meeting (indexes
already created by pgGen), with a configurable similarity threshold and
per-table candidate count. Every lexical candidate SHALL carry its trigram
similarity in the candidate provenance so downstream stages (fusion
weighting, rerank override, output `match` block) can use it. A candidate
whose only signal is a lexical hit SHALL NOT be excluded from the final
`top_files` list solely because its rerank score is below the acceptance
cutoff; such candidates SHALL be ranked by the combined fusion/rerank
score and remain eligible for the summary stage.

Quoted spans in the query SHALL be treated as phrase terms: a quoted
phrase SHALL produce additional phrase-scoped lexical candidates — entities
whose name column contains the phrase (case-insensitively) as a contiguous
substring — whose score SHALL place them at least as high as the ordinary
lexical signal would, so a phrase embedded in a long name is reliably
recalled. Quoted phrases SHALL be exempt from stop-term stripping on both
the query side and the phrase side. Phrase-recalled candidates SHALL carry
the matched phrase in their provenance (`phrase_match`), and a phrase-matched
File SHALL receive the same rerank-override protection as a lexically-certain
File. The un-quoted remainder of the query SHALL keep today's whole-string
trigram behaviour; the embedding queries for the vector signals SHALL use
the quote-free query.

For the File table, phrase recall SHALL additionally match body text: a
File whose stored chunk text (`File_chunks.text`) contains the phrase
(case-insensitively, contiguous) SHALL be recalled as a phrase-text
candidate, scored as a verbatim hit (strongest lexical contribution), with
the best-matching chunk (the shortest containing chunk) recorded in the
provenance (`phrase_chunk`) and used as the refiner's input for that file.
A trigram GIN index on `File_chunks.text` SHALL exist so the containment
match is index-accelerated; among phrase-text candidates, ordering SHALL
prefer the newest attached-meeting date before the `oparlKey` tie-break.

#### Scenario: Exact name fragment is recalled
- **WHEN** a query contains a name fragment (e.g. committee or paper title substring) whose embedding distance is mediocre
- **THEN** the matching entities enter the candidate set via the lexical signal

#### Scenario: Lexical-only File is not rerank-dropped
- **WHEN** a File matches the query with trigram similarity above the lexical threshold but scores below the rerank cutoff
- **THEN** the File stays in `top_files` (ranked by the combined score) and is available to the summary stage

#### Scenario: Lexical similarity in provenance
- **WHEN** a File or entity is recalled via the lexical signal
- **THEN** its `match` provenance includes `lexical_sim` with the similarity value

#### Scenario: Quoted phrase recalls names containing it
- **WHEN** the query is `suche "die Anstoß"` and corpus names contain the
  literal phrase "die Anstoß" embedded in longer titles
- **THEN** those entities are recalled as phrase candidates and rank among
  the leading lexical results

#### Scenario: Phrase match is provenance-visible and rerank-safe
- **WHEN** a File is recalled through a quoted phrase
- **THEN** its match provenance names the phrase (`phrase_match`), and the
  File is not dropped below the rerank cutoff

#### Scenario: Unquoted words keep whole-string behaviour
- **WHEN** the query mixes a quoted phrase and free words, e.g.
  `Bericht "die Anstoß" Vereinsarbeit`
- **THEN** the free words are compared as today (whole-string trigram
  similarity), the quoted phrase is compared as an exact substring term,
  and both contribute to the fused candidate set

#### Scenario: Stop terms do not break the phrase
- **WHEN** a stop term (e.g. the city name) occurs inside a quoted phrase
  or before it (`"Anstoß Karlsruhe"`)
- **THEN** the quoted phrase is compared to names verbatim — stop-term
  stripping does not alter its words — while the unquoted remainder is
  stripped as usual

#### Scenario: Vector signals see the quote-free query
- **WHEN** any query containing quoted spans is embedded for the
  name-vector or content-vector signal
- **THEN** the embedded text contains the phrase words without quote
  characters

#### Scenario: Quoted phrase recalls files whose body text contains it
- **WHEN** the query is `suche "die Anstoß"` and stored document text of
  19 corpus files contains the phrase while their names do not (verified
  corpus state: minutes, Anträge, Stellungnahmen)
- **THEN** those files are recalled as phrase-text candidates, ranked by
  newest meeting date among them, and enter the answer document list with
  `phrase_match` provenance

#### Scenario: Matched chunk becomes the refiner input
- **WHEN** a File is recalled via body-text phrase match
- **THEN** its provenance carries the chunk index of the shortest containing
  chunk (`phrase_chunk`), and a summary refine reads that chunk for the file

#### Scenario: Trigram index supports body-text containment
- **WHEN** `pgGen` runs a schema-only or full import, or the API server
  starts against a database where the index is missing
- **THEN** a trigram GIN index on `File_chunks.text` exists (idempotent
  creation)

### Requirement: Name-vector recall
Search SHALL produce vector candidates over `{item}_name_vecs` tables for
Paper, AgendaItem, Meeting, and File, using the shared query embedding.

#### Scenario: Name vectors seed non-file entities
- **WHEN** a query is semantically close to a Paper or AgendaItem name
- **THEN** that entity is returned as a matched entity, not only files —
  enabling graph entry points beyond files

#### Scenario: Missing name-vector table degrades gracefully
- **WHEN** a name-vector table is absent or empty
- **THEN** recall completes with the remaining signals and a coverage note
  is logged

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

### Requirement: Recall depth and rerank window
Search SHALL produce `per_signal` candidates per signal (instance-config
`search.per_signal`, default 100) and expose up to `max(top_k,
per_signal)` fused file candidates to the rerank stage. The rerank gate
SHALL run over the first `search.rerank_max_candidates` (default 60)
candidates by fused score *before* the final `top_k` cut; candidates
beyond that window SHALL receive the fallback score `fusion × rerank_cutoff`
(at or below every reranked file). The final `top_files` list SHALL be
sorted by kept score and cut to `top_k` after the gate. When no
cross-encoder reranker is configured, a listwise chat rerank (single
`SUMMARY_MDL` call, `search.listwise_window` default 50, strict-JSON
verdict) MAY rank the fused-first candidates; model-relevant candidates
SHALL keep decaying scores floored at the cutoff, non-relevant ones a
weak score (gate-rejected unless lexically overridden), and any failure
SHALL degrade silently to fused order. The listwise call count and
sharding provisions are specified in "Listwise rerank stage".

#### Scenario: Deep content match survives default top_k
- **WHEN** a relevant document's best chunk ranks inside the per-signal candidate set but its fused rank is beyond top_k, and the reranker scores it well
- **THEN** the document appears in `top_files` for the default API `top_k`

#### Scenario: Candidates beyond the rerank window keep a clamped score
- **WHEN** a candidate's fused rank is beyond `rerank_max_candidates`
- **THEN** it keeps score `fusion × rerank_cutoff` and cannot outrank an accepted file

#### Scenario: Listwise rerank degrades gracefully
- **WHEN** the listwise chat call fails or returns unparseable output
- **THEN** ordering falls back to the fused order and the search completes

### Requirement: Listwise rerank stage
The listwise stage MAY issue its chat verdicts concurrently instead of
one call: the fused-first window SHALL split into at most
`search.listwise_shards` (default 4; `1` restores the single call; env
`RISKI_SEARCH__LISTWISE_SHARDS` overrides; values are clamped to 1..4)
contiguous shards by fused order, and at most 4 shard calls SHALL run
concurrently. Every shard
SHALL use the same prompt contract with shard-local numbering. The
merged verdict SHALL be deterministic per configuration — shard-local
model order inside a shard, fused order across shards — and SHALL land
in the same `{oparlKey: rerank_score}` shape the single call returns. A
failing or unparseable shard SHALL degrade exactly like the single-call
failure for its candidates only, while successful shards' verdicts
still apply. Single-call and sharded runs of one query are NOT required
to produce identical verdicts. The shard count is a per-deployment
choice keyed to the chat model: reasoning models (mistral-5*) reason
per candidate, so the fan-out wins there (measured 2026-12-29,
`docs/llm-latency-report.md` update section), while non-reasoning models
measured WORSE sharded and keep the single call.

#### Scenario: Sharded listwise respects the concurrency cap
- **WHEN** the listwise stage runs with `search.listwise_shards = 4` over a 25-candidate window
- **THEN** at most 4 shard calls are issued, each covering a contiguous fused slice with the same verdict contract, and the merged verdict covers exactly the window candidates

#### Scenario: Small windows stay single-call
- **WHEN** the fused window holds five candidates or fewer (e.g. narrowly filtered searches)
- **THEN** the stage issues one call over the whole window

#### Scenario: Sharded merge keeps fused order across shards
- **WHEN** shard relevant-lists are merged
- **THEN** ranking follows shard-local model order inside each shard and fused order between candidates of different shards

#### Scenario: Shard failure degrades only that shard
- **WHEN** one shard call fails or returns unparseable output while other shards succeed
- **THEN** the failed shard's candidates keep the fused fallback treatment (weak score, gate-rejected unless lexically overridden) and the successful shards' verdicts still gate their candidates

#### Scenario: Kill switch restores the single call
- **WHEN** `RISKI_SEARCH__LISTWISE_SHARDS=1` is set
- **THEN** the listwise stage issues exactly one call over the whole window (pre-change behavior)

### Requirement: Listwise call observability
Every listwise call (single or shard) SHALL remain identified in
`log/llm_debug.log` — listwise prompt id, shard-distinguishable call
id, duration, token usage — so the latency baseline in
`docs/llm-latency-report.md` stays re-measurable.

#### Scenario: Shard calls remain identified in the debug log
- **WHEN** a sharded listwise stage completes
- **THEN** every shard call is logged with the listwise prompt id and a shard-distinguishable call id, including its duration and token usage

### Requirement: Structured faceted filters
Search SHALL accept a structured filter list applied pre-fusion supporting
at minimum: `paperType` (set), year/date range with selectable basis
(Paper.date, Meeting start, File.date), `AgendaItem.result`,
`Consultation.role` and `authoritative`, tags by scheme and value, and
district.

#### Scenario: Filter to paper type
- **WHEN** a search runs with `paperType in ["Beschlussvorlage"]`
- **THEN** only papers of that type (and their related entities) enter the
  candidate set and rerank

#### Scenario: Filter consultations by year and outcome
- **WHEN** filters restrict to meetings within 2021 and agenda item result
  "beschlossen"
- **THEN** only entities associated with qualifying meetings/results are
  returned

### Requirement: Facet listing in results
Search results SHALL echo applied filters and SHALL include a `facets`
section listing available filter values with counts: distinct paperType and
result values, years present, and per-scheme tag counts.

#### Scenario: Facet listing drives UI dropdowns
- **WHEN** a search result is returned
- **THEN** its `facets` section contains the distinct paperType values,
  result values, present years, and per-scheme tag counts with item counts

### Requirement: Concurrent recall signals
Hybrid recall SHALL execute the independent per-table, per-signal candidate
queries (lexical, name-vector, content-vector across Paper, File,
AgendaItem, Meeting) concurrently instead of sequentially. The fused result
for a given query, filters, and signal configuration MUST be identical to
the sequential execution, and a failure of one signal query MUST degrade to
that signal returning no candidates rather than failing the whole search.

#### Scenario: Result parity with sequential execution
- **WHEN** the same query, filters, and signal toggles run through the
  concurrent implementation and a recorded sequential baseline
- **THEN** the fused candidate ordering and scores are identical

#### Scenario: Concurrent execution
- **WHEN** hybrid recall runs with timing instrumentation enabled
- **THEN** the per-signal queries overlap in time (total wall time is
  below the sum of individual signal durations for multi-signal searches)

#### Scenario: Single signal failure degrades
- **WHEN** one signal query raises an exception
- **THEN** that signal contributes no candidates and the other signals
  still produce a fused result

### Requirement: Facet listing cache
The facet listing SHALL be cached in-process with a time-to-live (default
10 minutes) so repeated requests do not recompute the aggregates. Cached
facets SHALL be invalidated when the data pipeline writes new data. A
cache-miss MUST produce exactly the same listing as an uncached call.

#### Scenario: Repeated requests served from cache
- **WHEN** `/facets` or the per-search facet block is requested twice
  within the TTL
- **THEN** the second request does not recompute the aggregates and
  returns the same content

#### Scenario: Cache invalidated after sync
- **WHEN** a data update writes new OParl entities
- **THEN** the next facet request reflects the new data within the same
  process

### Requirement: Query embedding cache
Query embeddings SHALL be cached in-process with a bounded size (LRU,
default 256 entries) keyed by model and text, so repeated queries skip the
remote embedding call. Document-content embeddings SHALL NOT be cached
(their volume makes the cache pointless).

#### Scenario: Repeated query skips the remote call
- **WHEN** the same query text is embedded twice within the cache size
- **THEN** the remote embedding endpoint is called only once and both
  callers receive the same vector

#### Scenario: Different texts still reach the remote client
- **WHEN** distinct query texts are embedded
- **THEN** each is fetched from the remote endpoint normally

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
