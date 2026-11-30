# Spec Delta

## ADDED Requirements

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
