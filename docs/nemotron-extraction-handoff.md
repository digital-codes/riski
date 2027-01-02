# Follow-up hand-off: nemotron statement extraction into riski (next session)

> **STATUS 2026-12-03: implemented by change `nemotron-import`** (archived
> same day). Topology **(a)** — riski calls DeepInfra directly from
> `kgStatements` via the named `deepinfra` endpoint; model/base URL/thinking
> parameters come from the mirrored extraction config
> (`config/extract_defaults.yaml` + `config/corpora/ris-karlsruhe.yaml`),
> the key chain is `DEEPINFRA_KEY` env → `private.EMB_KEY`. Only the
> baseline model integrates; prompts stay the registry pair
> (`kg-statement-request` / `kg-statement-response`); statements/grounding
> carry model+provider provenance; the `--grounding-only` backfill closed
> the 0-rows gap (8,269 backfill + 45 nemotron-extracted new-pair rows =
> 8,314 `kg_groundings`, gated). FIX shipped with the change: the
> emission handler's `sqlite3.Row.get("confidence")` AttributeError had
> silently voided grounding rows on every live statement run —
> `_pair_confidence` handles rows now. The kg chain is wired as the
> `grounding` phase of `riskiUpdate`; `scripts/kgUpdateVerify.py` pins
> `--statements-endpoint deepinfra` (rollback: `olc`). Flip evidence is
> complete: the 2026-11-29 ristuning gate + the live nemotron leg
> (`results/kg_model_selection.md`, 6 hidden pairs, 6/6+6/6 ok).

Context after `kg-tuning-import` (implemented + applied 2026-12-02): the
ris-tuning SQLite store lands in `riski_agentic` through gated phases
(`verify_tag_counts`, `verify_grounding_counts` in `src/kg/kgMigrate.py`),
the `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` mirrors are retired to
schema `tag_retired` (evidence + census queries: `docs/tag_vocabulary.md`),
and grounded per-pair facts materialize as `kg_groundings` records.
Post-2027-01 (change kg-store-postgres-cutover): the kg stages write the
pg kg layer DIRECTLY — the SQLite staging store is retired and consumed
only through the legacy backfill (`kgMigrate --import-sqlite`,
`docs/kgMigrateKnit.md`); rollback anchors stay historical
(`riski_agentic_2026-12-02_2325-pre-kgmirror-retire.dump`).

## Bigger picture (maintainer, 2026-12-02)

Three related projects:

- **riski** (this repo) — the main application with a public frontend.
  Goal: a **stand-alone, self-contained application**; model/tuning
  development continues elsewhere and feeds results in.
- **rismdl** (`/mnt_ai/agent/rismdl`) — develops the generic data model
  meant to digest data from ~8 different RIS deployments; it will be
  migrated INTO riski later. The vocabulary share (`ris` database,
  `src/schema/sync.py`) and the grounding-keys shape mirror are the
  current integration points; writing riski data into rismdl's own
  tables (e.g. its `Grounding` table) is deliberately out of scope. No
  schema migration happens here yet.
- **ristuning** (`/mnt_ai/agent/ristuning`) — the extraction/tuning
  tool: dspy + LLM prompting + NLI cross-checking (`src/extract/`,
  `src/nli.py`, `src/verify.py`), its own SQLite-ish record store
  (`src/store.py`), silver export (`src/silver_export.py`), bench
  harness (`src/bench_models.py`), QLoRA finetuning (`src/train_lora.py`;
  two finetune variants were tested, see `docs/fine-tuning-report.md` /
  `docs/qlora-finetuning.md` there). The **baseline nemotron** model is
  the production reference: benchmark winner 2026-11-25.

## Suggested next change: `integrate-nemotron-extraction`

Replace/augment the current Ollama-only extraction backend with the
baseline nemotron model:

- ristuning reference config: `config/defaults.yaml` key `nemotron` —
  `model_ref: openai/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B`,
  `base_url: https://api.deepinfra.com/v1/openai`, `key_env:
  DEEPINFRA_KEY` (bench result: `docs/pipeline-bench-2026-11-29.md`).
- Only the **baseline** integrates into riski; the two QLoRA variants
  stay development-side in ristuning (self-contained-app principle).

Open decisions for that change (do these first):

1. **Integration topology** — (a) riski calls DeepInfra directly from
   `kgStatements` via the `remote-llm-client` capability, or (b) run the
   ristuning extract pipeline out-of-band and import its records into
   the staging SQLite store (interface: ristuning `store.py` /
   `silver_export.py` vs riski `KgStore`). (b) makes riski re-runnable
   offline once imported; (a) keeps one extraction path but couples
   updates to the remote provider.
2. **Prompts** — ristuning's extraction output contract vs riski's
   `config/instruction_prompts.json` ids (`kg-statement-request` /
   `kg-statement-response`, documented in `docs/prompt-registry.md`);
   keep the JSON-constrained field shape so `grounds`-side consumers
   (stages, flagging, grounding folds in `kgStatements.py`) stay
   untouched.
3. **Spec impact** — `kg-statement-extraction` requirement "Ollama-only
   models with configurable endpoint" must be MODIFIED (remote provider
   via `remote-llm-client`; Ollama stays the offline default/fallback).
   Provenance: model + provider should stamp `facts.provenance` /
   statement metadata so tuning variants remain distinguishable.
4. **Grounding** — new extraction runs should emit the grounding stage
   rows (the fold machinery and the `kg_groundings` import already
   exist; the current staging store carries 0 grounding rows).

Verification gates to reuse: the whole `kgMigrate` chain (tag +
grounding + pair gates, `docs/kgMigrateKnit.md`), `kgModelSelect` bench
harness for the model comparison report, and the prompt registry
(`docs/prompt-registry.md`) for inspectability requirements.

## What NOT to do

- No writes into the `ris` database (rismdl) — the sync/check channel
  remains the only one (`src/schema/sync.py`).
- No rismdl schema migration in riski — that is its own future change.
- Do not fork the staging store schema; `kg-statement-extraction`'s
  SQLite contract (resumable upserts) stays.
