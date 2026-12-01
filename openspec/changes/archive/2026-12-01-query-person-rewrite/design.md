# Design — query-person-rewrite

## Context

The `/ask` pipeline (intent-routing capability) feeds the query into the
decision model and recall; the RAG surfaces answer from masked mirrors.
Person-addressing patterns defeat the privacy design at the boundary.
The rewrite is a pure string transformation at entry; it composes with —
but does not depend on — `pii-person-erasure-mirrors` (which it logically
precedes: retrieval runs on masked mirrors and broadened queries).

## Goals / Non-Goals

- Goals: deterministic, test-only transformation; German singular/plural
  patterns; whitespace tolerance; no raw-query persistence.
- Non-Goals: entity-level NER on the query; blocking queries; rewriting
  body/council answers (only the question is broadened); English queries.

## Decisions

1. **Static pattern registry, not LLM rewriting** — determinism,
   testability, zero latency and no model cost. Alternatives considered:
   LLM-based paraphrase (rejected: non-deterministic, cost, could
   reintroduce names) and blocking person-queries entirely (rejected:
   degrades UX without adding privacy).
2. **Registry as data** (`config/queryRewrites.yaml`): list of
   `{id, pattern (regex source), replacement, grammar: sing|plur}` loaded
   once and compiled to case-insensitive, word-bounded regexes with
   `\s+`-normalized matching; ships with the initial four pattern families
   from the proposal. Adding patterns = config change + scenarios.
3. **Positional matching** — patterns are matched once, in registry order,
   on the whitespace-collapse view; replacements are spliced back so
   original spacing outside matches is preserved.
4. **Wiring point: directly after input sanitation** — the rewrite runs
   immediately after `apiServer.validate_user_query` (the sanitation stage
   from change `sanitize-queries-and-initial-response`), i.e. before any
   other processing: before the decision-model decode, before slot
   resolution, before recall, before query logging. All query entry paths
   are covered: `/ask`, the `/search` fallback, and every query entering
   the sealed follow-up chain (`/followup`) — plus one idempotent second
   pass over thread-combined effective queries (history may carry entries
   formed before the rewrite existed).
5. **Sealed context carries only rewritten queries** — state tokens embed
   `q0 = effective_query` and chain entries; those are rewritten at every
   ingestion point, so no sealed state, session dict or LLM prompt (the
   result summarizer reads `result["query"]`) ever contains the original
   person-phrased question. The original is echoed solely in a
   response-local copy for display (summary title/header).
6. **Logging: pattern id + offsets only** — queries are user input that may
   carry person names; the request-scoped logger keeps the rewrite decision
   ("id=wer@0-3"), never the payload.

## Risks / Trade-offs

- Over-matching: bare "wer" also fires in legitimate non-person contexts
  ("wer hat den Antrag gestellt?" — an institutional question). Accepted by
  design: the broadened phrasing still retrieves the sponsoring body; the
  answer text loses the individual citation by intent.
- Grammar mismatch after rewrite is possible; the replacement phrase list
  is deliberately broad so downstream slots tolerate it.

## Migration Plan

1. Ship registry + pure function with unit tests (pattern families,
   plurals, whitespace, no-cascade).
2. Wire into `/ask` and the search fallback before decode.
3. Verify with the RAG demo: person queries yield institutional answers;
   log file contains only pattern ids.

## Open Questions

- Should the response include a hint that the question was broadened
  (transparency)? Requires product decision.
- Do non-German question patterns (English "who") need mirroring? Not
  currently in scope.
