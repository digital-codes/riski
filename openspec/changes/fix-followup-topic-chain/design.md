# Design: fix-followup-topic-chain

## Context

The thread record (`src/kg/kgFollowups.py`, sealed into the AES-GCM state
token) stores `turns` — the last up-to-4 raw queries (`advance_thread`
slices `[-THREAD_WINDOW:]` **before** appending). `effective_query()`
concatenates **all** of them plus the new query (the documented
`turns[-3:]` slice is missing in code), so a follow-up at turn N searches
q1·q2·q3·q4·N. Topic breaks are classified per turn (`topic_follow` slot,
deictic lexicon) but that decision is discarded after the turn — nothing
records where the current topic started. Consumers:

- `_thread_turn` (apiServer.py:218) — text follow-up turns
- `_option_turn` (apiServer.py:279) — chip-pick option turns
- sealed `q0` = `turn["effective_query"]` (`_apply_thread_to_result`,
  `_apply_chips_mode`) — "original query" for `/followup` grounding and
  weak-recall chips mode

## Goals / Non-Goals

**Goals:**

- Follow-up searches cover only the current topic chain (queries since the
  last break), fixing the mixed-topic frankenstein query.
- Fix the mechanical window bug (docstring vs. code mismatch).
- Backward-compatible with pre-change sealed tokens (missing `chain`
  defaults to `[]`, like the existing `turns` backfill in
  `maybe_new_thread`).
- No API contract change: thread payload, response fields, frontend
  untouched.

**Non-Goals:**

- No change to follow-up *classification* (slot prompt already receives
  only `turns[-1]`; verified correct in the live log).
- No redesign of the `/followup` endpoint (already searches the raw
  question, no concat) — it only benefits from a cleaner `q0`.
- No re-evaluation of `THREAD_MAX_TURNS` (5-turn budget) or the 750-char
  concat cap — both stay.

## Decisions

**D1 — Add a `chain` field to the thread record; `turns` stays.**

```python
new_thread:      {..., "turns": [], "chain": [], ...}
maybe_new_thread: thread.setdefault("chain", [])   # pre-change tokens
```

The chain is the concat source; `turns` keeps its existing roles (prev-turn
extraction in `/ask` at lines 823-836/885-899, turn budget, debugging).
`chain[-1] == turns[-1]` at all times, but keeping both avoids touching
every `turns` consumer. Alternative considered: replace `turns` with
`chain` entirely — smaller state, but it would force concurrent edits in
`/ask` prev-query extraction and the forced-break logic for no behavioral
gain. Rejected for blast-radius reasons.

**D2 — Chain maintenance lives in `advance_thread`, driven by a `followup`
flag.**

```python
def advance_thread(thread, query, *, followup: bool) -> dict:
    if followup:
        thread["chain"] = ((thread.get("chain") or []) + [query])[-THREAD_WINDOW:]
    else:
        thread["chain"] = [query]
    thread["turns"] = (thread.get("turns") or [])[-THREAD_WINDOW:] + [query]
    thread["turn_count"] += 1
```

`_thread_turn` already computes `followup` (classification + model
override) and `_option_turn` treats option picks as followups by
construction — both pass the flag. Alternative considered: reset the chain
in `_thread_turn` before calling `advance_thread` — spreads chain logic
over two call sites; rejected. `advance_thread` gains a required keyword
param (call sites are internal only: `_thread_turn`, `_option_turn`, and
`/followup`-adjacent tests).

**D3 — `effective_query` reads the chain, not `turns`.**

```python
def effective_query(thread, new_query) -> str:
    parts = [validate_user_query(t) for t in (thread.get("chain") or [])]
    parts.append(validate_user_query(new_query))
    concat = " · ".join(p for p in parts if p)
    return concat[-THREAD_CONCAT_MAX:] if len(concat) > THREAD_CONCAT_MAX else concat
```

The `[-THREAD_WINDOW:]` cap in D2 bounds the chain at 3 within-topic
queries; `THREAD_CONCAT_MAX` (750, tail-truncated) stays as the hard
safety cap. This simultaneously fixes the window bug (the `turns[-3:]`
docstring lie disappears — the function no longer reads `turns` at all).
Alternative considered: honor `turns[-3:]` only (one-line fix) — still
concatenates across topic breaks; rejected as insufficient.

**D4 — Break semantics cover all reset paths.** Fresh topic
(`neues Thema`), user reset (`req_thread.fresh`), forced turn-budget break
(`THREAD_MAX_TURNS` → `new_thread()`), and rejected/expired state token
(exception path → `new_thread()`) all produce an empty chain, because each
path creates a fresh thread record or resets the chain via the `followup`
flag. No special-casing needed — this is why the chain lives inside the
thread record.

**D5 — Classification input stays `turns[-1]`.** The slot prompt
(`topic-follow-slot-question`) receives only the last raw query. The chain
does not feed back into classification — a follow-up decision about "wer
leitet es" must be made against q4, not against a chain concat that would
re-introduce the frankenstein problem one level up.

## Risks / Trade-offs

- [Slightly redundant state (`turns` + `chain`, always sharing the last
  element)] → Acceptable; documented invariant `chain[-1] == turns[-1]`,
  unit-tested.
- [Follow-ups that *implicitly* span a mis-classified break lose context]
  → Same risk as today's classification; the chain cannot be more wrong
  than the break decision it follows. If the slot says "neues Thema" but
  the user meant a follow-up, recall degrades for that turn only — and the
  user can reset/re-ask. Not worsened by this change.
- [Pre-change sealed tokens rebuild the chain from the next turn] → One
  turn of reduced context right after deploy; no error (D1 backfill).
- [Two `advance_thread` call sites must pass the flag] → Explicit keyword
  argument (no default) makes the compiler/runtime flag every call site;
  tests cover both.

## Migration Plan

1. Land code + tests (thread record is versionless JSON inside the sealed
   token — no schema migration).
2. Deploy: old tokens open with `chain=[]` (backfill), new tokens carry
   the chain. No rollback concern: a revert simply stops reading `chain`
   (the extra field is ignored by old code paths).
3. Update `docs/request-thread.md` (resolve known issue #3) in the same
   change.

## Open Questions

None — window size stays `THREAD_WINDOW = 3` (within-topic), cap stays
`THREAD_CONCAT_MAX = 750`, both were already shipped constants.
