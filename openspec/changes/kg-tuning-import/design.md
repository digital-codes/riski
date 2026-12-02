# Design

## Context

The tuning import effectively exists as `kgMigrate.import_tags` (`src/kg/kgMigrate.py:568–653`): SQLite `file_tags`/`doc_qualifiers` rows → `TagManager.add_tags(store_only=True, scheme="file-tags", validate_pair)` → unified store, followed by mirror upserts into `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` and `kg_file_meta`. `verify_counts` (`src/kg/kgMigrate.py:655–709`) gates only the pair-table group; the tag phase has no count gate. The mirror verification evidence stands (`docs/kg-tuning-import-handoff.md:13–18`: `kg_doc_qualifiers` 2,455/2,455 row-level match; exact vocabulary pair set against registry schemes). Grounding facts are emitted per pair into the SQLite `statements` table (`src/kg/kgStatements.py:484–500`), validated against the 15-key `GROUNDING_KEYS` vocabulary (`src/schema/registry.py:523–563`). Project framing (per the maintainer): riski is the standalone main application; rismdl develops the generic datamodel that will later be migrated into riski; `../ristuning` is the LLM/dspy/NLI tuning tool whose store feeds the staging SQLite — so this change keeps everything inside `riski_agentic` and the staging store; no cross-database writes.

## Goals / Non-Goals

**Goals:**
- One explicit, re-runnable tag import phase with its own verification gate (source counts, store counts, rejects).
- Retirement of the three tag mirrors via the proven `tag_retired` pattern, with a fresh verification run and snapshot before the move.
- Grounding facts materialized as records in riski's own kg layer, idempotently imported and gated.

**Non-Goals:**
- Optional hooks from the handoff session: `Recurrent` reltype rows and `skos:exactMatch` party/GND bridges (separate change).
- Retiring the SQLite staging store (`results/kg_statements.sqlite`) itself — it stays the tuning landing zone under `kg-statement-extraction`.
- Any write into the `ris` database (rismdl) — including populating rismdl's `Grounding` table; that belongs to the future generic-datamodel migration.
- Integrating the baseline nemotron statement extraction into riski — the sequenced next change after this one.
- Wiring kgMigrate into the unified update pipeline (`unified-update-pipeline` deferral stands, `docs/kgStatus.md:132–135`).
- Touching `kg_file_meta` (pair/file metadata, not a tag mirror — stays as part of the kg layer).

## Decisions

**D1 — Tuning runs keep writing SQLite; the import is the only publication path.** `kgTagSystemOne` continues staging into the SQLite store; the formalized import phase is the sole route into the unified store, validating pairs against the registry at write time (registry is the pair authority; the SQLite `qualifiers` FK gate is extraction sanity only). Alternative considered: tuning writes the store directly via `TagManager(store_only=True)` — rejected because it couples ollama-hosted tuning runs to PostgreSQL availability, discards the resumable staging layer, and makes two writers fight over the store's first-wins state.

**D2 — Formalization extends the existing migrator phase rather than adding a new entrypoint.** Keep `import_tags` as the tag phase of the same `python -m src.kg.kgMigrate` flow (already chained in `scripts/kgUpdateVerify.py:131–133`), with dry-run counts for the phase, a post-apply verification gate (staged-source counts modeled through stable-key dedup vs store rows, rejects counted), and drop the mirror upserts. Alternative considered: a standalone `kgTagImport` CLI — rejected: duplicates the update-chain wiring and splits one import contract into two commands.

**D3 — Retirement reuses the `adopt-rismdl-tag-schema` pattern.** Remove the `_DDL` entries for the three tables (extending the existing "retired with the tag mirrors" note block, `src/kg/kgMigrate.py:169–173`), delete the tag-mirror writes inside `import_tags` (keeping `kg_file_meta`, which carries pair/file metadata rather than tag data), and execute `ALTER TABLE public."kg_tags"|"kg_qualifiers"|"kg_doc_qualifiers" SET SCHEMA tag_retired` as an operator step (not auto-DDL) with a fresh snapshot as rollback anchor. Re-run the row-level mirror verification immediately before the move as migration evidence. `src/update/migrateTagLegacy.py` keeps working: it already falls back to `tag_retired` when reading retired tables (`migrateTagLegacy.py:65–73, 317–329`), so `--verify` parity survives the move.

