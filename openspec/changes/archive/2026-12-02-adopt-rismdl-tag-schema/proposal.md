# Proposal

## Why

riski maintains tag knowledge in several divergent shapes — `File_tags_assoc` with scheme `document-type` (papertype/oparl-keyword/name-regex/llm via pgCategorise), scheme `kg-topic` (kg topic tags migrated from the SQLite kg store by kgMigrate), and the SQLite kg store's `tags`/`qualifiers`/`file_tags`/`doc_qualifiers` tables with their own pair-validation FK. The same idea (a document carries a tag, sometimes with a qualifier) exists three times with different vocabularies, different provenance conventions, and no shared concept structure. The sister project rismdl has already formalized exactly this mechanism — SKOS-style schemes/concepts with registered external ontologies and mappings (`ris_schema/registry.py`, vocabulary tables in the shared `ris` database), `Tag`→`dcterms:subject` and `Qualifier`→`skos:broader` semantics, and the grounded 15-key `grounding.facts` model — but its content-tag vocabulary was deliberately trimmed there. riski should adopt rismdl's schemas and concepts as much as possible while staying self-contained, and consolidate its tag stores into one rismdl-style model.

## What Changes

- **New local schema registry (self-contained)**: a riski-owned registry module in the rismdl `ris_schema` pattern (dataclasses `Scheme`/`Concept`/`Ontology`/`Mapping`, BASE_URI `https://ris-ki.de/ris`) holding riski's own schemes: a `file-tags` scheme with the 23 topic tags as concepts, and a qualifier scheme whose concepts carry `skos:broader` links to their parent tag concept.
- **Adoption of rismdl schemes**: the shared rismdl schemes (doc-types, rel-types, grounding-keys, access-levels, organization-classes) and the 5 registered external ontologies (Schema.org, SKOS, DCAT, DC Terms, ORG) are referenced as *external schemes*; riski keeps its registry importable and runnable without the rismdl checkout.
- **Sync mechanism (bidirectional-safe)**: a sync step writes riski's local schemes into the shared `ris` database vocabulary tables (`concept_schemes`, `concepts`, `registered_ontologies`, `schema_mappings`, same credentials as rismdl) using additive upserts, plus a drift/parity check that verifies local registry ↔ `ris` DB tables (and optionally the rismdl registry) stay aligned; no riski-only rows are added where rismdl's convergent seed would prune them (the needed mappings `Tag→dcterms:subject` and `Qualifier→skos:broader` already exist in rismdl).
- **Unified tag assignment store (BREAKING for direct table readers)**: a single relation-style assignment table in `riski_agentic` following rismdl's model (reltype-style rows `Tag`/`Qualifier`, item `uid` endpoints, concept-URI references, per-row `source`/`confidence` provenance) replaces the split between `File_tags_assoc` schemes and the kg topic path for PostgreSQL consumers; legacy `File_tags_assoc` rows migrate into it and a compatibility view keeps existing readers working.
- **Migration mapping**: document-type tags map onto the rismdl doc-types scheme where a concept exists (Antrag→Motion, Informationsvorlage→Information, …) and stay in a local `paper-types` scheme where it does not (Haushalt, TOP, Anlagen, …); kg topic tags + qualifiers map 1:1 to file-tags/qualifier concepts; all pair validation moves from the SQLite FK to concept `skos:broader` links checked at write time.
- **Optional external counterpart fields (empty for now, documented)**: nullable `ext_name`/`ext_url` fields on documents for externally related information (e.g. a city open-data-portal spreadsheet counterparting a Haushalt document); no population source in this change, documented as a hook.
- **Grounding alignment (formalized, not yet populated)**: the mechanism adopts rismdl's grounding contract — facts keys limited to the `grounding-keys` scheme, `provenance` object with method/pattern/confidence inside `facts`, validation helper — so the existing kg statement pipeline emits validating facts; a future change populates rismdl's `Grounding` table.

## Capabilities

### New Capabilities
- `tag-vocabulary`: riski's local SKOS-style scheme/concept registry (external + local schemes, external ontologies, mappings), the file-tags + qualifier schemes, and the sync/drift mechanism with the shared `ris` DB vocabulary tables.
- `unified-tag-assignments`: the rismdl-style tag+qualifier assignment model for all tagged item types (Tag/Qualifier rows over concept URIs, provenance/confidence, pair validation, legacy migration, consumer compatibility).

### Modified Capabilities
- `kg-tag-integration`: kg topic tags are written through the unified assignment store under the registry's file-tags scheme (concept URIs) instead of a free-form `kg-topic` scheme; vocabulary evolution becomes registry-entry + sync rather than yaml-row insertion only.
- `kg-topic-routing`: the topic-focus retrieval join reads through the unified assignment path (compatibility view or direct join) — the join target and scheme reference change, boost behaviour unchanged.
- `data-enrichment`: the tag-manager requirements change to the unified assignment store (single catalog of concept-referenced tags, per-row scheme/source/confidence preserved; scheme values become registry scheme references).

## Impact

- **Code**: new registry + sync module (e.g. `src/schema/`), rework of `src/update/pgTagMgr.py` (storage model) and `src/update/pgCategorise.py` (scheme references), `src/kg/kgTagSchema.py` (seeds from registry), `src/kg/kgTagSystemOne.py` + `src/kg/kgStore.py` (write path / pair validation), `src/kg/kgMigrate.py` (migration to new store), `src/update/pgCoverage.py` (scheme breakdown), consumers in search/intent routing.
- **Database**: new vocabulary-bearing tables/utilities in `riski_agentic` (or sync-only against `ris`), new assignment tables + compatibility view, additive migration of existing `File_tags_assoc` rows; shared `ris` DB vocabulary tables receive riski's schemes via sync (read/write with existing credentials; rismdl remains the owner of its seed).
- **Cross-project**: read-only adoption of rismdl's `ris_schema`/registry design and `docs/schema.ttl`; the rismdl checkout is NOT modified by this change (sync keeps the two aligned at the data level, parity checks guard drift).
- **Dependencies**: none new externally (SQLAlchemy already used); the registry module is pure-Python dataclasses per the rismdl pattern.
- **Out of scope**: populating rismdl's `Grounding` table / full kg-statement flattening (follow-up change); SQLite kg store stays the kg pipeline's staging store unchanged.
