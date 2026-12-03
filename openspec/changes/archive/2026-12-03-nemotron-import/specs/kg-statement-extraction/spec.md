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
