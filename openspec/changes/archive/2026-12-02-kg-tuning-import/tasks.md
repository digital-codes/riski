# Tasks

## 1. Tag import phase formalization

- [x] 1.1 Add dry-run counts for the tag phase in `src/kg/kgMigrate.main`/`run_apply`: planned tag writes per source table (`file_tags`, `doc_qualifiers`) and resolution misses reported without writing; verify `python -m src.kg.kgMigrate` dry-run output shows tag-phase planned counts and no store row changes
- [x] 1.2 Add the tag verification gate: stable-key-deduped SQLite source counts vs published unified-store `Tag`/qualifier rows for the file-tags scheme, with rejected pair attempts counted separately; gate failure means the run must not report success; verify with a fixture-store test that a seeded deficit fails the gate and a clean run passes
- [x] 1.3 Prove import idempotency: apply the tag phase twice over the same staging store in the fixture environment; verify no duplicate assignment rows exist on the stable key and the gate reports issuer/store counts without counting re-writes as new rows (spec scenario: Tag import re-run does not duplicate)
- [x] 1.4 Unit tests for the tag phase in `src/tests/` (dry-run counts, gate pass/fail, reject counting); verify `pytest src/tests -k tag` passes

## 2. Mirror retirement (code side)

- [x] 2.1 Remove the `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` mirror upserts from `kgMigrate.import_tags` (keep the unified-store write path and `kg_file_meta`); verify grep shows no remaining INSERT/upsert into the three tables in `src/`
- [x] 2.2 Remove the three `_DDL` entries in `src/kg/kgMigrate.py` and extend the retirement note block to name all three tables; verify a dry run against a test DB creates no `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` and the note block lists them
- [x] 2.3 Sweep in-repo readers of the three tables (`rg -n "kg_tags|kg_qualifiers|kg_doc_qualifiers" src/ scripts/ docs/`); confirm every remaining reader is schema-aware or doc-only, and record the result in the change notes; verify `python -m src.update.migrateTagLegacy --verify` still reports parity

## 3. Tag mirror retirement (operator execution)

- [x] 3.1 Re-run the row-level mirror verification as final migration evidence (`kg_doc_qualifiers` vs `tag_assignments.qualifier_uri` 1:1; `kg_tags`/`kg_qualifiers` vs registry `file-tags`/`tag-qualifiers` pair set) and record the result in `docs/tag_vocabulary.md`; verify counts match the 2026-12-02 baseline (2,455/2,455, 0 differing)
- [x] 3.2 Take the pre-retirement snapshot of `riski_agentic` (pg_dump to `/mnt_ai/data/riski/snapshots/`, name with date + `pre-kgmirror-retire`); verify the snapshot file exists and is non-trivially sized
- [x] 3.3 Execute `ALTER TABLE public."kg_tags" SET SCHEMA tag_retired` (and likewise `kg_qualifiers`, `kg_doc_qualifiers`); verify `public` no longer lists the three tables, `tag_retired` does, and a full `python -m src.kg.kgMigrate --apply` run reports success with the tag gate green

## 4. Grounding facts in the kg layer

- [x] 4.1 Add `kg_groundings` DDL to `kgMigrate._DDL` (stable key `(pair_key, COALESCE(file_sid, 0))`, `facts JSONB`) and implement the grounding import phase: read `stage='grounding'` rows from the staging store, resolve the anchor (response-role document → `file_sid` via the existing sid mapping, fallback first attached document, pair-only key when unresolvable), validate each bag with `validate_grounding_facts(strict=False)` (drop invented keys with log, skip invalid bags); verify a dry-run prints planned grounding counts per anchor class without writing
- [x] 4.2 Add the grounding verification gate: grounding-stage source counts vs imported records vs validation failures reported separately, deficit fails the run; add a skip flag mirroring the tag phase; verify with a fixture-store test that a seeded deficit fails the gate and a clean run passes
- [x] 4.3 Prove grounding import idempotency: apply twice over the same staging store in the fixture environment; verify one record per stable key with facts reflecting the latest bag, per-day anchored records for resolved and pair-only keys (spec scenarios: Re-run refreshes without duplicating, Pair without response document anchors at attached document)
- [x] 4.4 Unit tests for the grounding phase in `src/tests/` (fold→record, invented-key drop, invalid-bag skip, gate pass/fail, re-run); verify `pytest src/tests -k grounding` passes

## 5. Integration checks and documentation

- [x] 5.1 Add the store-census SQL block (registry `file-tags`/`tag-qualifiers` scheme concept counts, `tag_assignments` row/grounded-qualifier counts, `tag_retired` lineage for the three mirrors) to `docs/tag_vocabulary.md`; verify every documented query executes and its numbers appear in the doc
- [x] 5.2 Update `docs/kgMigrateKnit.md` and `docs/kgStatus.md` (tag phase = explicit gated import, grounding phase, mirrors retired to `tag_retired`, removal of mirror-write mentions) and `docs/kgStatements.md` (grounding records land in the kg layer via the grounding import phase; rismdl-side population deferred to the generic-datamodel migration); verify documented commands match actual module flags (`python -m src.kg.kgMigrate --help`)
- [x] 5.3 Final integration pass on the green path: `python -m src.update.migrateTagLegacy --verify` (parity true), `python -m src.schema.sync check --rismdl-registry ../rismdl` (exit 0), `python -m src.kg.kgMigrate` dry-run (no errors, tag and grounding counts reported); record outputs in the change notes

## Workflow follow-up

- Update the handoff doc `docs/kg-tuning-import-handoff.md` status once retired (or fold into 5.2 if the mirror section is rewritten).
- Archive the change after the project's review requirements are satisfied; verify the archived result.

## Implementation notes

- 2.3 sweep result: remaining `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers`
  references are doc-only or the schema-aware legacy-migration reader
  (`src/update/migrateTagLegacy.py`, falls back to `tag_retired`);
  `migrateTagLegacy --verify` reports parity True (exit 0) before and after
  the code change. No write paths remain in `src/`.
- 1.1/1.2: dry-run reports `tag_keys`, `tag_unresolved_docs`,
  `tag_pair_invalid` (live store: 52912/0/0). Unresolved documents are now
  skipped instead of published as digest-uid orphan rows (gate contract);
  gate measures stable-key coverage, rejects and unresolved counts are
  reported separately.
