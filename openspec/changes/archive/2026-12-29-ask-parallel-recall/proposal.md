# Proposal

## Why

The interactive `/ask` path is fully serialized around two LLM stages the
user waits for: the listwise rerank (p50 1.1 s, p90 3.6 s, up to 181 s)
and the initial summary (summarize.1, p50 3.5 s, p90 6.9 s) — together
12.7 + 12.3 min of LLM busy time across the measured 28-day window
(`docs/llm-latency-report.md`). Beyond the model calls, 1.5–3.5 s pass
between rerank end and summary start while the summarizer re-fetches the
document texts the recall stage just touched. Both stages run single
calls over work that splits naturally, so bounding parallelism at 4
requests removes seconds per query — the owner set a ≥0.5 s
interesting-threshold and named rerank + initial summary as the latency
hurts (decision 2026-12-29).

## What Changes

- **Listwise rerank sharding**: `listwise_rerank` optionally splits its
  fused-first candidate window into ≤4 contiguous shards and runs the
  shard calls concurrently (bounded pool, max 4 in flight); verdicts
  merge deterministically (shard-local rank order, cross-shard order =
  fused order). Any shard failure degrades exactly like the current
  single-call failure (fused order, silent). Single-call behavior stays
  available via config/env kill switch.
- **Summary context prewarm**: the recall stage prefetches the
  summarizer's context inputs (teaser/chunk texts per top file, protocol
  rows, grounding entries) concurrently with the rerank call and stores
  them on the session; `/summarize` consumes the cache instead of
  re-fetching. Behavior and output of the summary are unchanged — the
  prewarm only removes server-side fetch time from the measured
  3.3–4.8 s rerank→summary gap.
- **Parallelism cap**: all new request concurrency is bounded at 4
  concurrent remote calls through a dedicated small pool; DB prefetch
  rides the existing hybrid-signal pool pattern.
- Nothing else changes: decode/SystemOne, refine (summarize.2), the
  nightly batch loops, and gremium flows keep current behavior (owner
  decisions: SystemOne acceptable, refine patience acceptable, batch
  performance not critical).

**Measured outcome (live A/B probe 2026-12-29, see
`docs/llm-latency-report.md` re-measure section): neither lever meets
the owner's ≥0.5 s bar on the mistral endpoint.** Rerank sharding
regresses (fixed per-call model latency + provider queueing: +0.4 to
+2.5 s); the prewarm-addressable server-side gap measured ~0.4 s (the
production rerank→summary gap is frontend-dispatch time). Ships with
production defaults unchanged: `listwise_shards: 1` (pre-change single
call), prewarm remains on but is behavior-neutral and kill-switchable
(`RISKI_ASK_PARALLEL`). Sharding stays an opt-in for token-scaling
endpoints (e.g. reasoning models where call latency scales with prompt
tokens).

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `semantic-search`: the listwise rerank requirement changes from
  "single SUMMARY_MDL call" to "single call OR ≤4 concurrent shard
  calls" with merge/degradation/kill-switch contract.
- `staged-results`: gets a requirement that stage 1 MAY prewarm the
  summary context on the session and the summary MUST be identical with
  and without the prewarm.

## Impact

- `src/search/pgTimeline.py` — `listwise_rerank` (sharding + merge +
  bounded pool), `search_stage` (prewarm submit/await).
- `src/search/pgResultSummarizer.py` — optional prewarmed-context
  consumption (text/grounding/protocol lookups hit the session cache
  first, DB fallback unchanged).
- `src/search/apiServer.py` — /ask hands the prewarm store into the
  session dict; no endpoint contract change.
- `config/instance.yaml` (`search` section) + env kill switches.
- Tests: new unit tests for shard split/merge/degradation, kill
  switches, prewarm fill/miss parity; existing listwise unit tests keep
  passing (single-call default preserved for them).
- Docs: README search bullets, module docstrings,
  `docs/llm-latency-report.md` gets a re-measure note after rollout.
