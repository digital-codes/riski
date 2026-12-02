# Tasks: phrase-recall-chunk-text

## 1. Body-text phrase recall

- [x] 1.1 Extend `phrase_candidates` in `src/search/pgHybridSearch.py` with the File-table chunk-text arm (`File_chunks.text ILIKE '%escaped phrase%'` via join on `file_sid`, wildcard-escaped, kill-switch-gated): returns `(oparlKey, name, score, phrase, phrase_chunk)` with score fixed at the lexical containment value — verify with unit tests on compiled-SQL/params (statement shape, escaping, extra_where passthrough, kill switch) mirroring `TestPhraseCandidates`
- [x] 1.2 Implement deterministic ordering for phrase-text hits: newest attached-meeting date first (TABLE_DATE_COL), then `oparlKey`; best-chunk = shortest containing chunk, tie → lowest `chunk_index` — verify with unit tests over canned rows
- [x] 1.3 Merge the chunk-text hits with name-column hits per `oparlKey` (best score wins; `phrase_match` label; equal-score name-hit preferred) and thread `phrase_chunk` through `_table_recall`/`hybrid_candidates` into `signals.phrase_chunk` (match metadata, same path as `content_chunk`) — verify with the stubbed-recall wiring tests extended by the chunk case
- [x] 1.4 Live integration test: `"die Anstoß"` recalls File rows whose names lack the phrase but whose chunks contain it (corpus-relative: expected key set computed via the same ILIKE probe; assert all recalled, newest-first ordering, `phrase_match`+`phrase_chunk` provenance, kill-switch parity) — `src/tests/test_integration_quotedPhrase.py` extension

## 2. Index + startup heal

- [x] 2.1 Add `idx_file_chunks_text_trgm` (`GIN gin_trgm_ops` on `File_chunks.text`, `IF NOT EXISTS`) to the pgGen schema step — verify `python src/pgGen.py --schema-only` against the live DB creates/keeps it (integration test asserting the index exists after a schema-only run)
- [x] 2.2 Add the API-startup self-heal (idempotent index creation at the existing heal site in `src/search/apiServer.py`) — verify with a unit/integration check that a missing index is recreated (drop + restart or directly call the heal function; skip when DB unavailable)

## 3. Refine + docs + suite

- [x] 3.1 Ensure the summarizer refine path consumes `phrase_chunk` (query-matched chunk precedence chain: `content_chunk` → `phrase_chunk`) — verify with a unit test on the refine payload selection (chunk index from match metadata)
- [x] 3.2 Update `docs/search-weights.md` phrase section (body-text arm, scoring 1.0, newest-first ordering, chunk provenance, index) + `pgHybridSearch` docstring in the same commit (declared sync rule) — verify statements match implementation
- [x] 3.3 Update the README hybrid-search sentence (phrase recall covers body text) — verify wording matches
- [x] 3.4 Run `python -m pytest src/tests -m unit` (GREEN baseline) and the quoted-phrase integration tests against the live DB — fix fallout in this change
