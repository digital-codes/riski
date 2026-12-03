# kg-jsonb-inspection Specification

## Purpose

Gives operators a manual, low-frequency CLI to grep the raw kg JSONB payloads
(`kg_groundings.facts_json`, `kg_statements.fields_json`) by search term,
equivalent to an `ILIKE '%term%'` query over the text-cast JSONB, with
readable output and read-only database access.

## Requirements

### Requirement: JSONB payload text search
The tool SHALL search each selected table's JSONB payload column
(`kg_groundings.facts_json`, `kg_statements.fields_json`) by casting the
payload to text and matching case-insensitively (`col::text ILIKE '%<term>%'`),
matching any term ANYWHERE in the serialized payload (keys and values alike).

#### Scenario: Term found inside a facts payload
- **WHEN** the operator runs the tool with a term that appears (in any letter
  case) inside a stored `kg_groundings.facts_json` payload
- **THEN** that grounding row is returned with its JSON payload

#### Scenario: Case-insensitive matching
- **WHEN** the operator searches for a term in lower case and a payload
  contains it in upper case (or vice versa)
- **THEN** the row still matches

### Requirement: Table selection
By default the tool SHALL search both tables; the operator SHALL be able to
restrict the search to a single table via a flag (`groundings` or
`statements`).

#### Scenario: Default searches both tables
- **WHEN** the tool runs without a table flag
- **THEN** matches from both `kg_groundings` and `kg_statements` are reported,
  each row labelled with its source table

#### Scenario: Single-table restriction
- **WHEN** the operator passes the table flag for `statements` only
- **THEN** no `kg_groundings` rows are scanned or reported

### Requirement: Result output modes
The tool SHALL present each matching row with its identity columns (source
table, `pair_id`, `file_sid`/`doc_sid`, `stage`, `updated_at`) followed by
the pretty-printed JSON payload, and SHALL offer a `--raw` mode emitting one
JSON object per matching row (one JSON Line each) for piping into tools such
as `jq`.

#### Scenario: Readable default output
- **WHEN** matches exist in default mode
- **THEN** each match is printed as one block with identity columns and
  indented JSON payload

#### Scenario: Raw machine-readable output
- **WHEN** the operator passes `--raw`
- **THEN** each matching row is emitted as a single JSON Line including source
  table, identity columns and the payload object

### Requirement: Output limiting and count-only mode
The tool SHALL cap displayed matches per run (default 50, overridable via a
`--limit` flag), SHALL support a `--count` mode that prints only match totals,
and SHALL print a per-table summary line (rows matched / rows scanned) after
searching.

#### Scenario: Limit caps output but not accounting
- **WHEN** a search matches more rows than the limit
- **THEN** display stops at the limit while the summary still reports the
  full match count and scanned row count

#### Scenario: Count-only run
- **WHEN** the operator passes `--count`
- **THEN** only the match totals (per table) are printed, without row payloads

### Requirement: Read-only access and safety
The tool SHALL connect via the readonly database role, SHALL execute only
SELECT statements, and SHALL not modify any table or schema object.

#### Scenario: No writes on inspection
- **WHEN** the tool performs a search
- **THEN** only SELECT statements are issued over the readonly engine and no
  table contents or schema change

### Requirement: Argument hygiene
The tool SHALL exit non-zero with a usage message when no search term or an
unknown table name is given, SHALL treat all terms as plain substrings (terms
are AND-combined when several are given), and SHALL exit zero with a
"no matches" summary when the search finds nothing.

#### Scenario: Missing term rejected
- **WHEN** the tool is invoked without a search term
- **THEN** it exits non-zero and prints usage

#### Scenario: Unknown table rejected
- **WHEN** the operator passes an unknown table choice
- **THEN** the tool exits non-zero with a message naming the valid choices

#### Scenario: No matches is not an error
- **WHEN** the search term matches no rows
- **THEN** the tool prints a per-table "0 matches" summary and exits zero
