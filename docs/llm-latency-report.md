# LLM call latency report — log/llm_debug.log analysis (2026-12-29)

Derived from `log/llm_debug.log` (git-ignored, local-only) covering
2026-12-01 16:15 → 2026-12-29 13:04. Purpose: baseline for the
interactive-latency change `openspec/changes/ask-parallel-recall/` and
input for future parallelization decisions.

## Method and caveats

- Every prompt-bearing call is one JSONL record with `ts`, `call_id`,
  `prompt_id`, `endpoint`, `model`, `status`, `duration_ms`, token usage
  (`src/remote/__init__.py::log_llm_call`).
- `ts` is the **completion** time (written after the response arrives);
  call start = `ts - duration_ms`. All interval math below uses that.
- `duration_ms` covers the HTTP round trip only — DB/fetch work between
  calls is invisible to this log and appears as "gaps" inside sessions.
- Sessions = consecutive calls with >120 s between them (heuristic; bursts
  of a human or a batch script). Sum of `duration_ms` = "busy"; session
  span = "wall"; overlap factor = busy / wall.

## Totals

| metric | value |
|---|---|
| records | 4,714 (4,384 `ok` / 330 `error`) |
| tokens | 6.35 M total |
| LLM busy time | 207.8 min |
| endpoints | greenpt systemone 2,599 · mistral.ai 1,631 · ollama.com 328 · deepinfra 116 |
| models | metis (SystemOne) 2,599 · mistral-small-2603 1,625 · glm-5.3-flash:cloud 321 · Nemotron-3-Super 112 |

Errors: 322 are `[dummy response]` failures on the kgTopicStory OLC/DI
fallback legs plus 39 instrumented `missing prompt_id, call_id` entries
(unknown consumer, flagged by the registry enforcement already).

## Per-call families (all activity, ordered by total busy time)

| call family | n | busy | avg | p50 | p90 | max |
|---|---|---|---|---|---|---|
| kgTune.main (diagnose) | 321 | 62 min | 11.6 s | 12.9 | 13.4 | 49 s |
| pgTeasers.make_request | 484 | 21.8 min | 2.7 s | 2.4 | 3.9 | 8.7 s |
| kgTagSystemOne.assign | 2,304 | 18.3 min | 0.48 s | 0.46 | 0.55 | 2.0 s |
| kgTopicStory.write | 77 | 18.0 min | 14.0 s | 13.3 | 23.7 | 31.9 s |
| pgTimeline.listwise_rerank | 290 | 13.1 min | 2.7 s | 1.06 | 3.6 | 181.6 s |
| pgResultSummarizer.summarize.1+protocol | 155 | 12.7 min | 4.9 s | 3.5 | 6.9 | 111.1 s |
| geoGate._chat | 150 | 9.4 min | 3.8 s | 2.1 | 5.2 | 98.6 s |
| pgSummarize.request_summary | 76 | 8.4 min | 6.6 s | 5.9 | 9.9 | 23.2 s |
| kgTopicStory.filter | 36 | 8.1 min | 13.5 s | 8.5 | 29.3 | 32.5 s |
| pgIntentRouter.gremium_meeting_extract | 86 | 7.0 min | 4.9 s | 0.9 | 6.8 | 173.3 s |
| pgResultSummarizer.summarize (no protocol) | 60 | 7.0 min | 7.0 s | 4.7 | 10.8 | 94.9 s |
| pgCategorise._llm_classify | 66 | 3.4 min | 3.1 s | 1.0 | 2.8 | 109.8 s |
| kgStatements.extract | 95 | 3.2 min | 2.0 s | 2.1 | 3.2 | 4.4 s |
| kgTopicStory.views | 87 | 3.2 min | 2.2 s | 1.2 | 4.2 | 6.1 s |
| summarize.2+protocol (refine) | 23 | 3.0 min | 7.7 s | 7.1 | 10.1 | 17.6 s |
| IntentRouter.decode | 225 | 1.3 min | 0.35 s | 0.33 | 0.43 | 0.9 s |
| kgCrossCheck.check_pair | 70 | 0.4 min | 0.34 s | 0.33 | 0.40 | 0.9 s |

## Activity classes (sessions, corrected classification)

| class | sessions | wall | LLM busy | idle in burst |
|---|---|---|---|---|
| interactive search/summary (`/ask` path) | 54 | 144.4 min | 46.1 min | 99.1 min |
| kg tag batch + kgTune (12-03) | 12 | 85.7 min | 84.1 min | 1.5 min |
| kgTopicStory runs | 5 | 56.7 min | 32.3 min | 24.4 min |
| teaser batch (nightly 12-27) | 1 | 21.9 min | 21.8 min | 0.1 min |
| other (single calls, tests) | 29 | 11.9 min | 7.2 min | 4.7 min |
| report summaries batch (nightly) | 2 | 8.4 min | 8.4 min | 0.0 min |
| update pipeline geo gate (nightly) | 1 | 6.8 min | 6.7 min | 0.2 min |

