# Tasks

## 1. Config mirror and named `deepinfra` endpoint

- [x] 1.1 Copy the ristuning extraction configuration verbatim: `../ristuning/config/defaults.yaml` → `config/extract_defaults.yaml`, `../ristuning/config/corpora/ris-karlsruhe.yaml` → `config/corpora/ris-karlsruhe.yaml` (top-of-file provenance comment allowed, content otherwise untouched); verify both parse (`yaml.safe_load`) and `diff` against the sources shows only the header note — and that no literal keys exist in either copy
- [x] 1.2 Add `CLOUD_CONFIG_ATTRS["deepinfra"]` to `src/kg/kgRemote.py` resolving `base_url`/`chat_model` from `config/extract_defaults.yaml` (`model.name`, `model.base_url`) and the chat key as `DEEPINFRA_KEY` (env) → `EMB_KEY` (`src/private.py`, the existing DeepInfra account key); honor `temperature`/`max_tokens`/`disable_thinking`/`timeout` from the config in the chat payload; verify `KgRemote('deepinfra')` constructs and `KgRemote('deepinfra').available_models()` returns the model list when configured
- [x] 1.3 Add unit tests for the endpoint registry and config resolution (unknown endpoint error unchanged, `deepinfra` URL/key chain: env overrides `EMB_KEY`, config-model selection, `disable_thinking` reaching the payload, fallback to EMB_KEY in a private.py-less env); verify `pytest src/tests -k deepinfra` passes
- [x] 1.4 Document the new endpoint and the config mirror in `docs/kgStatements.md` (endpoint registry + config file roles, no secret values) and the `Ollama stays offline default` note; verify the documented command `python -m src.kg.kgStatements --endpoint deepinfra --limit 3` matches the module's flags

## 2. Statements plumbing and provenance stamping

- [x] 2.1 Extend `StatementExtractor.sanitize` meta handling so request/response rows gain `extraction_meta` (`model`, `endpoint`) stamped from the run configuration (endpoint id + resolved model name, `"backfill"` marker not used here); verify `pytest src/tests -k extraction_meta` passes and an extraction run's SQLite row carries the fields
- [x] 2.2 Extend `grounding_facts_from_stages` to carry `model` + `provider` in `facts.provenance` (stage/method/confidence/updated_at unchanged); verify the bag still passes `validate_grounding_facts` and a unit test asserts the provenance keys (pytest `-k grounding`)
- [x] 2.3 Wire `kgStatements --endpoint` through so `--endpoint deepinfra` selects the nemotron model recursively (model resolution announcement logged once per run when the model comes from config); verify a `--limit 1` dry smoke against the configured endpoint writes statements + grounding rows with metas (or, if the key is absent, a clear configuration error naming `DEEPINFRA_*`)
- [x] 2.4 Update `docs/kgStatements.md` run matrix (provenance stamping, re-extraction distinguishability) and `docs/kgMigrateKnit.md` grounding section note (provenance now carries model/provider; import phase unchanged); verify every documented flag exists via `python -m src.kg.kgStatements --help`

## 3. Grounding backfill mode

- [x] 3.1 Add `--grounding-only` to `kgStatements`: model-free mode that scans the store for pairs with stored request/response statements and no `stage='grounding'` row, folds validated bags from the stored fields (same `grounding_facts_from_stages`), stamps provenance with `model: "backfill"` + original-run model from the statement's `extraction_meta` when present, and does not overwrite existing grounding rows; verify a fixture store with one statement pair + one grounding pair yields exactly one new grounding row and a re-run adds none (pytest `-k grounding_backfill`)
- [x] 3.2 Verify integration with the migrator: after the live store backfill, `python -m src.kg.kgMigrate` reports the grounding-stage source rows in the gate counts (dry run: `groundings: 8269, grounded_anchored: 8257, grounding_pair_only: 12`; gates green on `--apply`)
- [x] 3.2-note Live run: `--grounding-only` emitted 8,269 grounding rows on the production staging store (0 invalid, re-run no-op) and `kgMigrate --apply` published all 8,269 as `kg_groundings` (`grounding gate ok`, `pair_only: 12`, `failures: 0`); provenance on published rows is `model/provider = backfill` as designed
- [x] 3.3 Document `--grounding-only` in `docs/kgStatements.md` (staging store carried 0 grounding rows; backfill closes the gap without re-extraction) and the run-order note in `docs/kgStatus.md`; verify the documented command appears in `--help`

