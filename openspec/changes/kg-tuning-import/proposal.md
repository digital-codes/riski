# Proposal

## Why

The one-off import from the ris-tuning SQLite store (`results/kg_statements.sqlite`) left mirrored `kg_tags` (23), `kg_qualifiers` (9) and `kg_doc_qualifiers` (2,455) tables in `riski_agentic` next to the unified tag assignment store. As verified on 2026-12-02, the mirrors are pure copies (row-level match 2,455/2,455, exact vocabulary pair set) — but the import machinery that produced them lives buried inside `kgMigrate.import_tags` with no tag-side verification gate, so re-running a tuning import is neither explicit nor auditable. Meanwhile the validated per-pair grounding facts written to the staging store (`stage='grounding'` rows) still have no publication path into rismdl's `Grounding` table, which was deferred from `adopt-rismdl-tag-schema`.

## What Changes

- **Importer formalization** — make the SQLite → unified-store tag import an explicit, idempotent phase of the kg migrator with its own verification gate: store `Tag`/qualifier rows counted against SQLite `file_tags`/`doc_qualifiers` source rows (first-wins semantics documented), rejects counted, and the registry pair validation treated as the authority (the SQLite `qualifiers` FK gate stays extraction-time sanity only). Tuning runs (`kgTagSystemOne`) keep writing the SQLite staging store; publication into riski happens only through the formalized import.
- **kg_* mirror retirement — BREAKING** — after the mirror verification evidence stands, the migrator stops writing `kg_tags`, `kg_qualifiers` and `kg_doc_qualifiers`, and the three tables move out of the active schema via `ALTER TABLE ... SET SCHEMA tag_retired` (reversible, pattern proven in `adopt-rismdl-tag-schema`). The registry + unified assignment store become the sole tag vocabulary/grounding authority. No in-repo consumer reads the three tables except `src/update/migrateTagLegacy.py`, which is already schema-aware.
- **Grounding facts into the kg layer** — from the validated per-pair `stage='grounding'` fact bags (15-key, registry-validated), materialize one grounding record per pair anchored at its response document (fallback: first attached document) in a dedicated `kg_*` table of `riski_agentic`, folded and validated the same way the staging store already does it, so riski carries its own grounding record set and stays self-contained; publishing them into rismdl's schema or the `ris` database is explicitly deferred to the future generic-datamodel migration.
- **Documentation** — update the kg import/migration docs (`docs/kgMigrateKnit.md`, `docs/tag_vocabulary.md`, `docs/kgStatus.md`, `docs/kgStatements.md`) to describe the formalized import, the retired mirrors, and add a store-census query block so the handoff's "store-census queries" reference resolves.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `kg-postgres-store`: the typed `kg_*` layer is scoped to pair/statement evidence — the `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` tables are retired to `tag_retired` and no longer part of the layer or the migrator's contract; the migrator's verification-gate requirement is extended to cover the tag import phase; the layer gains per-pair grounding fact records (folded per document anchor, registry-validated, idempotently imported with verification gates).

## Impact

- **Code**: `src/kg/kgMigrate.py` (tag-phase verification gate, grounding import phase, mirror writes removed, DDL guards for the retired tables, new `kg_groundings` DDL), `src/update/migrateTagLegacy.py` (unaffected — schema-aware reads keep `--verify` working).
- **Databases**: `riski_agentic` — `ALTER TABLE public."kg_tags"|"kg_qualifiers"|"kg_doc_qualifiers" SET SCHEMA tag_retired`; new `kg_groundings` table in the kg layer; no writes into the `ris` database (rismdl) anywhere in this change.
- **Runbooks/operators**: kg update chain (`scripts/kgUpdateVerify.py`) phases unchanged in shape but tag-phase counts/verification output changes; rollback anchor snapshot `/mnt_ai/data/riski/snapshots/riski_agentic_2026-12-02_1520-pre-tagmigration.dump` predates this change — a fresh pre-retirement snapshot is part of the plan.
- **Consumers**: none in-repo — facet/coverage/topic-routing read the unified store via the compatibility view; the retired mirrors have no remaining readers.
