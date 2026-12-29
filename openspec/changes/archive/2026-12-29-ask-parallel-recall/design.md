# Design

## Context

Baseline measurements in `docs/llm-latency-report.md` (2026-12-29): the
`/ask` path is a strictly serial chain — decode (~0.3 s) → recall/DB gap
(~1–3.5 s) → listwise rerank (p50 1.1 s / p90 3.6 s, single call over up
to 25 window candidates) → gap 1.5–3.5 s (frontend dispatch + summarizer
text/grounding/protocol fetches) → summarize.1 (p50 3.5 s / p90 6.9 s,
single call). Parallel recall signals already exist
(`pgHybridSearch._hybrid_executor`, 12 workers, `RISKI_PARALLEL_SIGNALS`
kill switch); the embedding pre-warm during decode already uses it
(`pgIntentRouter.ask`).

Key code shape: `listwise_rerank()` (pgTimeline.py ~:387) builds one
prompt from `candidates` + `snippet_lookup`, one
`remote.chat(..., call_id="pgTimeline.listwise_rerank.1")`, strict-JSON
`{"relevant": [ids]}` → decaying scores `1.0 - 0.5*(pos-1)/n`.
`search_stage()` calls it once (~:1956) with the fused-first window.
`ResultSummarizer.summarize()` re-fetches texts (`_file_text`), protocol
rows (`_protocol_info`) and grounding entries (`_grounding_entries`)
when `/summarize` arrives after `/ask`; the apiServer session dict
(`_sessions[session_id]`) already carries shared per-session state.

## Goals / Non-Goals

**Goals:**
- Cut the user-visible rerank latency by splitting the listwise stage
  into ≤4 concurrent shard calls (smaller prompts return faster; p90
  tails shrink).
- Remove the server-side fetch portion of the rerank→summary gap by
  prefetching the summarizer context concurrently with the rerank call.
- Keep remote-call concurrency globally ≤4 for the new fans (owner cap).
- Everything kill-switchable and unit-tested; no output change for the
  summary.

**Non-Goals:**
- Decode/SystemOne, refine (summarize.2), gremium flows: unchanged.
- Nightly batch loops (teasers, pgSummarize, geoGate, tags, tune,
  topic-story): deferred by owner decision 2026-12-29.
- No prompt-text changes to the listwise or summary prompts (registry
  contents stay byte-identical).
- No speculative pre-gate summarization (rejected — wasted tokens and
  refused-verdict conflicts; see Risks).

## Decisions

**1. Shard split = contiguous fused-order slices, ≤4 shards.**
`window (≤25)` → shards of `ceil(n / shards)` in fused order. Shard
count adapts: `min(search.listwise_shards, ceil(n / MIN_SHARD_SIZE))`
with `MIN_SHARD_SIZE = 5` so tiny windows (≤5 candidates, e.g. filtered
searches) stay single-call. Alternative rejected: score-based split
(mixes strong/weak candidates in every shard — that is desirable for
quality but makes shard latency uneven; contiguity keeps shard prompt
sizes even, which is the latency lever).

**2. Shard fan-out on a dedicated bounded pool.** New module-level lazy
`ThreadPoolExecutor(max_workers=4, thread_name_prefix="ask")` in
pgTimeline, mirroring `_hybrid_executor` (env kill
`RISKI_ASK_PARALLEL=0` → sequential submit/collect, still shard-shaped
so semantics are identical). 4 workers also throttle the prewarm DB
fan-out. Alternative rejected: reusing `_hybrid_executor` (12 workers —
would break the explicit "max 4" cap when both fans overlap).

