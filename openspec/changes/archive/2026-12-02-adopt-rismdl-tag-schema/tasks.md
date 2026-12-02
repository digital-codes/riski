# Tasks

## 1. Local registry module (tag-vocabulary)

- [x] 1.1 Create `src/schema/` with the rismdl-pattern dataclasses (`Scheme`, `Concept` with broader/notation/definition, `Ontology`, `Mapping`), BASE_URI `https://ris-ki.de/ris` and `concept_uri()`; verify the module imports with no database connection (`python -c "from src.schema import SCHEMES, CONCEPTS"`).
- [x] 1.2 Define the `file-tags` scheme: 23 concepts with prefLabel byte-identical to the current tag strings, German definitions from `config/kg_vocabulary.yaml`, ASCII-normalized URI fragments (`BuildingConstruction`, `Work/Labour` → `WorkLabour`, …); round-trip test asserts `pref_label → concept_uri → pref_label` for all 23.
- [x] 1.3 Define the `tag-qualifiers` scheme: 9 qualifier concepts with the current German descriptions and broader links reproducing exactly the current legal (tag, qualifier) pairs; test asserts the pair set equals the SQLite `qualifiers` table content.
- [x] 1.4 Define the `paper-types` scheme from the document-type tag corpus plus closeMatch mappings to `doc-types` concepts (Antrag/Anfrage/Änderungsantrag/Beschlussvorlage/Ergänzungsantrag → Motion, Informationsvorlage → Information, Tagesordnung → Agenda, Haushalt → Information with budgetary-planning definition, Offenlage → Result as publication of non-public meeting results, Protokolle → Report), and reference rismdl's 5 schemes + 5 external ontologies as remote entries; test asserts registered ontology URIs equal rismdl's registry set and that every distinct `Paper.paperType` value resolves to a paper-types concept.
- [x] 1.5 Implement lookup/validation helpers (`concept_for_tag`, `qualifier_uri_for`, `validate_pair`) and unit tests: `Building Construction`/`Sanierung` valid, `Building Construction`/`Ausbau` rejected with the pair named.
- [x] 1.6 Document the registry in `docs/tag_vocabulary.md` (uri rules, ASCII fold table, external scheme references, sync/drift usage); verify each documented command runs as written.

## 2. Vocabulary sync and drift check (tag-vocabulary)

- [x] 2.1 Implement `src/schema/sync.py push`: additive upserts of local schemes/concepts/ontology registrations into the `ris` DB tables `concept_schemes`/`concepts`/`registered_ontologies` (`ON CONFLICT DO UPDATE`, no DELETE, no `schema_mappings` writes), reusing the `src.db` engine path with a separate target URL for the `ris` database; a test (against a disposable schema/sqlite-backed fake of the four tables) asserts rismdl rows are never rewritten.
- [x] 2.2 Implement `src/schema/sync.py check`: drift report local registry ↔ `ris` DB tables (and optional `--rismdl-registry ../rismdl` TTL/registry import), non-zero exit on drift; test both the clean-state pass and a seeded-drift failure exit code.
- [x] 2.3 Run `push` + `check` against the real shared `ris` database and record the drift report output in the task notes; verify a second `push` run is a byte-identical no-op.
- [x] 2.4 Update `src/kg/kgTagSchema.py` to seed `config/kg_vocabulary.yaml` FROM the registry (direction reversed) and keep `python -m src.kg.kgTagSchema --list` output stable; verify the regenerated yaml equals the current yaml except for provenance notes, and the SQLite `tags`/`qualifiers` seed still upserts unchanged.

## 3. Unified assignment store (unified-tag-assignments)

