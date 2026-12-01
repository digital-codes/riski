# Request thread (Anfrageverlauf) / follow-up state machinery

> change: `fix-gremium-session-docs-thread` (task 4) — documentation
> deliverable requested as the input for a planned follow-up redesign of
> the context/history logic ("not properly working at the moment" — user,
> 2026-11-25). This file documents the CURRENT behaviour and the issues
> observed; the follow-up change will redesign on top of it.

## Wording (change: fix-gremium-session-docs-thread)

- **Request** — user input (fresh or follow-up); goes into INTENT ROUTING.
- **Search** — the database activity (hybrid recall); follows intent routing.
- **Option selection** — a chip pick transmitted as a structured `option`
  field (`{topic, example?}`), never as typed text: routing treats it as a
  deterministic follow-up (the backend offered the option) via
  `_option_turn` (`src/search/apiServer.py`) — documented rule.

## Components

| Component | File | Role |
|---|---|---|
| Thread turn | `src/search/apiServer.py _thread_turn` | decodes the turn (followup vs new topic), effective query concat, thread bookkeeping |
| Thread classifier | `src/pgIntentRouter.classify_thread_turn` | deictic-marker + intent-model based classification of (followup | new topic | clarification) |
| Thread/turn bookkeeping | `src/kg/kgFollowups.py` | `new_thread`, `advance_thread`, `effective_query`, `THREAD_MAX_TURNS=5` |
| Sealed state token | `src/kg/kgFollowups.seal_state/open_state` | HMAC-style sealed `{q0, thread, top_docs}` blob per `session_id` (`STATE_TOKEN_SECRET`) |
| Chips mode | `apiServer._apply_chips_mode` | weak recall (no hybrid matches or max entity score < `KG_RECALL_FLOOR`) → only chips + hint in payload; card data suppressed |
| Clarification mode | `apiServer._kg_enrich` | short query (≤ 3 words) + multi kg-topic-cluster → `result.clarification.options` (cluster picker chips) + sealed state |
| Followups | `kgFollowups.generate_followups` | 3–5 follow-up questions from the answer summary |
| `/followup` endpoint | `src/search/apiServer.py` | sealed-state follow-up turn: scoped search + summary + fresh follow-ups + fresh token |
| UI | `app/src/components/WorkPage.vue`, `FollowupChips.vue`, `RelatedHintsCard.vue` | body of chip pick / followup pick handlers; `_consumeThreadState` hydrates the state refs |

## Current state machine

```
                    ┌───────────────┐
        new query → │ SEARCH (t+1)  │ track "search": /search | /ask
                    └───┬───────┬───┘
                weak rec│all    │ recall confident
                        ▼       ▼
              ┌────────────┐  ┌──────────────────────────┐
              │ CHIPS MODE │  │ NORMAL MODE              │
              │ chips+hint │  │ thread state sealed (q0, │
              │ only       │  │ top_docs); _kg_enrich:   │
              └────────────┘  │ clarification options on │
                              │ short-fuzzy multi-cluster │
                              └──────────────────────────┘
                        │ user picks chip / followup
                        ▼
              ┌─────────────────────┐
              │ FOLLOWUP (t+k)      │ /followup or amended /search
              │ open_state → answer │ new sealed token
              │ + followups         │
              └─────────────────────┘
        turn_count ≥ 5 → forced_break → new thread (origin="search")
```

## Thread record fields (change: fix-followup-topic-chain)

The sealed state carries the thread record with three per-conversation
fields (`src/kg/kgFollowups.py`):

| Field | Content | Role |
|---|---|---|
| `turns` | last ≤ `THREAD_WINDOW` (3) raw queries | prev-query extraction for classification/routing; turn log |
| `chain` | queries of the CURRENT topic (≤ 3), reset on every break | concat source for `effective_query` / sealed `q0` |
| `turn_count` | total turns in the thread | budget: `≥ THREAD_MAX_TURNS` (5) forces a break |

Chain semantics (`advance_thread(..., followup=)`): a follow-up turn
(nachfrage, deictic fallback, option pick with history) appends to the
chain; a break (fresh topic, user reset, forced turn-budget break,
rejected state token) resets the chain to that query alone. The effective
query for an amending turn is `chain + new query`, "·"-joined, each part
sanitized, tail-truncated to `THREAD_CONCAT_MAX=750` chars. Pre-change
tokens without a `chain` field open with an empty chain (backfill in
`maybe_new_thread`).

## Sequence: query → chips → followup

