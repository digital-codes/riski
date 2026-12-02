# Proposal: quoted-phrase-search

## Why

Users cannot search for a fixed multi-word term: `"die Anstoß"` fails hybrid
recall even though the corpus contains names with that literal phrase
(verified: SQL `LIKE '%die Anstoß%'` returns rows). The lexical signal
compares the *whole* query string trigram-wise against the *whole* name
(`similarity()`, `src/search/pgHybridSearch.py:lexical_candidates`), so a
short phrase embedded in a longer name scores far below the threshold; the
vector signals embed the words in context and cannot promise the exact
combination either. The natural user remedy — quoting the phrase — is blocked
by the query sanitizer (change `sanitize-queries-and-initial-response`
rejects `"`/`'` along with HTML/SQL/prompt-injection risk characters), so
there is currently NO way to mark a word combination as a single search term.

## What Changes

- **Quote syntax in queries** — straight double quotes (`"`) are allowed by
  the query sanitizer as phrase delimiters: `"die Anstoß"` marks the two
  words as one search term. Structural rules keep the character safe:
  balanced pairs, no nesting, bounded span, bounded count; single quotes,
  German typographic quotes etc. stay rejected. German 400 messages.
- **Phrase-aware lexical recall** — quoted phrases become *phrase-scoped
  lexical candidates*: the phrase must occur (case-insensitively) in the
  name column, scored as an exact/guaranteed match and fused with the
  existing signals. Non-quoted query parts keep today's whole-string
  trigram behaviour; quoted phrases are exempt from stop-term stripping
  (the user explicitly marked them as terms).
- **Quotes stripped from every downstream surface** — LLM prompts (SystemOne
  decoder, listwise rerank, summarizer, kg calls) and the query used for
  embeddings receive the quote-free form, so the prompt-injection surface is
  unchanged from today. Thread/follow-up state keeps the raw form so the
  phrase survives follow-up concatenation.
- **Provenance** — candidates found via a quoted phrase carry a
  `phrase_match` marker (match metadata + `match` block), and a phrasematched
  File is treated like a lexically-certain File by the rerank override.
- **Docs + UI hint** — sanitizer docs in `API.md`, search-weights doc
  (recall-behaviour sync rule), and a visible hint on the work page
  ("Anführungszeichen für exakte Begriffe").

Alternatives considered (see design.md): `word_similarity` fallback as an
automatic no-syntax fix, substring-guarantee without syntax — both fix the
reported case only implicitly, cannot express intent, and are kept as
implementation detail where they help (phrase scoring), not as syntax.

## Capabilities

### New Capabilities

(none — the behavior extends existing capabilities)

### Modified Capabilities

- `search-api` — sanitation requirement: straight double quotes become
  allowed as phrase delimiters with structural validation; scenarios for
  accepted phrases and rejected malformed quoting.
- `semantic-search` — lexical recall requirement: quoted phrases produce
  phrase-scoped lexical candidates (exact-occurrence scoring, stop-term
  exemption, fusion + provenance + rerank-override integration).

## Impact

- `src/search/apiServer.py` — `validate_user_query` (character class +
  structural phrase rules), prompt-facing query forms.
- `src/search/pgHybridSearch.py` — `lexical_candidates` (+ phrase-scoped
  query path), `_table_recall`/`hybrid_candidates` wiring, provenance;
  `src/search/pgTimeline.py` `search_stage` (highlight terms, quote-free
  embedding input).
- `src/kg/kgFollowups.py` — effective-query concat must preserve quotes.
- Tests: `src/tests/` (sanitizer unit tests, recall integration tests).
- Docs: `API.md` (sanitation section), `docs/search-weights.md` (lexical
  signal behaviour), README (search section), frontend hint (`app/src/`).
