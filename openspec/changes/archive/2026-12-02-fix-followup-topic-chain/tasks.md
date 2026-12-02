# Tasks

## 1. Thread state: chain field

- [x] 1.1 Add `chain` to `new_thread()` and backfill it in
      `maybe_new_thread()` with `setdefault("chain", [])` in
      `src/kg/kgFollowups.py`; verify `python -c "from src.kg.kgFollowups
      import new_thread, maybe_new_thread; t = maybe_new_thread({'thread':
      {'turns': ['x']}}); assert t['chain'] == []"` (pre-change token opens
      without error — spec scenario "Pre-change sealed state opens without
      chain")

- [x] 1.2 Change `advance_thread(thread, query, *, followup: bool)` to
      maintain the chain (append within window on followup, reset on
      break) while keeping `turns`/`turn_count` behavior identical
      (design D2); verify with a new unit test in
      `src/tests/test_unit_kgFollowups.py`: followup appends
      (chain == [q1, q2] capped at `THREAD_WINDOW`), break resets
      (chain == [q3]), invariant `chain[-1] == turns[-1]` holds

## 2. Effective query from the chain

- [x] 2.1 Rewrite `effective_query()` in `src/kg/kgFollowups.py` to concat
      `chain + [new_query]` with the existing sanitizer, "·" join, and
      750-char tail cap (design D3); verify with unit tests: after two
      breaks the followup concats only the last topic's queries (exact
      session shape: q1·q2 chain, q3 and q4 break, q5 followup →
      effective == "q4 · q5"), within-topic two-turn concat preserved,
      >750-char concat tail-truncated (spec scenarios "Follow-up after
      topic breaks stays in its topic", "Multi-turn chain within one
      topic", "Character cap preserved")

- [x] 2.2 Pass the followup decision from the call sites: `_thread_turn`
      (`src/search/apiServer.py:220`, flag = final classification after
      model override) and `_option_turn`
      (`src/search/apiServer.py:282`, flag = `bool(thread.get("turns"))`)
      into `advance_thread`; verify both call sites via existing tests
      `python -m pytest src/tests/test_unit_kgFollowups.py -q` (option and
      intent-pinning paths keep passing)

## 3. Break-path consistency

- [x] 3.1 Verify (and add a test if missing) that all reset paths start
      with an empty chain: user reset (`req_thread.fresh`), forced
      turn-budget break (`THREAD_MAX_TURNS`), rejected/expired state
      token — all route through `new_thread()` (design D4); verify with a
      unit test asserting `chain == []` after each path (spec scenario
      "Forced break and rejected token start empty")

- [x] 3.2 Confirm the option-turn effective query uses the chain
      (`_option_turn` → `effective_query`) so chip picks amend their own
      topic; verify with a unit test: chain [q1] from a prior text turn,
      option turn → effective == "q1 · option topic" and a post-break
      option turn → effective == option topic alone (spec scenario
      "Option turn amends its own topic")

## 4. Integration checks

- [x] 4.1 Reproduce the reported session shape through `/ask` turn
      classification in a test (mocked slot decisions: nachfrage, neues
      Thema, neues Thema, nachfrage) and assert the sealed `q0` equals
      "q4 · q5" — not the all-turns concat; verify
      `python -m pytest src/tests/test_unit_kgFollowups.py -q`

- [x] 4.2 Run the full test suite and confirm no regressions:
      `python -m pytest src/tests -q`

## 5. Documentation

- [x] 5.1 Update `docs/request-thread.md`: mark known issue #3 as
      resolved with the topic-chain semantics (concat covers only the
      current topic chain; window/cap constants unchanged) and refresh the
      thread-state field description (`turns`, `chain`, `turn_count`);
      verify the doc text matches the implemented behavior
