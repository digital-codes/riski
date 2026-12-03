# Delta Spec: kg-topic-stories

## MODIFIED Requirements

### Requirement: Grounding and statement collection per term
For each requested topic argument the tool SHALL split the argument on
whitespace into one or more tokens and expand every token into its
orthographic variants by default (ae↔ä, oe↔ö, ue↔ü, ss↔ß, plus
composed/decomposed Unicode spellings); `kaiserstrasse` MUST also search
`kaiserstraße`. A `kg_groundings` row matches a token when any of the
token's variants matches (`facts_json::text ILIKE '%variant%'`), and
matches the topic only when every token matches; matched pairs SHALL be
joined with their `kg_statements` rows.

#### Scenario: Term collection reports scope
- **WHEN** the tool runs for a topic found in grounding payloads
- **THEN** it collects the matching grounding rows and their statements and
  reports how many pairs/meetings entered the pipeline

#### Scenario: ASCII spelling finds Umlaut rows
- **WHEN** the operator searches `kaiserstrasse` and grounding payloads
  contain the word only as `kaiserstraße`
- **THEN** those rows match anyway and the run report names the contributed
  variant (`kaiserstraße`)

#### Scenario: Umlaut spelling finds ASCII rows
- **WHEN** the operator passes a token containing `ä`, `ö`, `ü` or `ß` and
  payloads spell it in ASCII transcription
- **THEN** the ASCII variant is searched as well and its matches are
  collected

#### Scenario: Multi-token topic intersects grounding matches
- **WHEN** the operator runs a quoted multi-word argument such as
  `"sanierung kaiserstrasse"`
- **THEN** only grounding rows matching every token (each across its own
  variants) are collected, even though each token alone matches many more
  rows

#### Scenario: Pairs reachable via statements only complete the evidence
- **WHEN** a matched grounding pair has statement rows carrying
  meeting dates or document references
- **THEN** those rows may supply the meeting/document summary for a story

### Requirement: Newsletter article collection
The tool SHALL scan a configurable newsletter directory (default
`/mnt_ai/data/ka_data/ka_aktuelles/output/`, overridable) with the
`YYYY-MM-DD/*.md` layout, SHALL treat the location and on-disk format as
changeable (missing directory is a warning, not a crash), and SHALL select
articles within the optional timespan in which every token of the topic
occurs as a case-insensitive substring — one of the token's orthographic
variants per token.

#### Scenario: Articles grouped by publication date
- **WHEN** newsletter files under dated directories contain the topic
- **THEN** the tool collects them with their publication date (directory
  date), relative path and text excerpt

#### Scenario: Multi-token topic selects only combined articles
- **WHEN** a topic has two tokens and an article contains only one of them
- **THEN** the article is not selected, while an article containing both
  tokens is

#### Scenario: Newsletter corpus unavailable
- **WHEN** the configured newsletter directory does not exist
- **THEN** the tool warns, continues with grounding evidence only, and
  marks the newsletter contribution as absent in the outputs

### Requirement: Output artifacts per term and topical area
For every topic and topical area the tool SHALL write a markdown story file
and a JSON summary into the output directory (default `stories/`,
overridable) where the JSON lists the meetings and documents actually used
(pair ids, file sids, meeting dates, source refs, newsletter file paths)
plus the LLM topic labels, views, tags/qualifiers guesses, the topic as
typed with its tokens and per-token match counts, and run metadata (model,
timestamp, counts).

#### Scenario: Story pair written per area
- **WHEN** a topical area passed filtering and story generation
- **THEN** a `<term>-<topic>.md` and `<term>-<topic>.json` pair appears in
  the output directory with matching content

#### Scenario: Summary lists actually used sources
- **WHEN** the JSON summary is written
- **THEN** every kg pair id, file sid and newsletter path that the prompt
  was grounded in is included, with meeting dates

## ADDED Requirements

### Requirement: Focused topic reporting
The tool SHALL report per-token match counts for every topic in the
end-of-run summary, and SHALL record the topic's tokens with their match
counts in the JSON provenance of every story it writes.

#### Scenario: Summary reports token counts
- **WHEN** a run finishes for a multi-token topic
- **THEN** the summary line shows the topic's matched/scanned counts plus a
  match count per token so the operator can see which token narrowed what

#### Scenario: Provenance records tokens
- **WHEN** a story pair is written for a multi-token topic
- **THEN** the JSON provenance lists the topic's tokens and their match
  counts alongside the existing counts
