# Tasks

## 1. Informative-pair guard (read + extraction paths)

- [x] 1.1 `src/kg/kgVocab.py`: helper `request_class_pair_types()` (or
      equivalent) returning the extractable request-type set from
      `papertypes` classes (`class == "request"`, unknown ⇒ extract as
      today, defensive) plus the inverse skip set; log the resolved sets
      once (debug) — verify `python -m pytest src/tests/test_unit_kg_vocab.py -q`
- [x] 1.2 `src/kg/kgQueries.py` — `statements_for_papers`: exclude pairs
      whose `request_type` is not in the extractable set (SQL filter,
      list passed from the vocab helper) — `/search`+`/ask`, `/followup`
      and summarizer grounding skip informative pairs in one place;
      unit test: informative pair returns empty statement block,
      request-class pair unchanged — verify
      `python -m pytest src/tests/test_unit_kg_queries.py -q`
- [x] 1.3 `src/kg/kgStatements.py`: skip informative pairs in the
      extraction queue (before any LLM call), stats counter
      `skipped_informative`; unit test with a mocked informative pair —
      verify `python -m pytest src/tests/test_unit_kg_* -q`
- [x] 1.4 Verify no record data changes: `python -m src.kg.kgMigrate`
      dry run reports the same planned counts; informative-pair
      statements still present in PG (content kept, now unread as facts)

## 2. Response-stage-only grounding

- [x] 2.1 `src/search/pgResultSummarizer.py` — `_grounding_blocks`
      selects only `entry["response"]`; the "Antrag:" parts disappear
      from blocks; label simplification exactly one response part set;
      unit test: pair with request-only fields yields no block fields
      from the request side — verify
      `python -m pytest src/tests/test_unit_pgResultSummarizer.py -q`
- [x] 2.2 `/followup` grounding builder (`apiServer`) uses the same
      response-only selection (statements of prior top-docs) — unit
      test with mocked statements
- [x] 2.3 Footer/`n_grounded` counting counts documents with usable
      response statements (unchanged semantics, re-test)

## 3. Grounding payload exposure (both routes)

- [x] 3.1 `src/search/pgResultSummarizer.py` — assemble per-file
      `grounding: {pair_id, fields}` from the same response-stage
      selected values; `_summary_files` entries carry it; `/summarize`
      payload forwards untouched (files payload `{**f}` already carries
      new keys) — unit test on `_summary_files` shape
- [x] 3.2 `src/search/graphModel.py` — `expand_neighbors` enriches
      returned File nodes with `grounding` when the file's pair has
      usable response statements (readonly PG lookup, best-effort —
      failure leaves the node un-enriched); unit test with a mocked
      File node pair
- [x] 3.3 Confirm existing consumers tolerate the new key: `npm run
      build` in `app/` (file payloads flow through unchecked spreads)

## 4. Grounding-priority prompt section (both call paths)

- [x] 4.1 `config/instruction_prompts.json`: new id
      `kg-grounding-priority-rule` (catalog-authored, no `source`; text:
      authoritative baseline + no-contradiction guarantee + divergence
      description rule; German, in the style of the existing summary
      instructions) — verify JSON parses and ids unique
- [x] 4.2 `src/search/pgResultSummarizer.py`: replace the inline
      `grounding_note` with the cataloged section appended when any
      grounding block is present, for BOTH paths; `call_id` suffix
      `+grounding-rule` (mirrors `+protocol`); keep provenance footer
      logic unchanged — verify one prompt render against the tests
- [x] 4.3 `docs/prompt-registry.md`: catalog section updated with the
      new id (description, no source, call-id suffix convention)

## 5. Frontend "Fakten" button + popover

- [x] 5.1 New popover component (Vanilla Vue, German labels, closes on
      outside click / second activation, accessible toggle) — verify
      `npm run build` in `app/`
- [x] 5.2 `app/src/components/SummaryCard.vue`: render "Fakten" per
      file row when `entry.grounding` exists, wire it to the popover
      with the entry's fields — verify visually with a grounded sample
      result (mock fixture) and with an ungrounded row (button absent)
- [x] 5.3 app verification: no JS test runner configured in `app/`
      (build-only toolchain) — gating verified via `npm run build` plus
      the static `v-if="f.grounding"` binding (button exists only for
      grounded rows; ungrounded rows render none); fixture render test
      intentionally dropped with runner-free toolchain

## 6. Null-safety + consistency tests

- [x] 6.1 `src/tests/test_unit_pgResultSummarizer.py`: regression tests
      — heterogeneous response shapes produce exactly the non-null
      fields per block; empty-bit document gets NO block and is not
      counted in `grounding=…/pairs=N`; priority section present on
      initial AND refined prompts (assert on prompt-mock), absent with
      no grounding; request-stage values never in blocks
- [x] 6.2 No-contradiction scenario test: prompt containing a grounded
      outcome ("einstimmig zugestimmt") + conflicting doc text asserts
      the instruction text instructs to prefer the statement value (the
      adversarial model behaviour itself is out of unit scope)
- [x] 6.3 Run the full suite: `python -m pytest src/tests -q`

## 7. Docs

- [x] 7.1 `docs/kg-integration-flow.md`: grounding rule section on both
      prompt paths; response-stage-only selection; the `grounding`
      payload on /summarize + /expand; the "Fakten" popover in the UI
      flow diagram
- [x] 7.2 `docs/kg-extraction-structure.md`: §2 Region C / §7 — the
      informative guard as derived filter; response-stage-only
      grounding; API exposure; workflow status note (extraction still
      manual via kgUpdateVerify until unified-update-pipeline lands)

## Workflow follow-up

- `/opsx-verify` then `/opsx-archive` after apply.
