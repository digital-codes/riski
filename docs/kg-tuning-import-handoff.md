# Follow-up hand-off: kg staging integration (next session)

> **STATUS 2026-12-02: implemented by change `kg-tuning-import`.** The
> importer is a gated phase (`verify_tag_counts`), the three kg tag
> mirrors are retired to `tag_retired` (evidence + census queries:
> `docs/tag_vocabulary.md`), and grounding facts materialize as
> `kg_groundings` in `riski_agentic` — scoped to stay self-contained;
> populating rismdl's own `Grounding` table is deferred to the generic-
> datamodel migration. Rollback anchor:
> `riski_agentic_2026-12-02_2325-pre-kgmirror-retire.dump`. The
> optional hooks below stay open.

Context after `adopt-rismdl-tag-schema` (archived plan: the tag schemas,
qualifier pairs, and grounded qualifiers now live in the registry +
unified store; the legacy tag tables are retired to `tag_retired`).

## What stays as-is (deliberately kept)

- `kg_tags` (23), `kg_qualifiers` (9), `kg_doc_qualifiers` (2,455) in
  `riski_agentic` — the landing zone of the **one-off import from the
  ris-tuning SQLite store** (`results/kg_statements.sqlite`), kept
  because their importer machinery is a kg-session concern. Mirroring
  is complete and verified 2026-12-02:
  - `kg_tags`/`kg_qualifiers` → registry schemes (`file-tags`,
    `tag-qualifiers`, exact pair set) + `tag_concept_labels`
  - `kg_doc_qualifiers` → `tag_assignments.qualifier_uri`
    (2,455/2,455 row-level match, 0 differing)
  They are pure mirrors now — retiring them needs only the steps below.
- The SQLite staging store (`results/kg_statements.sqlite`,
  `KgStore`) — governed by the `kg-statement-extraction` capability;
  `kgTagSystemOne` still writes there and `kgMigrate` imports from there.

## Suggested next change: `integrate-kg-tuning-import`

Scope (proposed):

1. **Importer formalization** — wrap the SQLite → kg layer → store flow
   as an explicit idempotent import (it effectively exists inside
   `kgMigrate.import_tags`); decide whether tuning runs target the
   SQLite store directly or write the store via `TagManager` with
   `store_only=True` (recommended: use the registry pair validation
   instead of the SQLite FK gate).
2. **kg_* mirror retirement** (after 1):
   - skip the `kg_tags`/`kg_qualifiers` vocabulary upserts in
     `kgMigrate.import_tags` (registry is the authority),
   - stop writing `kg_doc_qualifiers` (the store behaves as the
     grounded-qualifier record),
   - spec delta: `kg-postgres-store` REMOVED requirements for the three
     tables (with the row-level mirror verification as migration
     evidence), then `ALTER TABLE ... SET SCHEMA tag_retired`.
3. **Grounding population (deferred from adopt-rismdl-tag-schema)** —
   populate rismdl's `Grounding` table from the validated per-pair
   `grounding` stage rows (15-key facts, KG_FIELD_TO_KEY folds already
   implemented in `kgStatements.grounding_facts_from_stages`); decide
   the folding direction (per-pair → per-document one-grounding).
4. Optional schema hooks from the same session: `Recurrent` reltype
   rows for recurring budget items (rismdl's own example), and the
   deferred `skos:exactMatch` party/GND bridges.

Verification gates to reuse: `python -m src.update.migrateTagLegacy
--verify` (parity), `python -m src.schema.sync check
--rismdl-registry ../rismdl` (shared vocabulary), and the store-census
queries in `docs/tag_vocabulary.md`.

Rollback anchor: `/mnt_ai/data/riski/snapshots/riski_agentic_2026-12-02_1520-pre-tagmigration.dump`.