**3. Merge rule: shard-local model order, fused order across shards.**
Per shard: same decaying formula over the shard's local candidate count
(keeps the gate's cutoff-floor semantics indistinguishable in shape).
Cross-shard: final ordering keys purely on the gate outcome + fused rank
(exactly like today, where the gate's kept score is floored at cutoff
and the fused order breaks ties), so no new ordering semantics are
introduced. Verdict dict keys are oparlKeys — no renumbering needed
(shard prompts number locally; parse maps back via shard-local
candidates list).

**4. Partial shard failure = whole-window semantics per shard.** A
failed shard marks its candidates "not ranked": they take the same path
candidates take today when the single call fails (weak
`_LISTWISE_NOT_RELEVANT_SCORE` route through `rerank_gate_decision`
with lexical override intact). Successful shards keep their verdicts;
no retry (retry would eat the latency win; degradation is silent and
rare).

**5. Prewarm lives on the session dict, not the summarizer class.**
`search_stage` cannot reach `_sessions`; `search_and_build_timeline` /
`/ask` return a result payload that the apiServer stores as
`sess["stage1"]`. Plan: `search_stage` starts the prewarm futures right
before the listwise call (it knows the fused window), awaits them at
stage end (worst case adds nothing — they overlap the rerank), and
returns the fetched context inside the result under a private key
(`"_prewarm"`); the apiServer moves it into
`sess["summary_prewarm"]`. `ResultSummarizer.summarize()` takes an
optional `context` mapping (texts/protocol/grounding by oparlKey);
the `/summarize` endpoint passes `sess.get("summary_prewarm")`.
`search_and_summarize` (monolithic path) passes the key through
internally. Awaiting at stage end (not fire-and-forget) avoids any
cross-thread race with /summarize reading the dict. Alternative
rejected: writing `sess` from search_stage (breaks the layered
search/apiServer boundary).

**6. Prewarm contents mirror exactly what summarize re-fetches:**
teaser-layer `File_chunks` text (+ downloadurl), per-file protocol row,
`kg-queries` grounding selection for the keyed files. The file set is
the fused window (superset of the gated top files — gate rarely removes
more than the model-refused tail); `/summarize` falls back per-key on a
miss so topology changes (agenda-block expansion adds siblings) are
covered by the normal fetch path. No embedded/metadata caches beyond
what exists.

**7. Config surface** (instance-config `search` section, env overrides
win, following `instanceConfig` precedence):
- `search.listwise_shards` (int, default 4; `1` = pre-change single
  call; env `RISKI_SEARCH__LISTWISE_SHARDS`).
- `RISKI_ASK_PARALLEL=0` disables the new pool (shards + prewarm run
  sequentially; behavior preserved, latency regresses to baseline).

## Risks / Trade-offs

**Measured (live probe 2026-12-29, report re-measure section): the
latency premise did not hold on the mistral endpoint.** Single-call
rerank latency varies 1.3–11.2 s run-to-run regardless of prompt size
(fixed per-call floor + provider queueing); 4-way sharding measured
+0.4 s to +2.5 s WORSE, and the prewarm-addressable server-side gap was
~0.4 s (below the ≥0.5 s owner bar; the production gap is
frontend-dispatch). Consequence: ship with `listwise_shards: 1`
(standing default), keep sharding + prewarm as kill-switched opt-ins.
Remaining trade-offs below describe the capabilities as built.

- [Sharded verdicts differ from single-call verdicts for the same
  query (model sees 4 small groups, no cross-shard comparison)] →
  Gate only needs relevant/not-relevant + rough order; fused order
  already breaks ties and lexical override saves lexically-certain
  files. Kill switch gives instant A/B; live probes compare kept-set
  parity before rollout. Verdict drift risk accepted by owner.
- [4 concurrent calls raise provider-side queueing/429 risk under
  many parallel users] → Cap is 4 per process and the API serves few
  concurrent requests today; errors degrade per-shard to fused order
  (no user-visible failure). Remote client retries remain in place.
- [Token cost rises slightly (4× system prompt + JSON scaffolding)] →
  ~200 tokens overhead per shard vs ~4k-token window prompts; bounded
  and kill-switchable. Negligible against the 6.35 M-token baseline.
- [Prewarm races/agenda expansion misses] → Futures awaited inside
  stage 1 (no cross-thread mutation after /ask returns); misses fall
  back to direct fetch (spec scenario).
- [Re-measure shows no p50 gain on small windows] → Shard count
  auto-collapses to single call under `MIN_SHARD_SIZE`, so small
  filtered searches pay zero overhead.

## Migration Plan

1. Land code with `search.listwise_shards = 1` default in repo config
   (behavior-identical), merge, deploy.
2. Flip to `4` on the deployment host; run the live probe trio (sharded
   vs `RISKI_SEARCH__LISTWISE_SHARDS=1` A/B on the same queries) and
   compare kept-sets + wall time from `log/llm_debug.log`.
3. Rollback = set the env/config switch back to `1` (or
   `RISKI_ASK_PARALLEL=0`); no schema, migration, or data change
   involved.

## Open Questions

(None — scope and caps fixed by the owner's 2026-12-29 decision; open
quantities (shard count default) verified by the rollout probe.)