The nightly update chain (2026-12-27 run) was 51.6 min wall / 48.0 min
busy — overlap factor 0.93, i.e. completely serialized loops.

## The interactive `/ask` critical path

One non-gremium query (2026-12-28 13:12:18, wall 12.3 s):

| step | start | duration | note |
|---|---|---|---|
| decode ×2 (SystemOne) | +0.0 / +0.9 s | 0.29 s each | batched questions, sequential attempts |
| gap | +1.2 → +4.4 s | 3.2 s | embedding + hybrid recall + entity matching (outside this log) |
| listwise rerank | +4.4 s | 1.03 s | ONE call, listwise window |
| gap | +5.5 → +8.7 s | 3.3 s | /ask return → frontend POST /summarize → summarizer text/grounding/protocol fetch |
| summarize.1+protocol | +8.7 s | 3.6 s | one call over all top files |

Component busy time over the 45 interactive bursts ≥20 s:
listwise_rerank 12.7 min (n=281), summarize.1 12.3 min (n=150),
summarize (no protocol) 6.8 min, gremium_meeting_extract 6.2 min,
refine 3.0 min, decode 1.3 min.

Measured gap between the rerank call's end and the next summarize start
(paired, n=270): median 4.8 s, p90 16.6 s — multi-query bursts inflate
this pairing, but single-query examples (3.3 s above) confirm there is
1.5–3.5 s of non-LLM time between the two LLM stages.

