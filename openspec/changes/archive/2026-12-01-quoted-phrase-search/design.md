# Design: quoted-phrase-search

## Context

The lexical signal compares the whole (stop-term-stripped, lowercased) query
string against whole name columns via pg_trgm `similarity()`
(`src/search/pgHybridSearch.py:lexical_candidates`); there is no mechanism for
"these words belong together". The user-facing remedy (quoting) is blocked by
`validate_user_query` (`src/search/apiServer.py:385`), whose character
allow-list rejects `"` as part of a blanket class of injection-relevant
characters (change `sanitize-queries-and-initial-response`). Verified
manually: `LIKE '%die Anstoß%'` over `File.name` returns rows — the corpus
contains the phrase, only the recall path cannot express it.

All database access is SQLAlchemy-expression-based (bound parameters — no
string interpolation anywhere in the search path); the frontend renders user
text through Vue text interpolation (auto-escaping). The remaining surface
that sees the raw query is LLM prompts.

## Goals / Non-Goals

- Goals: users can mark word combinations as single search terms with
  double quotes; such phrases reliably recall names containing the phrase;
  prompt-injection surface unchanged; quotes survive follow-up threads.
- Non-Goals: full boolean/field query syntax (no AND/OR, no field:term);
  changing the vector signals' semantics; a client-side validator; changing
  intent routing behaviour.

## Decisions

### D1 — Quote syntax in the sanitizer (chosen over syntax-free alternatives)

Allow the straight double quote (`"`, U+0022) only, with structural rules:
balanced pairs, no nesting, non-empty spans, ≤ 3 spans per query, span ≤ 150
chars; the 250-char total cap is unchanged. Single quotes, backticks and
typographic quotes stay rejected (German keyboards produce „ “ with shift or
layout variance, and accepting them multiplies the quoting variants to
validate — one delimiter keeps the rule learnable and the validation
auditable).

Alternatives considered:

- **Automatic `word_similarity()` fallback for multi-word queries** — fixes
  "die Anstoß" without syntax, but it silently changes recall for *every*
  multi-word query and cannot express intent ("exact term" vs "paraphrase"):
  fails the spec requirement that the user controls the grouping.
- **Substring guarantee for the whole query** — only helps when the entire
  query is a phrase; natural-language questions never match as substrings.
- **Other markers (`*`, hyphens)** — the sanitizer deliberately blocks
  wildcards (`*`), and hyphens already occur inside real names
  ("Marie-Alexandra-Straße"): both collide with legitimate input.

Safety of the quote relaxation: (1) DB layer is parameterized; (2) frontend
escaping unaffected; (3) **every LLM-facing surface receives the quote-free
query** (D3), so prompts see exactly today's character set; (4) structural
validation rejects unbalanced/nested/oversized quoting; (5) log discipline
unchanged — the api trace and rewrites keep logging their current forms
(rewrite logs pattern ids + spans only).

### D2 — Phrase candidates as an extension of the lexical signal

One parser, reused everywhere: `split_quoted(query) -> (bare_query,
[str phrases])` in a new small module (`src/search/queryPhrase.py`) — no
regex on quote-free assumptions elsewhere.

In `_table_recall`, quoted phrases produce additional candidate rows per
table via a new `phrase_candidates()` beside `lexical_candidates()`:

- **Match**: `name ILIKE '%<phrase>%'` — exactly the verified manual
  retrieval (special chars `%`/`_` escaped in the phrase). Bounded by the
  existing per-signal limit and `extra_where` filters like the other signals.
- **Score**: `word_similarity(phrase, lower(name))` over the ILIKE matches —
  ranks longer names containing the phrase by how tightly the extent matches;
  the score flows into the existing lexical fusion slot (`lex_sim`), so
  scores-mode weighting, RRF fallback and provenance work unchanged.
- **Provenance**: matched keys additionally map `oparlKey → phrase`
  (`phrase_match` in `signals`/match block).
- **Rerank/override**: phrase-matched Files carry lexical provenance and are
  included in the lexical override set, so they cannot be rerank-dropped —
  a guaranteed phrase occurrence is at least as certain as a lexical hit.

Stop-term exemption falls out of D3's split: stop terms are stripped from the
*bare* query only; phrases are compared verbatim.

Kill switch: `RISKI_PHRASE_RECALL=0` skips `phrase_candidates()` (mirrors
`RISKI_CHUNK_RECALL`), quotes then degrade to plain text.

### D3 — Three query forms: raw, bare, stripped

| Form | Definition | Used by |
|---|---|---|
| raw | user input as validated (quotes kept) | sanitizer, thread state / follow-up concat (`kgFollowups`), effective-query chain, result echo |
| bare | quotes removed, spans preserved inline, whitespace normalized | LLM prompts (SystemOne decode, listwise rerank, summarizer, kg), timeline highlight terms, query echoes into answers |
| bare-stripped | bare + stop-term stripping (today's stripping applied to bare) | name-vector stripped embedding, lexical compare of the unquoted remainder |

Embedding inputs (content + name vectors) use bare/bare-stripped — spec
scenario "vector signals see the quote-free query". `rewrite_user_query`
(person→institution patterns) runs on the raw query with quoted spans masked
out and re-inserted, so rewrites can never splice into a phrase. `search_stage`
embeds bare/stripped forms; recall receives raw (the parser splits inside
`hybrid_candidates`).

Follow-up chains: stored thread queries stay raw, so a phrase from an
earlier turn survives the ≤ 3-query concat into the next recall unchanged;
memory/token caps unchanged.

### D4 — Frontend hint

One static hint line near the search input on the work page ("Begriffe in
\"Anführungszeichen\" werden als exakte Begriffe gesucht") — no client-side
validation (server messages remain the single source; initialised snapshot
contract untouched).

## Risks / Trade-offs

- **ILIKE '%…%' has no index support for word-position matches** → trgm GIN
  indexes (`idx_*_name_trgm`) do accelerate trigram-wildcard matching; corpus
  sizes are small, recall is bounded per-signal and per-table, and the task
  already degrades gracefully (`_run_all` catches per-task failures).
  Verified by the integration tests against the live DB; `RISKI_TIMING=1`
  can compare per-signal timings.
- **Phrase scoring semantics differ from trigram `similarity()`** (1.0 =
  contains, word_similarity shapes the rest) — documented in
  `docs/search-weights.md` (whose sync rule covers lexical-recall behaviour
  changes this change declares).
- **Unbalanced quotes from users** get a specific German 400 message instead
  of silently searching for literal quotes — extra validation branch in
  `validate_user_query`; existing sanitation unit tests extend, none break.
- **Rare corpora where the phrase is common boilerplate** — phrase recall is
  fused, not exclusive: other signals and top_k still shape the final list.
- **Thread concat grows with quotes** — existing 750-char/3-query caps
  bound the effective query; long phrases naturally cost characters.

## Migration Plan

Additive, no schema/dependency changes: add quote handling to the sanitizer,
new parser + `phrase_candidates` in recall, form threading in
`search_stage`/rewrites, hint in the frontend, docs. Deploy is a restart of
the API process (no data migration, no re-embedding). Rollback: env
`RISKI_PHRASE_RECALL=0` (recall-side no-op) or redeploy the previous image
(queries with quotes return today's 400 again — harmless).

## Open Questions

None — sanitizer rules, scoring and surface handling are decided above;
per-table tuning (candidate limit for the phrase signal) is a task-level
measurement, not a design unknown.
