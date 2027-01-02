# kg-statement-extraction Specification

## Purpose
Extract, per identified request/response pair, German ris-ki topic tags with confidence and qualifiers, the requesting party (author), and concise structured grounding statements for the request and the response — stored in a local SQLite prototype database and quality-checked by a round-trip fact cross-check.

## Requirements

### Requirement: Complete input document list
Each pair (or multi-pair/chain) SHALL carry the full list of its input documents, each with document id and file name — request documents, modification requests and response documents — independent of whether a statement refers to that document.

#### Scenario: Chain with amendments listed
- **WHEN** a chain consists of an original Antrag, one Änderungsantrag and one response file
- **THEN** the pair record lists all three documents with document id and file name

#### Scenario: Attached attachment files
- **WHEN** additional attachment files (Anlagen) belong to the request or response
- **THEN** they appear in the pair's document list with document id and file name as well, marked with their role in the pair

### Requirement: Tag schema classification
The system SHALL maintain a tag table with one description per tag from the ris-ki file-tag schema (https://ris-ki.de/ris/file-tags) and SHALL classify documents against those descriptions, allowing multiple tags per item, each with a numeric confidence and optional qualifier (e.g. Neubau / Sanierung / Erweiterung / Rückbau for construction), and SHALL be conservative (strictness over recall).

#### Scenario: Multi-tag with confidence
- **WHEN** a request document concerns installing a heat pump in a municipal building powered by renewable energy
- **THEN** the document receives tags such as "Energy" and "Building Construction" each with a confidence value, and the construction tag carries the qualifier for initial construction or reconstruction unless the text clearly indicates otherwise

#### Scenario: Uncertain document not tagged
- **WHEN** no tag description matches the document content above the strictness threshold
- **THEN** the document is stored untagged (no low-confidence forced assignment) and counted in the summary output

### Requirement: Author identification
The system SHALL identify the author of request documents, normalizing inconsistent party names and coalition/formations over time (e.g. CDU, SPD, Grüne, Frankfurter Liste variants), and SHALL record the normalization provenance.

#### Scenario: Party variant normalization
- **WHEN** one request's text references "CDU-Fraktion" and another a historical formation whose composition changed over the years
- **THEN** both resolve to their normalized party label with each request's meeting date used to apply the era-appropriate normalization

#### Scenario: Cannot determine author
- **WHEN** the source columns and document text do not indicate an authoring body
- **THEN** the statement stores the author field empty/unknown rather than guessing a party

### Requirement: Request statement set
For each request the system SHALL extract a statement record containing: topic or title, request type, meeting date (date of the meeting where discussed, not file date), document id and file names, author, intended impact or outcome, affected audience, actor responsible for action, precise requested action, start and end date, expected benefit and involved cost — each field stored with source document/chunk reference where available.

#### Scenario: Cost-free information request
- **WHEN** the request contains no cost or schedule information
- **THEN** the corresponding fields are stored empty and no placeholder or invented value is written

#### Scenario: Field traceable to source
- **WHEN** a non-empty statement field such as "involved cost" is extracted
- **THEN** the record stores the document id and chunk index from which the fact was taken

### Requirement: Response statement set
For each response the system SHALL extract: response type (zugestimmt, abgelehnt, vertagt, zur Kenntnis, delayed, …), result, action that will be taken, executing actor, expected cost, start and end date, modifications to the request, and dependencies or constraints (e.g. funding contingent on a third party, Haushaltssperre).

#### Scenario: Conditional approval
- **WHEN** the response approves a project only if a third party grants matching funds
- **THEN** the dependency/constraint field records that condition verbatim-summary with source reference

#### Scenario: Reference date question
- **WHEN** the meeting date of the request is queried
- **THEN** the statement reflects the meeting date at which it was discussed, not the file creation date

### Requirement: Modification chain handling
The system SHALL support pairs with more than two members — one or more modification requests (Änderungsantrag, Ergänzungsantrag) attached to an original request — and keep modification links between the statements.

#### Scenario: Amendment attached
- **WHEN** an Änderungsantrag references the same topic as an original Antrag in the same consultation chain
- **THEN** it is linked to the original request and its statements carry the modification relationship (requests and modifications form a chain; normally one response, but multiple responses are possible if external conditions change, e.g. Haushaltssperre)

#### Scenario: Changed conditions produce a second response
- **WHEN** an original topic receives two responses across meetings because a budget freeze intervened
- **THEN** both response statements remain linked to the same request statement with their respective meeting dates

### Requirement: Round-trip fact cross-check
The system SHALL render sample text from the extracted response statements and check against the source chunks whether the statement set and original text are compatible on facts (style irrelevant), storing a pass/fail verdict per checked pair. The cross-check SHALL run directly after extraction batches so verdicts can drive extraction-prompt adjustments — up to 3 adjustment iterations per mismatch class; residual mismatch classes after 3 iterations SHALL be documented instead of silently dropped.

#### Scenario: Statement contradicts document
- **WHEN** the generated sample text for a response contradicts a fact in the source chunks (e.g. wrong executing body)
- **THEN** the pair's cross-check verdict is stored as failed with a short reason so it can be revisited

#### Scenario: Compatible statement
- **WHEN** the rendered response text is fact-compatible with every source chunk referenced
- **THEN** the pair's cross-check verdict is recorded as passed

#### Scenario: Failure diagnosis via dedicated route
- **WHEN** an inline verdict fails and a dedicated diagnose model route (CCLLM_*) is configured
- **THEN** the failed pair is re-examined with a reason-generating model, the mismatch class and reason stored in the cross-check record, checker-strictness verdicts upgraded, and genuine extraction issues reset for re-extraction with the sharpened prompts (max 3 tuning iterations)

#### Scenario: Prompt adjustment loop
- **WHEN** a cross-check batch shows a recurring mismatch class (e.g. invented costs, English leakage)
- **THEN** the extraction prompt is adjusted and the sample re-extracted and re-checked, at most 3 iterations, with tried changes and residual rates recorded in the tuning report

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

### Requirement: Ollama-only models with configurable endpoint
Model endpoints SHALL be a named registry selectable per run (command line parameter `--endpoint`, default "ollama" as the offline fallback independent of `private.py` endpoint variables): the local ollama instance (http://localhost:11434/v1) plus remote OpenAI-compatible provider endpoints configured like the existing named cloud routes. The extraction language model SHALL be selected through the comparison run (per-model field-fill and cross-check verdicts recorded in the selection report); the production reference is the benchmark-winning baseline nemotron model (`NVIDIA-Nemotron-3-Super-120B-A12B`, DeepInfra) — the QLoRA tuned variants stay development-side in the tuning project, only the baseline integrates. Embeddings (bge-m3:latest) and the decision model (d3:2b) stay unchanged.

#### Scenario: Remote provider extraction run
- **WHEN** the statement extraction runs with the deepinfra endpoint and its configured model
- **THEN** all extraction chat calls go to the DeepInfra OpenAI-compatible endpoint with the configured key, using the existing JSON-constrained prompt contract and field shape

#### Scenario: Default ollama endpoint
- **WHEN** the scripts are run without arguments while src/private.py contains other LLM endpoints
- **THEN** all model calls go to localhost:11434/v1 and no private.py endpoint URL is used

#### Scenario: Model comparison report
- **WHEN** the language model comparison run completes on a sample document set
- **THEN** results report per model on extraction quality so the best-performing model is recorded and used for the production run

#### Scenario: Comparison run covers the remote provider
- **WHEN** the model comparison harness runs including the deepinfra endpoint
- **THEN** the report records the nemotron leg per model (wall/pair, request/response ok, field fill, cross-check verdicts, failed) alongside the other candidate legs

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

### Requirement: Informative sources excluded from statement extraction
Statement extraction SHALL NOT harvest facts from informative documents: pairs whose request paper is an informative template (request type `informationsvorlage` class) SHALL be skipped as extraction sources (their documents typically reach hundreds of pages and carry no authoritative decision facts). Informative documents stay listed in the pair record as add-on documents; already-extracted statement records remain stored (evidence rows are never deleted) and MUST be derivable as non-authoritative so grounding consumers skip them. A later re-classification of a pair away from the informative class makes its pair eligible for a normal (re-)extraction.

#### Scenario: Informative pair not extracted
- **WHEN** the extraction pass reaches a pair whose request paper type is informative
- **THEN** no statement extraction runs for that pair, and the pair's informative documents remain listed with their role

#### Scenario: Legacy informative statements stay derivable as non-authoritative
- **WHEN** statement records from earlier runs exist for informative pairs
- **THEN** they remain in the records unchanged, and the read path can exclude them by pair type without any record rewrite

#### Scenario: Re-classification restores extraction
- **WHEN** a previously informative pair's paper type is corrected to a request class in the source system
- **THEN** the pair re-enters normal extraction on a subsequent run (set-diff semantics)
