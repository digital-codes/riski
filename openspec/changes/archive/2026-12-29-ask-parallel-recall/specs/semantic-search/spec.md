# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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
