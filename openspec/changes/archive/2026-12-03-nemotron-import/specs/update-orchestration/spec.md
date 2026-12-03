# Spec Delta

## ADDED Requirements

### Requirement: Extraction provenance stamping

Every extracted statement row SHALL record the model and endpoint (provider) that produced it inside the stored statement fields (`extraction_meta`), and every emitted grounding-stage fact bag SHALL carry model and provider inside its `provenance` object alongside the existing stage, method, confidence and `updated_at` entries, so tuning variants and providers remain distinguishable across re-extractions.

#### Scenario: Statement rows identify their model
- **WHEN** a pair is extracted by the statement stage via any configured endpoint
- **THEN** the stored request/response statement fields contain the model name and endpoint id of the run that produced them

#### Scenario: Grounding facts identify their model
- **WHEN** a grounding-stage fact bag is emitted from a statement set
- **THEN** its `provenance` object names the extraction model and endpoint in addition to stage, method, confidence and `updated_at`

#### Scenario: Re-extraction with a different backend is distinguishable
- **WHEN** the same pair is re-extracted with a different model or endpoint
- **THEN** the stored provenance reflects the newest extraction run, so records from the two runs are distinguishable

### Requirement: Grounding-stage emission and backfill

Statement extraction runs SHALL emit a validated grounding-stage fact bag per extracted pair (existing per-pair fold), and the stage SHALL provide a backfill mode that emits grounding-stage fact bags for pairs whose statements are already stored but lack a grounding row, using the same validated fold — so pairs extracted before grounding emission existed reach the gated grounding import without re-extraction.

#### Scenario: New extraction run emits grounding facts
- **WHEN** a pair completes the statement stage (request and/or response)
- **THEN** a grounding-stage fact bag folded from the pair's statement fields is stored with the pair

#### Scenario: Backfill emits grounding facts for statement pairs
- **WHEN** the backfill mode runs over the staging store
- **THEN** every pair with stored request/response statements and no grounding row receives a grounding-stage fact bag folded from the stored statements, and re-runs do not overwrite existing grounding rows

## MODIFIED Requirements

### Requirement: One-command update with criticality classes

The system SHALL provide a single entry point that, by default, executes the update pipeline in order: snapshot, sync (incremental crawl + import), enrichment (OCR, summaries, content, teasers, geo references, tags, grounding, pii masks, protocol classification), and report. Each phase SHALL reuse the existing pipeline components and their idempotency guarantees (re-runs never duplicate rows and skip completed work). Phases SHALL declare a criticality class: `critical` (snapshot, sync) and `best-effort` (all enrichment phases). A critical phase failure SHALL stop the run; a best-effort phase failure SHALL be recorded and the remaining phases SHALL still run. The grounding phase SHALL re-use the gated kg chain runner (statement extraction, SystemOne tagging, cross-check tuning, kg migration) instead of re-implementing its stage order, and the tags phase SHALL skip files already carrying an LLM-derived assignment in the unified assignment store.

#### Scenario: Default run executes all phases in order
- **WHEN** the entry point is invoked without phase arguments
- **THEN** snapshot, sync, enrich and report phases run in that order, each starting only after the previous phase has finished (successfully, or — for a best-effort phase — with recorded failures)

#### Scenario: Phase selection
- **WHEN** the entry point is invoked with a phase selection (e.g. only `sync`, or `snapshot` + `sync`)
- **THEN** exactly the selected phases run, in pipeline order, and the report states which phases were skipped

#### Scenario: Best-effort phase failure does not block the pipeline
- **WHEN** an enrichment phase fails (partially or entirely), e.g. the OCR backend is down or the remote extraction provider is unreachable
- **THEN** the failure is recorded with its error details, the remaining phases still run, and the run exits with the partial-success code

#### Scenario: Critical phase failure stops the run
- **WHEN** the sync phase fails
- **THEN** the run stops, the failure is reported, the tracked baseline remains unchanged so the next run re-fetches the same window, and the run exits with the critical-failure code

#### Scenario: Grounding phase runs new pairs only
- **WHEN** the grounding phase runs on a pipeline whose staging store already contains processed pairs from previous runs
- **THEN** only pairs newly identified since the last run are statement-extracted and tagged, the kg migration upserts new rows idempotently, and no already-processed pair is re-billed to the remote provider

#### Scenario: Tags phase skips LLM-tagged files
- **WHEN** the tags phase runs and a file already carries an LLM-derived assignment in the unified assignment store
- **THEN** that file is skipped by the LLM classification pass regardless of the retired legacy mirror tables
