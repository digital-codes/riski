# Tasks

## 1. Config + bounded ask pool

- [x] 1.1 Instance-config read helpers for `search.listwise_shards`
      (default 1; env override `RISKI_SEARCH__LISTWISE_SHARDS`) and a
      lazy `ThreadPoolExecutor(max_workers=4, thread_name_prefix="ask")`
      in `src/search/pgTimeline.py` with `RISKI_ASK_PARALLEL=0` kill
      switch — verify: unit tests assert default/override parsing and
      that the kill switch returns a sequential executor; existing
      `_listwise_config` tests stay green.
- [x] 1.2 Kill-switch documentation in the config comment block and
      README search bullet — verify: docs crosscheck grep finds both
      switches (`listwise_shards`, `RISKI_ASK_PARALLEL`).

## 2. Listwise sharding

- [x] 2.1 Shard split helper: contiguous fused-order slices, shard count
      auto-collapsed to 1 when the window ≤ `MIN_SHARD_SIZE` (5) or
      shards ≤1 — verify: unit tests for 25→4 shards, 12→3 shards,
      5/≤5→1 shard (recall: 12-02 filtered searches had ~5-candidate
      windows).
- [x] 2.2 Sharded `listwise_rerank`: per-shard prompt (same registry
      prompt, shard-local numbering), concurrent submit (cap 4), parse +
      shard-local decaying scores, cross-shard fused-order merge into
      the existing `{oparlKey: score}` shape; shard failure → that
      shard's candidates take the fused fallback while successful shards
      keep verdicts; call ids distinguishable per shard
      (`pgTimeline.listwise_rerank.<shard>`), prompt id unchanged —
      verify: unit tests for merge order, partial failure, kill switch
      single-call path; existing `test_unit_pgTimeline` listwise tests
      pass untouched.
- [x] 2.3 Wire `search_stage` to the sharded call (config-driven, no
      other call sites changed) — verify: full unit suite
      `pytest src/tests -m unit` green; sharded path covered by 2.2
      tests through `search_stage`'s listwise branch.

## 3. Summary context prewarm

- [x] 3.1 Prewarm fetch in `search_stage`: submit `_file_text` /
      `_protocol_info`-equivalent rows / grounding-entry fetches for the
      fused window before the listwise call on the ask pool, await at
      stage end, attach under a private result key — verify: unit test
      that the cache fills during a mocked rerank latency and that a
      pool/kill-switch-off run produces no cache and no error.
- [x] 3.2 apiServer session handoff: move the result's prewarm key into
      `sess["summary_prewarm"]` at stage-1 registration — verify: unit
      test on the /ask session-store path (prewarm present, removed from
      the client payload).
- [x] 3.3 `ResultSummarizer.summarize(context=...)`: consume prewarmed
      texts/protocol/grounding entries per oparlKey with per-key DB
      fallback; prompt assembly byte-identical with/without prewarm —
      verify: unit test builds summary twice (prewarm filled vs disabled)
      and asserts identical output strings including summary_files,
      refusal parsing, and grounding blocks; non-session execution
      path unchanged.
- [x] 3.4 Monolithic `search_and_summarize` path passes the prewarm
      through internally — verify: unit test asserts the internal key is
      consumed and never leaks into the JSON payload.

## 4. Verification and rollout prep

- [x] 4.1 Full unit suite + no broken imports across the update/kg
      modules (`.venv/bin/python -m pytest src/tests -m unit`) — verify:
      suite green (pre-change baseline: all pass, 1 skipped).
- [x] 4.2 Live A/B probe on a running instance against the recorded
      baseline queries: sharded (default) vs single-call
      (`RISKI_SEARCH__LISTWISE_SHARDS=1`) — compare kept top-file sets,
      rerank wall time, and the rerank→summarize gap from
      `log/llm_debug.log`; record results in
      `docs/llm-latency-report.md` (re-measure section) — verify:
      report section added with both runs' numbers and chosen default.
- [x] 4.3 Endpoint regression: `RISKI_ASK_PARALLEL=0` end-to-end /ask +
      /summarize still returns the pre-change behavior and identical
      summary — verify: probe observation noted in the report's
      re-measure section.

## Workflow follow-up

- After tasks 4.1–4.3: update `docs/todo.md` (strike this change's
  item with evidence pointer), README + module docstrings quote the
  final default shard count, then archive per OpenSpec discipline.
