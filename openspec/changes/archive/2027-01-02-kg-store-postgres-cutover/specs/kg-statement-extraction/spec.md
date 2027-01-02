# kg-statement-extraction

## MODIFIED Requirements

### Requirement: SQLite prototype store
The extraction output SHALL be written into the typed kg layer of the
main PostgreSQL database (`kg_pairs`, `kg_statements`, `kg_crosschecks`,
grounding bags as `kg_groundings` records) retaining the per-stage rows
for pairs, documents, tags, authors, request statements and response
statements and the cross-check verdicts — not into a local SQLite file;
the system SHALL be resumable (already-extracted pairs are skipped) and
all extraction scripts SHALL be typed, documented Python with a usage
doc per script.

#### Scenario: Resume after interruption
- **WHEN** extraction is interrupted mid-run and restarted with the same environment
- **THEN** already completed pairs are skipped and previously written rows are not duplicated

#### Scenario: Extraction writes the shared store
- **WHEN** statement extraction records a request/response/grounding statement for a pair
- **THEN** the row is queryable from the `kg_*` tables through the shared database layer immediately after the stage's write, with no intermediate publication step required to make it visible

#### Scenario: Runs without the retired SQLite file
- **WHEN** the extraction stage runs on a deployment where the archived SQLite store no longer exists
- **THEN** the stage completes normally — the store resolves through the PostgreSQL database layer only

### Requirement: Grounding-stage emission and backfill
Statement extraction runs SHALL emit a validated grounding-stage fact
bag per extracted pair (existing per-pair fold) and SHALL materialize
the bag as the pair's `kg_groundings` record in place (registry
vocabulary validation and pair-document anchoring semantics included),
so no separate import step publishes grounding records; the stage SHALL
provide a model-free backfill mode that emits grounding-stage fact bags
for pairs whose statements are already stored but lack a grounding
record, using the same validated fold without re-extraction.

#### Scenario: New extraction run emits grounding facts
- **WHEN** a pair completes the statement stage (request and/or response)
- **THEN** a grounding-stage fact bag folded from the pair's statement fields is stored with the pair and materialized as its `kg_groundings` record carrying model/provider provenance

#### Scenario: Backfill emits grounding facts for statement pairs
- **WHEN** the backfill mode runs over the statement store
- **THEN** every pair with stored request/response statements and no grounding record receives a grounding-stage fact bag folded from the stored statements, and re-runs do not overwrite existing grounding rows