**D4 — Grounding fold direction: per-pair → per-document, anchored at the response document.** Fold the existing per-pair bag onto the pair's response-role document (from SQLite `pair_documents`, resolved to `file_sid` via the same sid mapping the other kg phases use), falling back to the pair's first attached document when no response role exists; a record whose anchor cannot resolve stays keyed on the pair alone rather than being dropped. Request-side detail stays queryable in riski's own statements; the grounding record carries the proceeding-level 15-key summary. Alternative considered: one grounding per File aggregated across all its pairs — rejected: merges unrelated pairs' facts (a request doc serves many pairs) and obscures per-pair provenance for no consumer need today.

**D5 — Grounding records live in `riski_agentic`, imported by the migrator itself.** New `kg_groundings` table in the kg layer (DDL in `kgMigrate._DDL`: stable key `(pair_key, COALESCE(file_sid, 0))`, `facts JSONB`, `verified/retired` semantics aligned with `kg_statements`), imported by a new grounding phase inside the same `python -m src.kg.kgMigrate` flow (skip flag like the tag phase), so the grounding facts ship with the existing sid resolution, dry-run/apply contract and verification gates. No URL matching against rismdl, no cross-database writes: riski stays self-contained. Per the project's bigger picture (riski = standalone app; rismdl = generic datamodel feeding from 8 RIS deployments, later migrated back into riski; `../ristuning` = the extraction/tuning tool), publishing anything into the `ris` database — including rismdl's own `Grounding` table — is deliberately out of scope; it belongs to the future generic-datamodel migration. The facts JSONB carries `related_documents`/`source_refs` from the staging folds, which is all a future exporter to rismdl needs.

**D6 — No writes into the `ris` database.** This change touches only `riski_agentic` and the SQLite staging store. The vocabulary sync to `ris` (`src/schema/sync.py`, so named in `docs/tag_vocabulary.md:43–62`) is untouched and remains the only riski→`ris` channel.

**D7 — Docs carry the census queries.** Add a store-census SQL block (registry schemes, store row counts, grounded qualifiers, mirror-retirement lineage) to `docs/tag_vocabulary.md` and update `docs/kgMigrateKnit.md`, `docs/kgStatus.md`, `docs/kgStatements.md`; this also resolves the handoff's "store-census queries in `docs/tag_vocabulary.md`" reference, which points at numbers that don't exist there as queries yet.

## Risks / Trade-offs

- [Unknown external reader of the three mirror tables] → Retirement is reversible (`SET SCHEMA` back), contents preserved in `tag_retired`, fresh snapshot taken immediately before the move; in-repo grep is part of the tasks.
- [Staged `file_tags` rows can collapse onto one stable key, so raw row counts overstate expected store rows] → The tag gate compares stable-key-deduped source counts; the gate spec scenario asserts re-runs add no rows.
- [Anchoring a grounding record on the response `file_sid` couples it to sid re-resolution across runs] → Records upsert on the stable `(pair_key, COALESCE(file_sid, 0))` key like `kg_statements`; unresolvable anchors keep the pair-only key so facts are never lost, and the gate counts them.
- [First-wins store semantics mean a tag import re-run cannot refresh changed staging rows] → Accepted (matches `unified-tag-assignments` contract); deliberate refresh goes through the existing re-classification/`--verify` surface, not silent re-writes.

## Migration Plan

1. Implement tag-phase gate + grounding import phase + drop mirror writes (code green on dry-run and idempotent re-apply against current DB).
2. Operator: fresh `riski_agentic` snapshot (new rollback anchor), re-run row-level mirror verification as final evidence.
3. Operator: `ALTER TABLE ... SET SCHEMA tag_retired` ×3, then full `kgMigrate --apply` run green (tag gate + grounding gate) and `migrateTagLegacy --verify` parity still true.
4. Operator: record tag/grounding census numbers in docs.
5. Rollback at any step: reverse `SET SCHEMA public` from `tag_retired`; restore snapshot if needed.

## Open Questions

- Whether `scripts/kgUpdateVerify.py` baseline counts need a tag-phase line added — decided during implementation, no spec impact.
