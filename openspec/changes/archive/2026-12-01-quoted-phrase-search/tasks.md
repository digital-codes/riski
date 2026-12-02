# Tasks: quoted-phrase-search

## 1. Query parser + sanitizer

- [x] 1.1 Create `src/search/queryPhrase.py` with `split_quoted(query)` (bare query, phrases, span positions) implementing the structural rules: ≤ 3 spans, non-empty, non-nested, span ≤ 150 chars, whitespace-normalized phrases; malformed quoting raises a typed `QuotedPhraseError` with the German message — verify with unit tests: `"die Anstoß"`, no quotes, 3 spans, unbalanced, empty `""`, nested, 4 spans, oversized span (`src/tests/test_unit_queryPhrase.py`)
- [x] 1.2 Extend `validate_user_query` in `src/search/apiServer.py` to accept the straight double quote and delegate structural validation to `split_quoted` (mapping failures to 400 German messages); verify `src/tests/test_unit_apiServerSanitize`-style unit tests: quoted query passes, mixed quote forms (`'`, „, “, `) still 400, malformed quoting → 400 with the phrase message, 250-char cap unchanged
- [x] 1.3 Update the sanitizer docs in `API.md` (allowed characters, phrase rules, error messages) and verify the documented examples match the validation behaviour via the tests from 1.2

## 2. Phrase-aware recall

- [x] 2.1 Add `phrase_candidates(conn, phrases, tbl, limit, extra_where, stop_terms_exemption)` to `src/search/pgHybridSearch.py`: `name ILIKE '%<escaped phrase>%'` per table (name column via `TABLE_NAME_COL`), scored by `word_similarity(phrase, lower(name))`, deterministic tie-break on `oparlKey`; kill switch `RISKI_PHRASE_RECALL=0` returns `[]` — verify with unit tests (mocked connector) covering escaping of `%`/`_`, limit, extra_where passthrough and the kill switch
- [x] 2.2 Wire phrase candidates into `_table_recall`/`hybrid_candidates`: parse quoted spans from the raw query, merge phrase candidate keys into the lexical slot (`lex_sim`, with max-vs-lex score), carry `oparlKey → phrase` provenance through to `signals.phrase_match` and the File match block, and include phrase-only Files in the lexical rerank-override population — verify with unit tests that fusion/provenance/override behave exactly like a lexical hit plus `phrase_match`
- [x] 2.3 Verify the spec scenario end-to-end against the live DB with an integration test: query `suche "die Anstoß"` recalls corpus rows containing the phrase (assert corpus-relative, mirroring `test_unit_oparlUpdate` policy), unquoted mixed query keeps whole-string behaviour, and `RISKI_PHRASE_RECALL=0` restores pre-change recall (`src/tests/test_integration_quotedPhrase.py`, skip when DB unavailable)

## 3. Downstream query forms

- [x] 3.1 In `src/search/pgTimeline.py::search_stage`, embed the quote-free bare query (content vector) and bare-stripped query (name-vector input) while passing the raw query into `hybrid_candidates`; verify quote-free embedding inputs with a unit test (fake embedding hook records its argument) and that recall still receives the raw form
- [x] 3.2 Apply `split_quoted` to the SystemOne decoder input, listwise-rerank window query and result-summarizer query inputs (prompt-facing surfaces receive the bare query); verify with unit tests on each surface's prompt/text assembly that no quote character survives
- [x] 3.3 Make `rewrite_user_query` in `src/search/apiServer.py` mask quoted spans before pattern application and re-insert them after; verify with unit tests: `welcher Server "die Anstoß"` rewrites outside the span, span text unchanged, and positions/patterns logged as today (no raw-query logging regression)
- [x] 3.4 Check `src/kg/kgFollowups.py` effective-query concat: confirm raw stored queries (with quotes) flow into the next recall unchanged and the 750-char/3-query caps still apply — verify with a unit test around the concat that a quoted phrase from an earlier turn reaches the follow-up effective query verbatim
- [x] 3.5 Teach `pgTimeline` highlight-term extraction to treat a quoted phrase as one highlight term (bare form, no internal split); verify with the existing highlight unit tests extended by a phrase case

## 4. Frontend + docs + final verification

- [x] 4.1 Add the work-page hint below the search input (`app/src/components/WorkPage.vue`): "Begriffe in \"Anführungszeichen\" werden als exakte Begriffe gesucht" — verify it renders (dev server) and the initialized snapshot/default query flow is untouched (`scripts/capture_initial_response.py` not needed)
- [x] 4.2 Update `docs/search-weights.md` lexical-signal section (phrase path: ILIKE + word_similarity scoring, stop-term exemption, provenance marker, kill switch) per its declared sync rule — verify statements match 2.1/2.2 implementation
- [x] 4.3 Update the README hybrid-search section with one sentence on quoted phrases and the config table row for the kill switch — verify wording matches implementation
- [x] 4.4 Run the relevant suites and verify: `python -m pytest src/tests -m unit` GREEN with the new tests, and no stale sanitation/recall assertions (live-corpus counts corpus-relative) — fix fallout in this change
