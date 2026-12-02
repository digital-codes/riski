# Proposal: fix-followup-topic-chain

## Why

Follow-up turns concatenate the **entire stored thread history** into the
effective search query instead of only the current topic chain. Live session
(`log/llm_debug.log` 17:52–17:57, 2026-11-30): after topic breaks at turns 3
and 4, the follow-up "wer leitet es" was searched as

```
forum recht warum und wo wird es gebaut · was waren die argumente ·
welche personen sind bei den grünen · was ist das stadtarchive, was kostet
es und welchen nutzen hat es. gibt es gegner? · wer leitet es
```

— a frankenstein query mixing two unrelated topics ("Forum Recht" and
"Stadtarchiv") that harms recall and produces mixed-topic answers. The
follow-up *classification* is correct (the topic_follow slot sees only the
last turn and answered "nachfrage" against the Stadtarchiv query); only the
query construction after classification is wrong. This is known issue #3 in
`docs/request-thread.md`, now confirmed live.

## What Changes

- Fix the mechanical bug in `effective_query()` (`src/kg/kgFollowups.py`):
  the code iterates **all** stored turns, ignoring its documented
  `turns[-3:]` window — after 5 turns the follow-up concats q1·q2·q3·q4·q5.
- Make the concat **topic-aware**: the sealed thread state carries a
  `chain` list. A follow-up turn appends the query to the chain; a thread
  break (new topic, reset, forced break, expired token) resets the chain to
  the current query. The effective query is the chain concat, capped as
  today (750 chars, tail-truncated).
- Chip-pick option turns (`_option_turn`) use the same chain semantics — a
  chip pick amends its own topic, not all prior topics.
- Sealed `q0` ("original query" used for `/followup` grounding and
  weak-recall chips mode) becomes the chain concat instead of the
  all-turns concat.
- Classification input is unchanged (topic_follow slot already receives
  only `turns[-1]` — verified correct in the live log).
- Docs: resolve known issue #3 in `docs/request-thread.md`.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `intent-routing`: the follow-up effective-query scope changes —
  concatenation SHALL cover only the current topic chain (queries since the
  last thread break), not all stored turns. Adds a requirement
  "Effective query follows the topic chain" alongside the existing
  "Topic-follow slot decision (topic_follow)" requirement.

## Impact

- **Code**: `src/kg/kgFollowups.py` (thread record gains `chain`,
  `effective_query` reads the chain), `src/search/apiServer.py`
  (`_thread_turn`, `_option_turn` pass the followup/break decision into
  chain maintenance).
- **Backward compatibility**: sealed tokens from before the change open
  with a missing `chain` field → `maybe_new_thread` defaults it to `[]`
  (same pattern as the existing `turns` backfill); the chain rebuilds from
  the next turn. No API contract change — thread payload, response fields,
  and frontend stay untouched.
- **Tests**: new unit tests for chain reset/append/window/cap semantics;
  existing thread tests in `test_unit_kgFollowups.py` keep passing.
