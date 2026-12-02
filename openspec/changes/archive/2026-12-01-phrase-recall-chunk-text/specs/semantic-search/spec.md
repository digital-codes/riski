# Spec Delta: semantic-search — quoted-phrase body-text recall

## MODIFIED Requirements

### Requirement: Lexical name recall
Search SHALL produce lexical candidates using trigram similarity over the
indexed `name` columns of Paper, File, AgendaItem, and Meeting (indexes
already created by pgGen), with a configurable similarity threshold and
per-table candidate count. Every lexical candidate SHALL carry its trigram
similarity in the candidate provenance so downstream stages (fusion
weighting, rerank override, output `match` block) can use it. A candidate
whose only signal is a lexical hit SHALL NOT be excluded from the final
`top_files` list solely because its rerank score is below the acceptance
cutoff; such candidates SHALL be ranked by the combined fusion/rerank
score and remain eligible for the summary stage.

Quoted spans in the query SHALL be treated as phrase terms: a quoted
phrase SHALL produce additional phrase-scoped lexical candidates — entities
whose name column contains the phrase (case-insensitively) as a contiguous
substring — whose score SHALL place them at least as high as the ordinary
lexical signal would, so a phrase embedded in a long name is reliably
recalled. Quoted phrases SHALL be exempt from stop-term stripping on both
the query side and the phrase side. Phrase-recalled candidates SHALL carry
the matched phrase in their provenance (`phrase_match`), and a phrase-matched
File SHALL receive the same rerank-override protection as a lexically-certain
File. The un-quoted remainder of the query SHALL keep today's whole-string
trigram behaviour; the embedding queries for the vector signals SHALL use
the quote-free query.

For the File table, phrase recall SHALL additionally match body text: a
File whose stored chunk text (`File_chunks.text`) contains the phrase
(case-insensitively, contiguous) SHALL be recalled as a phrase-text
candidate, scored as a verbatim hit (strongest lexical contribution), with
the best-matching chunk (the shortest containing chunk) recorded in the
provenance (`phrase_chunk`) and used as the refiner's input for that file.
A trigram GIN index on `File_chunks.text` SHALL exist so the containment
match is index-accelerated; among phrase-text candidates, ordering SHALL
prefer the newest attached-meeting date before the `oparlKey` tie-break.

#### Scenario: Exact name fragment is recalled
- **WHEN** a query contains a name fragment (e.g. committee or paper title substring) whose embedding distance is mediocre
- **THEN** the matching entities enter the candidate set via the lexical signal

#### Scenario: Lexical-only File is not rerank-dropped
- **WHEN** a File matches the query with trigram similarity above the lexical threshold but scores below the rerank cutoff
- **THEN** the File stays in `top_files` (ranked by the combined score) and is available to the summary stage

#### Scenario: Lexical similarity in provenance
- **WHEN** a File or entity is recalled via the lexical signal
- **THEN** its `match` provenance includes `lexical_sim` with the similarity value

#### Scenario: Quoted phrase recalls names containing it
- **WHEN** the query is `suche "die Anstoß"` and corpus names contain the
  literal phrase "die Anstoß" embedded in longer titles
- **THEN** those entities are recalled as phrase candidates and rank among
  the leading lexical results

#### Scenario: Phrase match is provenance-visible and rerank-safe
- **WHEN** a File is recalled through a quoted phrase
- **THEN** its match provenance names the phrase (`phrase_match`), and the
  File is not dropped below the rerank cutoff

#### Scenario: Unquoted words keep whole-string behaviour
- **WHEN** the query mixes a quoted phrase and free words, e.g.
  `Bericht "die Anstoß" Vereinsarbeit`
- **THEN** the free words are compared as today (whole-string trigram
  similarity), the quoted phrase is compared as an exact substring term,
  and both contribute to the fused candidate set

#### Scenario: Stop terms do not break the phrase
- **WHEN** a stop term (e.g. the city name) occurs inside a quoted phrase
  or before it (`"Anstoß Karlsruhe"`)
- **THEN** the quoted phrase is compared to names verbatim — stop-term
  stripping does not alter its words — while the unquoted remainder is
  stripped as usual

#### Scenario: Vector signals see the quote-free query
- **WHEN** any query containing quoted spans is embedded for the
  name-vector or content-vector signal
- **THEN** the embedded text contains the phrase words without quote
  characters

#### Scenario: Quoted phrase recalls files whose body text contains it
- **WHEN** the query is `suche "die Anstoß"` and stored document text of
  19 corpus files contains the phrase while their names do not (verified
  corpus state: minutes, Anträge, Stellungnahmen)
- **THEN** those files are recalled as phrase-text candidates, ranked by
  newest meeting date among them, and enter the answer document list with
  `phrase_match` provenance

#### Scenario: Matched chunk becomes the refiner input
- **WHEN** a File is recalled via body-text phrase match
- **THEN** its provenance carries the chunk index of the shortest containing
  chunk (`phrase_chunk`), and a summary refine reads that chunk for the file

#### Scenario: Trigram index supports body-text containment
- **WHEN** `pgGen` runs a schema-only or full import, or the API server
  starts against a database where the index is missing
- **THEN** a trigram GIN index on `File_chunks.text` exists (idempotent
  creation)
