# result-summarizer Specification

## Purpose

Produces the German summary rendered by the web app's SummaryCard: a
separate step (`src/pgResultSummarizer.py`) consuming a search result and
adding `result["summary"]`. The summary is QUERY-GUIDED — it condenses
ALL fetched document teasers with respect to the search question, states
the question, and degrades gracefully when no chat model is configured.

Invoked via `search_and_summarize` (wrapper) and the API's `POST
/summarize` (async step after `/search`).

## Requirements

### Requirement: Query-guided summarization
The result summarizer SHALL include the search query in the LLM prompt and
SHALL instruct the model to condense the document texts with respect to
that question (in German). A summary generated without using the query
SHALL be considered non-conforming.

#### Scenario: Prompt carries the query
- **WHEN** the summarizer runs on a search result with `query = "…"`
- **THEN** the assembled LLM prompt contains that query text and the
  instruction to summarize in view of the question

#### Scenario: Generic summary rejected
- **WHEN** the chat client is stubbed
- **THEN** the summarizer still passes the query-bearing prompt; the
  summary content returned by the model is stored verbatim under
  `result["summary"]`

### Requirement: Full answer-set coverage
The summarizer SHALL build its context from ALL files listed in
`result["top_files"]` — it SHALL NOT truncate the context to a fixed
subset (e.g. the first 5). The set comprises the relevance-ordered search
hits (limited by `top_k`) plus the agenda-item sibling documents appended
by the pipeline (change: agenda-answer-expansion); appended documents
carry their agenda-item provenance and are numbered continuously with the
search hits.

#### Scenario: All fetched files are included
- **WHEN** a search result contains 10 top files
- **THEN** the assembled prompt contains context from all 10 files

#### Scenario: Sibling documents are included
- **WHEN** the pipeline has appended agenda-item sibling documents to
  `top_files` (beyond `top_k`)
- **THEN** the assembled prompt contains context from the appended
  documents as well, and the document list numbers them continuously with
  the search hits

#### Scenario: Files without text are marked
- **WHEN** a file has neither teaser nor content
- **THEN** the prompt notes its absence (e.g. "Not available") but the
  file still counts as included

### Requirement: Teaser-layer context
The teaser-layer context SHALL carry each document's date: the snippet
header is `Datei N (TT.MM.JJJJ): <name> (…)` when the file has a date
(missing dates just omit the bracket). The context SHALL be presented in
CHRONOLOGICAL order (oldest first), with the file numbers (Datei N)
preserved from the user's relevance-ordered list so references keep
matching the rendered document list. The teaser prompt SHALL state the
order and the temporal-weighing rule.

#### Scenario: Date in the snippet header
- **WHEN** the teaser context is built for a file with a date
- **THEN** the header carries the date in TT.MM.JJJJ form

#### Scenario: Chronological order with stable numbering
- **WHEN** the summarizer context is assembled for 5 files with mixed
  dates
- **THEN** the context is ordered oldest first while each document keeps
  its user-visible Datei number

### Requirement: Refinement context chronology
The full-content refinement context SHALL carry the same per-document
date headers and chronological order. The refine prompt SHALL replace the
"nach Relevanz sortiert" statement with the chronological order and the
temporal-weighing instruction (the summary reflects the CURRENT valid
state: a newer document supersedes an older one; a refinement contradicting
a 3-year-old file in favour of the old one is a summarization error).

#### Scenario: Refine prompt carries chronology

- **WHEN** the refinement pass builds its context
- **THEN** the prompt states the chronological order and instructs the
  model to weigh temporal recency (no "3-years-later refinement" of an
  outdated decision as the current state)

### Requirement: Graceful degradation
The summarizer SHALL skip summarization (leaving `result["summary"]`
absent) when there are no top files, no chat model is configured, or the
chat client returns its offline dummy response.

#### Scenario: No model configured
- **WHEN** the chat base URL or model is missing
- **THEN** the result is returned unchanged and no error is raised

### Requirement: Provenance footer
The summary SHALL end with the provenance footer. When a per-file list is
present it SHALL be rendered between the summary body and the footer.

#### Scenario: Footer follows the file list
- **WHEN** a summary with a file list is produced
- **THEN** the file list appears above the footer and the footer content
  (model, endpoint, tokens, impact) is unchanged

### Requirement: Relevance filtering with refusal note
The summarizer prompt SHALL instruct the model to evaluate whether each
provided document actually relates to the question, to base the summary
only on the related documents, and to append a trailing note listing the
refused documents (or stating that all were used).

#### Scenario: Off-topic documents from a wide search
- **WHEN** the search returns documents unrelated to the question
- **THEN** the prompt instructs the model to exclude them from the
  summary and to list their titles under a "Nicht berücksichtigte
  Dokumente" note at the end

#### Scenario: All documents relevant
- **WHEN** every document contributes to the question
- **THEN** the note states that all documents were considered

### Requirement: PII-free context and summaries (person names)

Generated summaries SHALL NOT contain person names (PII). Enforcement is
ARCHITECTURAL — prompt instructions alone are no valid control, because the
model copies names it can see. The guard operates in two layers: person
names in the document context entering the prompt are replaced by
per-request-consistent pseudonyms (`[PERSON_1]`, `[PERSON_2]`, …) BEFORE
generation (deterministic, vocabulary-based detector over the decrypted
`"Person_meta"` display names — capability `person-privacy`; cached;
word boundaries), and the produced summary runs the same
detector AFTER generation, with surviving occurrences redacted
deterministically (`[PERSON_n]` / "(Name entfernt)", bare member-name lists
collapse to the marker) — no repair-LLM dependency. System prompts instruct
positively (reference persons only via pseudonyms and file/fraction
references). The displayed/stored summary is therefore never rendered with
an unredacted person name, regardless of model compliance.

#### Scenario: Names scrubbed before generation
- **WHEN** a document teaser/source chunk containing person names enters
  the summarization prompt
- **THEN** the names appear in the prompt as pseudonyms `[PERSON_n]`
  (consistent per request), never as real names

#### Scenario: Model enumerates despite scrubbing
- **WHEN** the model produces a name enumeration anyway (e.g. it
  hallucinates around membership questions)
- **THEN** the output verification finds surviving names and the stored
  summary is deterministically redacted before it renders

#### Scenario: Clean summaries pass through untouched
- **WHEN** the produced summary contains no person-name matches
- **THEN** the summary is stored as generated

#### Scenario: Public mirrors-only mode (no reveal key)
- **WHEN** the guard cannot load the decrypted name vocabulary because the
  serving process has NO reveal key configured (public website deployment;
  no keys needed since the RO role cannot reach `Person_meta` and the
  masked mirrors carry no names)
- **THEN** the guard logs the mode at INFO and stays disabled for that
  process (prompt context comes from the always-public `*_pii` masked
  mirrors); this is a supported configuration, not a failure

#### Scenario: Keyless process with masked mirrors disabled reports loudly
- **WHEN** the decrypted vocabulary is unavailable AND `pii.use_pii_text`
  is disabled on the same process
- **THEN** the combination is reported LOUDLY (raw columns with person
  names would reach prompts with neither control active)


### Requirement: PII guard exempts street and district names

Occurrences of a detected person name SHALL be exempt from context
scrubbing and output redaction when the occurrence is part of an actual
street or district name compound (per `Street`/`District` vocabulary,
normalized comparison: case, ß/ss, hyphens/spaces, typical street suffixes
such as -straße/-weg/-platz). The exemption SHALL apply per occurrence and
only to the compound: the same person token appearing as a bare person
mention elsewhere SHALL still be redacted. If the geo vocabulary is
unavailable, the guard SHALL keep full redaction (privacy over geo answers;
fail-closed). Person names without a street/district compound SHALL never
be unmasked by this exemption.

#### Scenario: Hyphenated street compound survives
- **WHEN** a summary or prompt context contains "Marie-Alexandra-Straße"
  and a person in the vocabulary matches a compound component
  (e.g. "Alexandra")
- **THEN** the compound stays fully visible (not "[xxx]straße") in scrubbed
  context and output

#### Scenario: Simple street compound survives
- **WHEN** a summary contains "Karolinenstraße"
- **THEN** the compound is not redacted, because it matches a `Street`
  entry (or is covered by the suffix rules)

#### Scenario: Bare person mention is still redacted
- **WHEN** the same text mentions the person directly outside any
  street/district compound (e.g. "Karoline sprach gegen den Beschluss")
- **THEN** that occurrence is pseudonymized/redacted as before

#### Scenario: Geo vocabulary unavailable keeps privacy
- **WHEN** the `Street`/`District` vocabulary cannot be loaded
- **THEN** no exemption is applied and the guard behaves exactly as before
  (fail-closed)


### Requirement: Masked context source when use_pii_text is enabled
When `pii.use_pii_text` is enabled, the summarizer SHALL source its context
per layer from the masked mirrors: the teaser layer reads `File.teaser_pii`,
the full-content chunk layer reads `File_chunks.text_pii` (whole-document
assembly inherits the switch as it is built from chunk rows). A `NULL` mirror
SHALL fall back to the raw column. When disabled, raw columns are read
exactly as before. Scrub/redact layers stay active in both modes.

#### Scenario: Teaser mode reads the masked teaser
- **WHEN** `use_pii_text` is `true` and a file has a non-NULL `teaser_pii`
- **THEN** the teaser-layer context for that file is built from `teaser_pii`,
  never from `teaser`

#### Scenario: Full mode reads masked chunk text
- **WHEN** `use_pii_text` is `true` and the requested chunk rows have
  non-NULL `text_pii`
- **THEN** the matched-chunk context and the whole-document context are built
  from `text_pii` and contain no unmasked person names

#### Scenario: Fallback for unbackfilled rows
- **WHEN** `use_pii_text` is `true` but a row's masked mirror is `NULL`
- **THEN** the summarizer uses the raw column value for that row instead of
  failing or sending empty context

#### Scenario: Flag off preserves raw behavior
- **WHEN** `use_pii_text` is `false`
- **THEN** the context is assembled from the raw `teaser`/`text` columns and
  the request path behaves as before this change

### Requirement: Offset-aware whole-document assembly
Whole-document context assembly SHALL concatenate the file's chunks in
`char_start` order respecting their recorded `char_start`/`char_end` offsets;
text already covered by an earlier chunk's offset range SHALL NOT be repeated
when a later chunk overlaps it. This applies regardless of the
`use_pii_text` setting; the offset arithmetic remains valid on masked mirrors
because masking preserves text length.

#### Scenario: Overlapping chunks are not duplicated
- **WHEN** a file's chunks carry overlapping `char_start`/`char_end` ranges
- **THEN** the assembled document context contains the overlapping text
  segment exactly once

#### Scenario: Contiguous chunks assemble to the full text
- **WHEN** a file's chunks cover the document without gaps or overlaps
- **THEN** the assembled context equals the document text in chunk order

#### Scenario: Assembly over masked mirrors
- **WHEN** `use_pii_text` is `true` and the chunks are stitched
- **THEN** the stitching uses the same `char_start`/`char_end` offsets against
  `text_pii` without misalignment

### Requirement: Protocol-aware result-only summarization
When the summarization context contains protocol files
(`File.isProtocoll = true`), the summarizer SHALL use a dedicated
protocol prompt for those files' context section. For
`protocolResultScope = MultiResult` or `Unklar` it SHALL be declarative
(multiplicity indicator, document reference). Files with
`isProtocoll` NULL or `false` SHALL keep the existing behaviour.

#### Scenario: Structured result is stated verbatim
- **WHEN** a protocol file with `protocolResult = "Zugestimmt zu
  geändertem Beschlusstext"`, `SingleResult` is in the context
- **THEN** the summary repeats that result wording and does not include
  statement content from the protocol

#### Scenario: Result extraction from document text
- **WHEN** a single-topic protocol file has no structured
  `protocolResult`
- **THEN** the summary contains only the extracted Abstimmungsergebnis
  line found in the (masked) document text — e.g. "Abstimmungsergebnis:
  Einstimmige Zustimmung (43 Ja)" — and no statement content

#### Scenario: Multi-topic protocol stays declarative
- **WHEN** a protocol file with `protocolResultScope = MultiResult` is in
  the context
- **THEN** the summary indicates that the file covers several agenda
  items' results and references the document, without summarizing any
  statement

#### Scenario: No result available
- **WHEN** the protocol file neither carries a structured result nor an
  extractable decision statement
- **THEN** the context contribution reduces to the fixed document-
  reference wording

#### Scenario: Non-protocol behaviour unchanged
- **WHEN** a summarization run contains only `isProtocoll` NULL/false
  files
- **THEN** the summarizer behaves exactly as specified by the existing
  requirements of this capability
