# Proposal

## Why

The kg statement extraction backend is pinned by spec to local Ollama models, while the ris-tuning bench (`ristuning/docs pipeline-bench-2026-11-29.md`, 100-doc gate 2026-11-29) shows the baseline nemotron model (`NVIDIA-Nemotron-3-Super-120B-A12B` on DeepInfra) is the benchmark winner: highest verification score (0.619), fastest per-document time (5.5 s/doc vs 15.8 s), and the cleanest JSON emission (1% fail rate vs 13%). riski's statement extraction stage (`kgStatements`, cloud OLC today) cannot reach this model, and the staging store meanwhile carries 0 grounding-stage rows, so newly extracted statements cannot flow to the gated `kg_groundings` import. The handoff (`docs/nemotron-extraction-handoff.md`) sequences this as the next change after `kg-tuning-import`, with the QLoRA variants staying development-side in ristuning per the self-contained-app principle.

## What Changes

- Add the baseline nemotron model as a first-class extraction backend: a named `deepinfra` endpoint in the kg model client (OpenAI-compatible chat) resolving model/base-url/temperature/thinking parameters from a verbatim mirror of the ristuning extraction configuration (`config/extract_defaults.yaml` + `config/corpora/ris-karlsruhe.yaml`), usable from `kgStatements` via `--endpoint deepinfra` without touching the JSON-constrained prompt contract; the chat key reuses the existing DeepInfra key in `src/private.py` (`EMB_KEY`, `DEEPINFRA_KEY` env override).
- Mirror the ristuning extraction/grounding configuration into riski (whole `config/defaults.yaml` and the `ris-karlsruhe` corpus config) so the grounding-relevant extraction parameters (outcome vocabulary, monetary-confidence rules, date formats, corpus abbreviations) exist in-repo — without them the grounding extraction cannot run with production parity.
- Stamp extraction provenance: every extracted statement row records model + endpoint (so tuning variants stay distinguishable), and grounding fact bags carry model/provider in their `provenance` object alongside the existing stage/method/confidence fields.
- Add a grounding-stage backfill mode so pairs whose statements exist in the staging store but have no grounding row (all rows today) get validated fact bags emitted without re-extraction.
- Let the model-comparison harness (`kgModelSelect`) bench the `deepinfra` endpoint so the backend flip is recorded with the same report format as previous model selections.
- Wire the detached kg chain into the one-command update flow: `riskiUpdate` gains a best-effort `grounding` phase (after `protocols`) running the gated `kgUpdateVerify.py` chain — so oparl crawl, download, OCR, tagging, statements/grounding, geo additions and migration run in one command, for new documents only at every layer.
- Fix the tags-phase legacy leftover: `pgCategorise`'s dead `File_tags_assoc` existence gate (retired table) is replaced with the store-backed `source='llm'` skip via `file_tags_assoc_compat`, restoring intended new-docs-only behavior of the nightly tags phase.
- Switch the production update chain (`scripts/kgUpdateVerify.py` statements phase) to the nemotron backend after a recorded comparison run; Ollama stays the offline default/fallback, OLC stays the fallback cloud route.
- **BREAKING** (spec-level only, no runtime break): requirement "Ollama-only models with configurable endpoint" is modified — model endpoints are a named registry (ollama offline default, cloud routes including `deepinfra`) instead of Ollama-only.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `kg-statement-extraction`: MODIFY "Ollama-only models with configurable endpoint" → named endpoint registry with remote providers (baseline nemotron via DeepInfra as production reference, Ollama retained as offline default/fallback); ADD "Extraction provenance stamping" (model/provider on statements and grounding facts); ADD "Grounding-stage emission and backfill" (per-pair fact bags on new runs, backfill for statement pairs without grounding rows).
- `update-orchestration`: MODIFY "One-command update with criticality classes" → the enrichment sequence gains a best-effort `grounding` phase (the gated kg chain runner: identify/protocols/abstimmung/statements/tags/authors/tune/migrate) after `protocols`, so grounding reaches the accessed stores via the same one-command flow; tags-phase legacy `File_tags_assoc` gate replaced by the unified-store skip (new-docs-only behavior preserved).

## Impact

- `src/kg/kgRemote.py` — new named endpoint entry + key resolution (no change to chat/JSON paths or retry semantics).
- `src/kg/kgStatements.py` — endpoint/model plumbing for the new backend, `extraction_meta` stamping, `--grounding-only` backfill mode.
- `src/kg/kgModelSelect.py` — comparison leg for the `deepinfra` endpoint.
- `scripts/kgUpdateVerify.py` — statements phase pinned to the nemotron backend after the comparison report.
- `config/extract_defaults.yaml`, `config/corpora/ris-karlsruhe.yaml` — new verbatim mirrors of the ristuning extraction/corpus configuration (secret-free; credentials by env/`private.py` only).
- `src/private.py` — no new attributes: the chat key reuses the existing `EMB_KEY` (DeepInfra account key), with `DEEPINFRA_KEY` env as override; no secrets in repo docs.
- Spec delta on `kg-statement-extraction` only; downstream consumers (crosscheck, flagging, grounding folds, `kgMigrate` phases, `kg-postgres-store` provenance requirement) keep their contracts — the folded field shape and 15-key vocabulary are untouched. ristuning and the `ris` database are not modified.
