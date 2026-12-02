# Proposal: phrase-recall-chunk-text

## Why

The quoted-phrase feature (change `quoted-phrase-search`) searches name
columns only — but the primary corpus surface for an exact term is body
text. Verified live: `"die Anstoß"` occurs in `File_chunks.text` of 19
files (minutes, Anträge, Stellungnahmen; file names do NOT contain the
phrase), yet `suche "die Anstoß"` surfaces none of them: the content-vector
signal is semantic cosine (distances ~0.5 for protocol chunks, out of the
candidate set), and the phrase path sees `File.name` only. A user quoting an
exact association/project name expects the protocol that discusses it — the
most distinctive documents — to surface.

## What Changes

- **Body-text phrase recall** — quoted spans additionally match
  `File_chunks.text` containment (`ILIKE '%phrase%'`, wildcards escaped):
  files whose STORED TEXT contains the phrase verbatim are recalled and ride
  the lexical slot as strong hits; the best-matching chunk (shortest
  containing chunk) is recorded as provenance and becomes the refiner's
  input for that file.
- **Trigram index** — `pgGen` creates `idx_file_chunks_text_trgm`
  (`gin_trgm_ops` on `File_chunks.text`) so the wildcard ILIKE is
  index-accelerated; idempotent creation also runs at API startup if the
  index is missing (same self-heal pattern as the `contentEmbeddings`
  unique-constraint fix).
- **Ranking**: containment is the guarantee — phrase-text hits normalize at
  lexical score 1.0 (strongest lexical contribution) — so verbatim body
  mentions outrank mediocre vector matches; ties break newest-meeting-date
  first, then oparlKey (consistent with the location-intent truncation).
- **Scope unchanged**: quotes keep their name-column behaviour (Paper/
  AgendaItem/Meeting entity recall unchanged), kill switch
  `RISKI_PHRASE_RECALL=0` covers the new signal too, prompt-facing surfaces
  keep receiving the quote-free form.

Out of scope (separate change if needed): Paper/AgendaItem→File bridging for
entity-only hits.

## Capabilities

### New Capabilities

(none — extends the existing phrase-recall behaviour)

### Modified Capabilities

- `semantic-search` — the quoted-phrase requirement: phrase recall now
  matches body text (`File_chunks.text`) in addition to name columns, with
  chunk provenance and the trgm index as part of the contract.

## Impact

- `src/search/pgHybridSearch.py` — `phrase_candidates` gains the chunk-text
  arm (File table only; best-chunk selection; score/排名 ordering),
  `_table_recall` threading of `phrase_chunk`.
- `src/update/pgGen.py` — the trgm GIN index definition.
- `src/search/apiServer.py` (startup heal) — idempotent index creation.
- Tests: unit (statement shape, best-chunk ordering, kill switch), live
  integration (`"die Anstoß"` must recall the 19 corpus files, corpus-relative).
- Docs: `docs/search-weights.md` (phrase section), module docstring, README
  sentence — same-commit sync rule.