- [x] 3.1 Create the `tag_assignments` table via the shared DB layer (relation-style columns per design D3, CHECK on reltype/source, uniqueness on `(from_uid, reltype, concept_uri)`) plus the compatibility view `file_tags_assoc_compat` resolving concept URIs back to legacy `(oparl_key, tag, qualifier, scheme, source, confidence)`; verify round-trip inserts and view output against fixture rows.
- [x] 3.2 Rework `src/update/pgTagMgr.py` TagManager to read/write through `tag_assignments` behind the unchanged public API (scheme filters map scheme names/URIs to registry schemes); verify the full existing `src/tests/test_pgTagMgr.py` suite passes unmodified on the new store.
- [x] 3.3 Add write-time pair validation to the assignment writers using the registry helper (`Building Construction`/`Ausbau` rejected, counted in run stats, no row written for the rejected qualifier); unit tests cover the rejection and the counted statistic.
- [x] 3.4 Update `src/update/pgCategorise.py` to reference registry scheme URIs (no behavioral change to precedence/coverage), `src/update/pgCoverage.py` to report per-scheme-URI in addition to legacy scheme names, and gate the llm pass on the registry paper-types allowlist accepting singular AND plural forms as registered (e.g. `Antrag` and `Anträge` both pass) while unregistered outputs are dropped; verify the coverage output shows both breakdowns and that the historical llm singletons (`unverständlich`, `Spam`, `Wirtschaft`, `Umwelt`, `Projekte`, `Bildungspolitik`) would be rejected by an allowlist replay.
- [x] 3.5 Add optional nullable `ext_name`/`ext_url` columns for external related information to the `File` table (additive DDL, no writer, empty by default) and document their intended use (open-data-portal counterparts, external anchor `dcterms:relation`) in `docs/tag_vocabulary.md`/`docs/datastructure.md`; verify columns exist, remain NULL through a full pipeline pass, and a manually set value survives re-runs.

## 4. Legacy migration (unified-tag-assignments)

- [x] 4.1 Implement the migration module (dry-run default, explicit apply flag, upsert keyed on `(from_uid, reltype, concept_uri)`, sid resolution with abort-on-miss in apply mode, per-source count verification against `File_tags_assoc` and kg sources); schemes map to registry URIs, first-strongest `doc_qualifiers` grounds the Tag row, extras persist as Qualifier evidence rows.
- [x] 4.2 Test the migration on a fixture database: kg-topic and document-type rows migrate with sources/confidences intact, duplicate-qualifier evidence is preserved, re-run (apply twice) produces zero duplicates; verify count verification reports parity.
- [x] 4.3 Wire the migration into `src/kg/kgMigrate.py` (retargeted to the new store, kg-postgres-store gates preserved) and run it against production data in dry-run mode; record the plan report and resolution-miss count in the task notes (apply stays operator-invoked).

## 5. Flow integration

- [x] 5.1 Retarget consumers (topic routing join, facet/coverage queries) to `file_tags_assoc_compat`, keeping the `kg-topic-routing` contract test green; run the related search/intent test subset plus `src/tests/test_parity.py`.
- [x] 5.2 Freeze legacy `File_tags`/`File_tags_assoc` as read-only (write attempts raise) with the compat view serving reads; verify an existing facet query returns byte-identical results before/after freezing.
- [x] 5.3 Adopt the grounding contract in the kg statement emission path: validate extracted facts against the grounding-keys scheme (15 keys, KG_FIELD_TO_KEY foldings) with a local `validate_grounding_facts` equivalent; unit tests cover a validating facts sample and an invented-key rejection; `python -m src.kg.kgStatements` smoke-run unchanged.
- [x] 5.4 Update documentation: `docs/kg_building.md`/`docs/datastructure.md` tag sections and module docstrings pointing to the registry as source of truth, plus README mention of the `ris` DB vocabulary sync; verify referenced commands and table names exist.
- [x] 5.5 Run the full test suite and an end-to-end pipeline pass (categorise → kgTagSystemOne --limit → migrate → coverage → topic routing query), verifying no regression against the pre-change behavior snapshot.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
- Verify the archived result.