Finding: the const-prompt small rerank bursts in the log (pt≈851, ct≈8)
are eval/QA replay runs (nonsense test queries like "qwertyui xzz
blorb"), not a production serial loop — the production listwise stage is
one call per request.

## kgTopicStory (per-term serial chain)

`scripts/kgTopicStory.py` runs terms strictly sequentially; per term:
`views` 2.2 s → `filter` (story-relevance-filter, one prompt with all
candidates) 8.5–29 s → `write_story` 14 s × 2–3 areas. ~30–45 s per term,
fully serial across terms (24.4 min idle inside the runs comes from
DB/newsletter gathering between LLM calls).

## Parallelization assessment (cap 4 workers, ≥0.5 s bar)

Interactive path is the owner priority; nightly/batch explicitly deferred
(decision 2026-12-29, see change proposal). Candidates measured against
the data:

| option | place | est. saving | risk |
|---|---|---|---|
| listwise rerank shards (≤4 concurrent window shards, fused-order merge) | `search_stage` | 1–3 s per query at p50/p90 (single 25-candidate call → 4 small calls; smaller prompts return faster) | moderate — per-shard verdicts lose cross-shard comparison; gate needs relevant/not only, fused order remains the tie-break |
| summarizer context prewarm (file texts + grounding + protocol rows fetched concurrently with the rerank call) | `/ask` + `/summarize` | 0.5–1.5 s (hides the measured 3.3–4.8 s gap's server-side prep; frontend dispatch stays) | low — read-only prefetch keyed on session, output unchanged |
| refine (summarize.2) sharding | `/summarize refine` | 4–10 s user-visible, but user already has the teaser summary (accepted latency) | moderate — cross-document synthesis becomes per-doc + merge; explicitly out of scope |
| batch loops (teasers, pgSummarize, geoGate, categorise, tag loop, kgTune per-row, topic-story per-term) | update chain / kg scripts | nightly −25 to −30 min; kgTune day −35 min; topic-story −20 min | low (plain independent loops, patterns exist in `pgGen.py:343`) — deferred by owner decision |

Decode/SystemOne, gremium_meeting_extract, and embedding are single
calls or already parallel — no ≥0.5 s headroom found there.

## Follow-up

Change proposed: `openspec/changes/ask-parallel-recall/` — listwise
sharding + summarizer context prewarm with kill switches and output
parity gates. Re-derive this report after implementation by re-running
the same aggregation over a fresh `log/llm_debug.log` window.

## Re-measure (2026-12-29, live A/B probe, change ask-parallel-recall)

Setup: local uvicorn against the dev DB; two baseline queries
("Digitalstrategie der Stadt Karlsruhe" + the Governance query, middle
dot stripped for the sanitizer); legs: (1) shipped default
(`listwise_shards: 1`, prewarm pool on), (2) sharded
(`RISKI_SEARCH__LISTWISE_SHARDS=4`), (3) kill switch
(`RISKI_ASK_PARALLEL=0` — sequential, no prewarm). Timings from
`log/llm_debug.log` call records (`ts` = completion, duration_ms = HTTP
round trip).

**Listwise rerank, same query, same single-call config (across all
probes + the 13:02/13:04 operator runs):** 1.27 s / 2.96 s / 4.29 s /
4.81 s / 5.49 s / 6.14 s / 7.08 s / 11.24 s — the mistral endpoint's
per-call latency varies by ~10 s run-to-run and is dominated by a fixed
floor, not by prompt size.

**Sharding verdict: regression, not a win.**

| query | single call | 4 shards (wall = max shard) | delta |
|---|---|---|---|
| Digitalstrategie | 1.27 s | 1.63 s (1.03/1.56/1.63/1.25) | +0.36 s |
| Governance | 6.14 s | 8.67 s (1.30/2.32/6.42/8.67) | +2.53 s |

Fixed per-call model latency (~1-1.7 s floor) plus provider-side
queueing under 4 concurrent calls eat the theoretical token-size gain.
Sharded verdicts also drifted: one different file in the kept top-5,
one reordered rank (allowed by the spec, but shows the merge quality
cost). **Standing config: `listwise_shards: 1` (single call) — sharding
stays available behind config for token-scaling endpoints only.**

**Prewarm verdict: the addressable server-side gap is below the 0.5 s
bar.** With the scripts posting /summarize immediately after /ask, the
rerank-end → summarize-start gap measured 0.48 s (prewarm on, leg 1 q2)
vs 0.4 s (prewarm off, leg 3, live text fetches) — the recall→summary
gap observed in production (median 4.8 s) is dominated by the FRONTEND
dispatch (the /summarize POST follows the user-visible /ask response),
not by server-side text fetches. The prewarm hides ~0.1-0.4 s at zero
behavioral cost (pool tasks overlap the rerank wait; output parity
proven by unit test); in production its gain converges to ~0 because
the fetches finish long before /summarize arrives. **Keep it (harmless,
tested, kill-switched); expect no user-visible delta.**

**Summary identity / kill-switch regression (leg 3):** /ask + /summarize
completed end-to-end with `RISKI_ASK_PARALLEL=0` and no errors; kept-set
and refusal drift between legs traces to the rerank/summary model's
run-to-run variance (same config, different kept files) — the load-bearing
identity proof is the unit parity test (prompt + summary + summary_files
byte-identical with/without prewarm, prewarm-driven `_file_text` calls
dropped to the misses).

**Net result vs the 0.5 s threshold:** neither interactive lever meets
the owner's ≥0.5 s bar on the live mistral endpoint. The landed code is
kept as a neutral, kill-switched capability with production defaults
unchanged (`listwise_shards: 1`). The >0.5 s production rerank→summary
gap is frontend-dispatch time, which server-side parallelism cannot
address.

### Update 2026-12-29 15:05–15:11 — sharding pays off under the new
### reasoning model (`mistral-5-0-nano` as SUMMARY_MDL)

The deployment switched the chat model to `mistral-5-0-nano` (reasoning;
todo §17 precautions). Reasoning-token generation CORRELATES with
candidate count per call (shard pt 193/684/827/1388 → ct 121/310/366/525
in the same query), so single-call reranks now burn 1381–1522 reasoning
tokens over the whole window (4.75/5.99 s) while sharded walls:

| run | config | rerank wall | shard ct |
|---|---|---|---|
| Governance (×2) | shards=1 | 4.75 / 5.99 s | 1381 / 1522 (single call) |
| "forum recht" | shards=4 | 2.36 s | 121–525 |
| "platanen kaiserstrasse" | shards=4 | 5.20 s | 214/1365/217/320 |

3 of 4 shards finish in ≤ ~1.7 s; the wall is set by the worst shard.
~2.4 s / ~0.8 s better than the single-call samples (n=2 vs n=2,
different queries — direction consistent with the mechanism). Verdicts
all parsed strictly (`{"relevant":[...]}`; reasoning tokens stay in the
usage, content is the clean strip).

Residual tail risk: one shard can reasoning-spiral (1365 ct over an
890-token prompt in the platanen run) and set the wall. Cap options:
`REASONING_EFFORT=low` for mistral endpoints (todo §17 knob) or a
per-shard completion-token ceiling if mistral exposes one.

Recommendation: with a reasoning chat model, run `listwise_shards: 4`;
keep `1` for non-reasoning models (the 13:59 mistral-small A/B). The
sharding decision is MODEL-DEPENDENT — config choice per deployment.
