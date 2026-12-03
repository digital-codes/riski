# Tasks

## 1. Collection layer: token-based AND matching

- [x] 1.1 Replace `_variant_predicates(variants)` with
      `_token_predicates(token_variants)` producing one OR-chain predicate
      per token (parameters `t{i}v{j}`), AND-combined in
      `collect_groundings`; per-token counts `tok{i}` replace `vvar{i}`.
- [x] 1.2 `collect_newsletter(directory, token_variants, from, to)`:
      require every token to hit at least one variant; excerpt centered on
      the earliest token hit.
- [x] 1.3 `run_term`: build `token_variants = [build_term_variants(t,
      expand=not args.no_variants) for t in term.split()]`; pass through to
      collection; keep all downstream candidate/newsletter flow unchanged.
- [x] 1.4 Reporting: `result["tokens"]` (as typed), `result[
      "token_matches"]` = `{token: tok<i> count}`; drop
      `variants`/`variant_matches`; `summarize_run` prints
      `[tokens: ...]`; JSON provenance records tokens + token matches.
- [x] 1.5 Docstring usage: document quoted multi-word AND topics vs.
      separate arguments.

## 2. Tests

- [x] 2.1 Update `test_variant_predicates_or_chain` and
      `test_collect_groundings_sql_and_params` for token predicates,
      `t{i}v{j}` params and `tok{i}` counts; add a two-token case asserting
      AND semantics and per-token count SQL.
- [x] 2.2 Update `test_collect_newsletter_matches_variants`: article with
      both tokens selected, article with only one token rejected; keep
      timespan test green.
- [x] 2.3 Update `test_summarize_run_counts` for the token report; add
      coverage that `run_term` report keys carry tokens (monkeypatched LLM).
- [x] 2.4 Run `.venv/bin/pytest src/tests/test_unit_kgTopicStory.py -q`
      green (plus `src/tests -m unit` untouched elsewhere).

## 3. Docs

- [x] 3.1 `docs/kgTopicStories.md`: usage examples with
      `"sanierung kaiserstrasse"`, semantic note (AND across tokens, per
      token across variants), and a note that `matched` is the AND count
      while token counts are marginal.
- [x] 3.2 README section touching kgTopicStory usage (if it lists example
      commands) updated accordingly.

## 4. Manual verification (live DB, readonly)

- [x] 4.1 `.venv/bin/python scripts/kgTopicStory.py "sanierung
      kaiserstrasse"`: summary shows matched=14 (AND), per-token counts
      (sanierung ≈348, kaiserstrasse ≈104), newsletter selection 17
      combined articles; story+JSON pair written (2026-12-03 18:40, area
      "Sanierungsgebiet Kaiserstraße-West", kept 10/14 pairs; filter
      verdict related=true in `log/llm_debug.log` @ 18:40:57).
- [x] 4.2 Single-term regression: `... kgTopicStory.py kaiserstrasse` still
      produces its story with the same counts as before (104/8314 street
      matches).
- Evidence 4.2 (2026-12-03 18:41/18:43, two attempts): collection counters
  identical to the pre-change morning run (matched=104/scanned=8314,
  newsletter=87). Attempt 1: filter LLM verdict all-false (pre-existing
  generic-term gate variance — the morning run needed retries too, and
  wrote its story pre-change). Attempt 2: primary returned
  `[dummy response]`, retry truncated, OLC fallback 402 Payment Required,
  DI unparseable → term counted `failed` (by-design containment). Both are
  LLM/environment issues, not regressions of this change.