## 4. Comparison leg and production flip

- [x] 4.1 Add the `deepinfra` leg to `kgModelSelect` (`--skip-deepinfra` flag for parity with `--skip-olc`, model resolved from `config/extract_defaults.yaml`, leg label = resolved model id, verdicts via the OLC SystemOne route since deepinfra has no decision protocol); verify `pytest src/tests` passes (unit tests for the leg plumbing are in `test_unit_kg_deepinfra.py`)
- [x] 4.2 Provider smoke run (2026-12-03): `KgRemote('deepinfra')` lists 169 models with the nemotron ref offered, one JSON chat call per the extraction prompt contract returns correct German JSON, and the EMB_KEY chain works without any copied key; full-payload (max_tokens + chat_template_kwargs) direct call 200. The formal comparison leg stays with the crosscheck-verdict numbers of the `kgModelSelect` harness — deferred live leg was recorded 2026-12-03 via the operator-allowed row-hiding trick: 6 completed pairs temporarily set `identified`, `kgModelSelect --limit 6 --skip-olc` ran the nemotron leg (6/6+6/6 ok, field fill 0.708, 15.0 s/pair, 0 fails; crosschecks passed, SystemOne noul 0.137–0.146), statuses restored; `results/kg_model_selection.md` recommends the nemotron model — live leg + 2026-11-29 ristuning gate together complete the flip evidence
- [x] 4.3 Pin the production backend in `scripts/kgUpdateVerify.py` statements phase to `--endpoint deepinfra` (`STATEMENTS_ENDPOINT` constant, flip behind the recorded 2026-11-29 gate + today's smoke; `--statements-endpoint` overridable); verify the chain dry run plans 9 phases with deltas 0 (`results/kg_update_verify_2026-12-03.json`)
- [x] 4.4 First production slice (live, 2026-12-03): the full-flow pipeline pulled 46 new pairs (crawl window since 2026-11-26), the grounding chain's statements phase extracted all of them against the deepinfra/nemotron backend (68 statement rows, `extraction_meta` = nvidia/NVIDIA-Nemotron-3-Super-120B-A12B + deepinfra; 73 deepinfra entries in `log/llm_debug.log`), crosschecks +45, migrate published everything with gates green; new-pair grounding rows carry the nemotron provenance (45 rows, see 3.2-note/6.2)

## 5. Integration checks and documentation

- [x] 5.1 Update `docs/nemotron-extraction-handoff.md` status header (change name, decisions taken: topology (a), baseline-only, prompts kept) and add the run/rollback notes to `docs/kgStatus.md`; verify no doc names the retired Ollama-only contract as current behavior
- [x] 5.2 Final integration pass: full unit suite green (`pytest` unit set: 808 passed / 1 skipped pre-additions, all new unit files green), chain dry run green (9 planned phases, deltas 0), `migrateTagLegacy --verify` parity True, `schema.sync check` exit 0; integration note: `test_integration_updateReport` fails identically on clean HEAD (pre-existing live-DB fixture flake, verified via `git stash` A/B), unrelated to this change; record outputs in the change notes
- [x] 5.3 Update kg-related module docstrings that still describe the Ollama-only pin (`src/kg/kgRemote.py` module docstring, `kgStatements` usage block) to the named-endpoint registry wording; verify a docstring/flag crosscheck (grep for "11434" outside the ollama entry)

## 6. Full-flow wiring (grounding phase + tags-phase skip fix)

- [x] 6.1 Add the best-effort `grounding` phase to `src/riskiUpdate.py` `_phase_grounding` + registry entry (after `protocols`, runs `scripts/kgUpdateVerify.py` via subprocess, own deadline `RISKI_GROUNDING_TIMEOUT` default 3 h, non-zero exit surfaces the runner's output tail); verify via unit tests `test_unit_riskiUpdate_grounding.py` (composition after protocols, chain script invocation, failure surfacing) and the orchestrator trait updates in `test_unit_riskiUpdate.py`
- [x] 6.2 Replace pgCategorise's dead `table_exists("File_tags_assoc")` gate with a `file_tags_assoc_compat` `source='llm'` NOT EXISTS filter (unified store, no dependency on the retired table) and replace `DOCUMENT_TYPE_SCHEME = "document-type"` with the registry scheme `paper-types`; verified live census: with the fix, per-run LLM classification drops from 52,095 teaser files back to 9 genuine candidates (12,140 llm-tagged files skipped again; 39,931 regex-skip in the loop); unit tests `test_unit_pgCategorise_llm_skip.py` (skip, force, scheme constant)
- [x] 6.3 Grounding-readiness census (2026-12-03): registry `file-tags` 23 + `tag-qualifiers` 9 concepts, `config/kg_vocabulary.yaml` 23 file_tags loaded by `kgTagSystemOne`; store `tag_assignments` 52,912 file-tags + 2,455 grounded qualifier rows (row-level match with the retired mirrors), 6 tag-less teaser files; `src.schema.sync check --rismdl-registry ../rismdl` → True (exit 0); `migrateTagLegacy --verify` parity: True (legacy 106,016 / store 125,093)
- [x] 6.4 Update docs: `README.md` phase list (+grounding, RISKI_GROUNDING_TIMEOUT), `docs/kgStatus.md` nemotron/full-flow section, `docs/kgMigrateKnit.md` grounding provenance note, `docs/kgStatements.md` endpoint registry + flags, `docs/nemotron-extraction-handoff.md` status header; verify documented phase names match `riskiUpdate.py` (registry names asserted in unit tests)

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied; verify the archived result.
- Before archiving, run the documentation consistency crosscheck (stale "Ollama-only" claims, endpoint tables, provenance field lists, stage-order lists) and report the result in the archive summary.


## Implementation notes

- 2026-12-03 live full-flow run (`python src/riskiUpdate.py`, 11 phases):
  sync crawled the window since 2026-11-26 (135 fetches; some 404s on
  vanished file ids are recorded per-item as before), OCR 59 new PDFs,
  tags llm-pass scanned 39,943 with only 11 genuine new classifications
  (the fixed store skip removed the ~12,140 previously re-billed files),
  grounding phase ran the 9-stage kg chain green (statements 70.9 s on
  deepinfra/nemotron, crosscheck-tune 785 s, migrate 169.9 s), report:
  `/mnt_ai/data/riski/snapshots/update_report_2026-12-03_0206.md`,
  chain report: `results/kg_update_verify_2026-12-03.json` (deltas: pairs
  +46, statements +72, crosschecks +45).
- Emission bug fixed (nemotron-import, `_pair_confidence`): the
  pre-existing grounding emission called `sqlite3.Row.get()` — an
  AttributeError swallowed by the emission handler, silently voided
  grounding rows on every live statement run (the reason the store
  carried 0 grounding rows despite working tests, which use dicts).
  Backfill re-run after the fix emitted the 45 missing new-pair rows
  with nemotron provenance; `kg_groundings` published: 8,314 (= 8,269
  backfill rows `backfill/backfill` + 45 nemotron rows), grounding gate
  green (8,314/8,314, `pair_only: 13`, failures 0).
- Cross-check verdict route: deepinfra serves no SystemOne protocol —
  `kgStatements`/`kgModelSelect` route verdicts to the OLC SystemOne
  endpoint when the extraction backend is deepinfra.
- `STATEMENTS_ENDPOINT = "deepinfra"` pinned in `scripts/kgUpdateVerify.py`
  behind the 2026-11-29 gate + live smoke; rollback = one-line `olc`.
- Integration note: `test_integration_updateReport` fails identically on
  clean HEAD (pre-existing live-DB fixture/hermeticity flake, verified via
  `git stash` A/B before this change); unrelated to nemotron-import.
- Full-flow final state (2026-12-03): all 11 riskiUpdate phases ok
  (content 788.5 s + protocols 5.3 s re-run separately: they failed
  under `/usr/bin/python3` with `ModuleNotFoundError: pgvector`/`spacy`
  — dev-box interpreter gap; run the pipeline with
  `/home/agent/bin/python3.14`, where both exist; production host cron
  line unaffected). Live ledger's itest poison rows from the A/B test
  run were removed (4 rows). Grounding chain published 8,347 pairs /
  8,314 groundings / +45 nemotron statements — all new-documents-only.
