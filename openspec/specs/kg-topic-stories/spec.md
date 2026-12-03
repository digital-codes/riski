# kg-topic-stories Specification

## Purpose

Lets operators turn a search term into grounded topical stories: the tool
collects matching kg groundings/statements (readonly), finds related
articles in the non-authoritative communal newsletter corpus, and uses the
summary LLM to filter by topical relation, pick analytical views, and write
a factual German story per topical area with source-tracked summaries.

## Requirements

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

### Requirement: LLM topical filtering and grouping
The tool SHALL ask the LLM (temperature 0, registry-identified calls) to
judge each candidate's topical relation to the term and SHALL group the
related candidates per term into topical areas, dropping unrelated
substring hits; multiple groundings referring to the same meeting SHALL be
deduplicated to one candidate per meeting.

#### Scenario: Unrelated substring hits are dropped
- **WHEN** a grounding row matches the term only incidentally and the LLM
  verdicts it as not topically related
- **THEN** the candidate is excluded from stories and counted as filtered

#### Scenario: Related candidates form topical areas
- **WHEN** several related candidates cover distinguishable aspects of the
  term (e.g. planning, construction, operation)
- **THEN** the LLM merges them into at most a small number of topical areas
  (default cap 3 per term), each with a short German label

### Requirement: View selection per topical area
For each topical area the tool SHALL let the LLM choose 2–3 analytical
views (seed palette: cost, ecological impact, social impact, traffic,
budget — the final selection is an educated best guess adjusted to the
topic) and SHALL include the chosen views in the story and metadata.

#### Scenario: Views fitted to the topic
- **WHEN** a topical area is dominated by a construction project
- **THEN** the tool picks views such as cost and environmental impact
  instead of forcing a fixed set, and records the selection in the JSON

### Requirement: Grounded story generation
The tool SHALL generate, per term and topical area, a factual German story
grounded exclusively in the collected grounding facts, statement fields and
newsletter excerpts via the summary LLM (chat-default model; when that
endpoint fails, is rate-limited or returns unusable output, the tool SHALL
retry the same prompt against the OLC fallback model and then the DeepInfra
fallback model before counting the step as failed), covering the
chosen views and explicitly guessing relevant topics, tags, qualifiers and
aspects; the story SHALL distinguish three evidence levels — proposals
(requests/Anträge as made), public arguments (public debate incl.
non-authoritative newsletter coverage), and actually taken decisions
(council resolutions with their meetings/documents) — and SHALL communicate
the provenance of each level inline in the narrative (never presenting a
proposal as a decision, naming kg statements as authoritative and
newsletter material as non-authoritative); it SHALL keep the story within
a length budget of approximately two A4 pages (≈1000 words German text,
≈1300–1500 tokens), enforced by the prompt budget and checked after
generation (an overlong story is trimmed and regenerated once before
writing); the story SHALL mark it as AI-generated, note the
non-authoritative character of newsletter sources, and reference the
meetings and documents actually used.

#### Scenario: Story reflects its evidence only
- **WHEN** a story is generated for a topical area
- **THEN** the markdown contains the narrative, the chosen views, the
  guessed topics/tags/qualifiers/aspects, and an AI-generated + provenance
  disclaimer naming its kg pairs and newsletter files

#### Scenario: Evidence levels stay separated
- **WHEN** the evidence contains a request-stage statement (proposal), a
  newsletter report (public argument) and a response/grounding statement
  carrying the meeting decision
- **THEN** the story presents each level as such with inline provenance
  (proposal ≠ decision; newsletter marked non-authoritative) and says so
  when a proposed action carries no recorded decision

#### Scenario: Story respects the two-page budget
- **WHEN** the generated story exceeds the length budget (measured as token
  equivalent, ~2 A4 pages)
- **THEN** the tool trims and regenerates once against the same evidence; if
  still overlong it writes the shorter accepted version and notes the trim
  in the JSON provenance

#### Scenario: Registry-identified LLM calls
- **WHEN** the tool calls the LLM for filtering, view selection or story
  writing
- **THEN** each call carries a registered `prompt_id` (with source pointer
  in `config/instruction_prompts.json`) and a `call_id` of the form
  `<script>.<function>.<index>`, satisfying strict prompt-registry
  enforcement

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

### Requirement: Defaults, limits and local-only writes
The tool SHALL run with a default term list (`turmbergbahn`,
`wildparkstadion`, `kultur`, `kaiserstrasse`, `staatstheater`, `haushalt`),
SHALL support term override, timespan filters (`--from`/`--to`), a
per-term candidate cap and output-directory override, SHALL access the
database via the readonly role only, and SHALL limit persisted writes to
the story output directory; per-term LLM/step failures SHALL degrade to a
counted skip (`--raw`-style machine run report printed at the end) instead
of aborting the remaining terms.

#### Scenario: Default run covers the seed terms
- **WHEN** the tool is invoked without a term argument
- **THEN** all default terms are processed in order, each producing its own
  outputs and end-of-run counts

#### Scenario: Failed term skips without aborting
- **WHEN** the LLM returns malformed/empty output for one term
- **THEN** the tool retries once, else counts the term as failed, continues
  with the next term, and fails nothing in the database or filesystem
  outside `stories/`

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
