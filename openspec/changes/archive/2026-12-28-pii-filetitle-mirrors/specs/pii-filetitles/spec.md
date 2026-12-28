# Spec Delta — pii-filetitles

## Purpose

Person-name-safe access to document titles for LLM-facing surfaces:
`File.name` titles may contain people (council members, authors,
consulted persons); a mirror column `name_pii` provides masked titles with
the same length-preservation and guard discipline as the text mirrors,
while retrieval keeps raw titles so name-based search keeps working.

## ADDED Requirements

### Requirement: Masked title mirror
The system SHALL maintain a column `name_pii` on `File` containing the
content of `name` masked through the erasure pipeline of the
`pii-person-erasure` capability (guard chain, NER with context anchors,
LLM recall, given-name vocabulary). The raw `name` column SHALL remain
unmodified, and the mirror SHALL match raw length exactly (1:1).

#### Scenario: Title with a person name
- **WHEN** a file's `name` contains "Gutachten Dr Jopen"
- **THEN** `name_pii` renders the person part as an "X"-run of equal length
  while non-name parts ("Gutachten Dr") stay legible, and
  `LENGTH(name_pii) = LENGTH(name)`

#### Scenario: Raw title untouched
- **WHEN** the title mirror is (re)built
- **THEN** the file's `name` column is byte-identical to its previous value

### Requirement: Title erasure policy (full mask)
Titles are single strings: when a title contains an unresolved name-shaped
candidate after the LLM stage, the whole candidate span SHALL be replaced by
same-length "X" characters rather than dropped or blank-filled — a title
must never become empty or lose its alignment with the raw string, and
citations link by `oparlKey`, not by title text.

#### Scenario: Unresolved candidate in a title
- **WHEN** a title contains a name-shaped token that NER, context anchors,
  LLM recall and the given-name pass all left unresolved
- **THEN** that span is X-filled in `name_pii`, the title keeps its length,
  and the change is recorded in the pass CSV

### Requirement: LLM-facing consumers use masked titles
Result summarization and any other path that feeds `File.name` text into LLM
prompts or model-visible payloads SHALL read `name_pii` when
`pii.use_pii_text` is enabled, falling back to `name` only when the mirror
is NULL. Retrieval surfaces SHALL keep using raw `name`: name-vector
embeddings (`File_name_vecs`) and hybrid search are NOT switched to the
mirror, so searching by a person's name keeps working.

#### Scenario: Summarizer payload masked
- **WHEN** the result summarizer assembles LLM-visible document metadata for
  a file with `use_pii_text = true`
- **THEN** the payload carries `name_pii` content, and citations still
  resolve via `oparlKey`

#### Scenario: Search by person name still works
- **WHEN** a user searches a politician family name in hybrid search
- **THEN** matching uses the raw `name` column/vector as before; the mask
  changes no retrieval behaviour

### Requirement: Title mirror maintenance
The title mirror SHALL be rebuilt in the same backfill phase as the teaser
mirror, unconditionally (never gated by `use_pii_text`), re-derived from
`name` each run with the shared decisions cache; reruns with the cache
present SHALL NOT change the mirror. Filenames (`File.filename`) SHALL NOT
be masked: they are opaque numeric ids and filename stems are the chunk
pipeline's file-matching key.

#### Scenario: Fresh file without mirror
- **WHEN** an update run adds files whose `name_pii` is NULL or empty and
  `name` is non-empty
- **THEN** the backfill builds the mirror for exactly those rows via the
  erasure pipeline