```mermaid
sequenceDiagram
    participant U as UI (WorkPage)
    participant AX as apiServer
    participant TH as _thread_turn
    participant KG as _kg_enrich
    U->>AX: POST /search {query, thread?}
    AX->>TH: classify_thread_turn(query,...) (kg on only)
    TH-->>AX: {thread, effective_query, classification}
    AX->>AX: search_stage(effective_query)
    alt weak recall (no matches / max entity < floor)
        AX->>AX: _apply_chips_mode → {mode:"chips", chips, hint, state}
    else
        AX->>KG: related_documents + clarification?, seal state
        note over KG: followup questions ONLY for follow-up turns<br/>(concatenated request — fix-followup-deixis<br/>principle: a fresh request cannot have follow-ups)
    end
    AX-->>U: stage1 (oparl docs / chips)
    U->>U: _consumeThreadState(result) + render cards
    U->>AX: POST /followup {question, state, session_id}
    AX->>AX: open_state → scoped search + summary + followups
    AX-->>U: new answer + fresh sealed state
```

**Option turns (change: fix-gremium-session-docs-thread)**: chip picks
travel as structured `option` selections (`_option_turn` in apiServer) —
deterministic follow-ups on the sealed thread, no classification call;
the UI never fabricates text input for a backend-offered option.

**Gremium session requests (same change)**: head-of-chain — the thread
turn is skipped entirely and the response resets the context
(`thread_reset`), the view carries topics + session documents only.

## Observed issues (input for the follow-up redesign)

1. ~~Chip pick flow did not thread~~ — RESOLVED: chip picks travel as `option` selections with deterministic follow-up threading (`_option_turn`). Remaining concern: the text-input follow-up path (`/followup`) still models context as concatenation only. `FollowupChips`' path uses `/followup` with the
   sealed state, two different UXes for similar intents. The user wants one
   "refine/context" sequence.
2. **Double `_consumeThreadState(result)`** in the followup handler
   (`app/src/components/WorkPage.vue` ~L268) — harmless duplication, but a
   code smell; the state vars are also held twice (`threadState`/
   `stateToken` pairs).
3. ~~**`effective_query` concatenation** appends the raw followup text to
   `q0`; multi-turn can produce long frankenstein queries that harm
   recall more than they help (measured? no — flagged for analysis).~~
   RESOLVED (change: `fix-followup-topic-chain`): the effective query is
   built from the thread's **topic chain** — the queries since the last
   thread break, capped at `THREAD_WINDOW=3` entries — not from all
   stored turns. A follow-up therefore amends only its own topic (live
   bug fixed: "wer leitet es" after two topic breaks searched as
   q1·q2·q3·q4·q5; now searches q4·q5). Sealed `q0` carries the same
   chain concat. See "Thread record fields" below.
4. **Clarification vs followups mutual exclusion** is implicit in
   `_kg_enrich` (`short_fuzzy and multi_cluster`) — hard to reason about;
   the classifier treats intents as point scores without a confidence
   floor for the clarification path.
5. **State tokens are ephemeral** (`STATE_TOKEN_SECRET` unset warning —
   every restart invalidates stored thread state, though `open_state`'.
   failure path silently starts a new thread, which flattens the context
   silently).
6. **`threadTurn` reset UX** ("Neues Thema ⟲" visible from turn ≥ 2) does
   not distinguish forced_break (server-side max turns) from a user reset.

## Fix shipped in this change

- `app/src/api.js followup()` used an undefined `base` (ReferenceError on
  first chip pick: "Follow-up fehlgeschlagen (base is not defined)") — now
  routed through the shared `post()` helper.
- **Follow-up never changes the search type** (change
  `followup-keeps-search-type`, user rule 2026-11-26): when the turn amends
  a prior query (`turn.concatenated`), the routed intent is pinned to the
  thread's ORIGIN intent (sealed in the state token, default
  `search_topic`) — route_ask does not re-decode the type, even when the
  follow-up text alone decodes to another intent (live case:
  "sanierung staatstheater" → "wer hat das beschlossen" flipped the flow
  to the gremien intent and offered all bodies; now it stays topic search
  with the concatenated query; facet slot OPTIONS are still offered
  within that search type). A fresh request decodes freely; the chips
  card ("Mögliche Vertiefungen") additionally only renders for follow-up
  turns and never next to a summary with selected files.
- `ask_gremium_recent` scope skips document-less meetings (data artifact:
  OParl meeting rows import before their documents) and interprets German
  month filters with current-year default.


## UI hydration (change: fix-followup-deixis)

The browser app MUST hydrate the thread state after EVERY stage-1 `/ask`
(`_consumeThreadState(result)` in `WorkPage.vue` — threadState/threadSession/
turn count). Without the hydration the next request sends `{fresh:true}` and
the `topic_follow` slot decision never sees the previous query — the
browser-side follow-up silently degrades to a fresh request.
