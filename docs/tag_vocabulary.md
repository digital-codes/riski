# Tag vocabulary (adopt-rismdl-tag-schema)

riski's tag knowledge is formalized as SKOS-style schemes and concepts in
the local registry `src/schema/registry.py` (self-contained — no rismdl
import, no database needed to read it), kept aligned with the shared
`ris` database vocabulary tables of the sister project rismdl via the
sync commands in `src/schema/sync.py`.

## Structure

| Element | Location | Owner |
|---|---|---|
| base URI | `https://ris-ki.de/ris` | shared convention with rismdl |
| concept URI | `{scheme_uri}#{name}`, `name` = ASCII-CamelCase fold of the tag string (`ascii_fragment`) | local |
| `file-tags` scheme | 23 ris-ki topic tags; `pref_label` byte-identical to the current tag strings (`Building Construction`, `Work/Labour`, `city development`, `smart city`, …); definitions in German | riski |
| `tag-qualifiers` scheme | 9 qualifier concepts, one per legal (tag, qualifier) pair; `skos:broader` link to the parent tag concept; URI fragment embeds the parent (`BuildingConstructionSanierung`) so the same German word under two parents stays two concepts | riski |
| `paper-types` scheme | German document types + structural categories of the corpus; singular AND plural forms both registered (`Antrag` and `Anträge`); ungated LLM singletons (`Spam`, `unverständlich`, `Wirtschaft`, `Umwelt`, `Projekte`, `Bildungspolitik`) are deliberately not registered | riski |
| rismdl schemes (`doc-types`, `rel-types`, `grounding-keys`, `access-levels`, `organization-classes`) | referenced externally, resolved at the shared `ris` DB; never written by riski | rismdl |
| external ontologies | Schema.org, SKOS, DCAT, DC Terms, ORG (verbatim rismdl registrations) | shared |
| closeMatch bridges | local `Mapping` entries: every `Paper.paperType` value resolves — Antrag/Antrag-plural/Anfrage/Anfragen/Änderungsanträge/Änderungs-/Ergänzungsantrag/Beschlussvorlage → `doc-types#Motion`, Informationsvorlage/Haushalt → `#Information` (Haushalt: genre information, subject budgetary planning; recurring budget cycles belong to rismdl's `Recurrent` reltype), Tagesordnung → `#Agenda`, Offenlage → `#Result` (publication of results from non-public meetings), Protokolle → `#Report` | riski, in-registry only |

**Convergence invariant:** every distinct `Paper.paperType` value resolves
to a `paper-types` concept (verified against the live corpus,
2026-12-02), so the paper-type derivation pass never invents vocabulary.

## Pair validation

`validate_pair(tag, qualifier)` (and `concept_for_tag`) enforce the
legal pairs against the `skos:broader` links — the registry replaces
the SQLite `qualifiers` FK as the authoritative pair gate
(`Building Construction`+`Ausbau` is rejected and must be counted by the
caller; `Road construction`+`Ausbau` is legal).

## Grounding alignment

`GROUNDING_KEYS` mirrors rismdl's closed 15-key `grounding-keys`
scheme (referenced, not owned); `validate_grounding_facts(facts,
strict=…)` drops invented keys (default) or raises (strict), matching
rismdl semantics so kg statement emission emits validating facts.

## Commands

Vocabulary sync (shared credentials, database `ris`; the `riski` role
owns the schema there). Additive upserts only — no `DELETE`, no
`schema_mappings` writes (rismdl's convergent seed prunes that table,
so riski never adds rows there):

```bash
# push local schemes/concepts/ontologies into the shared ris DB
python -m src.schema.sync push                      # verified 2026-12-02:
                                                    # schemes=3 concepts=66 ontologies=5
# drift report; exits non-zero on drift
python -m src.schema.sync check --rismdl-registry ../rismdl
# verified 2026-12-02: check: True (after push: 8 schemes, 102 concepts,
# 53 mappings — second push byte-identical)
python -m src.schema.sync push --url "$(cat .ris_db_url)"  # env override form
```

Environment: `RIS_DATABASE_URL` (full engine URL) overrides the default
`<user>:<pwd>@<host>/ris` resolution from `src.db`. When the shared
database is unreachable the commands fail loudly; all riski tag
behaviour continues from the local registry and local tables.

## Schema-server publishing (2026-12-04)

The full public vocabulary — 8 schemes (3 riski-owned + 5 rismdl-owned),
102 concepts, the 5 registered ontologies — is rendered into an upload
bundle for the schema server at `https://ris-ki.de/ris/<scheme>`
(Apache + PHP host; only `doc-types` existed there before 2026-12, and
it carried a prototype-era lowercase scheme):

```bash
.venv/bin/python scripts/schemaExport.py            # bundle → exports/schema-server/
python -m pytest src/tests/test_schema_export.py -q # deterministic rendering,
                                                    # ttl/json/xml isomorphic (rdflib)
# publish: rsync per-scheme dirs + /ris overview + parent-DirectoryIndex line
# → see docs/schema-server-upload.md §3–§4 for the remote-server steps
```

Facts: byte-stable re-runs; riski schemes sourced from
`src/schema/registry.py` (verbatim tag strings, paper-types closeMatch
bridges as `skos:closeMatch` triples), rismdl schemes from the sibling
`../rismdl/ris_schema/registry.py` (the shared-DB seeding authority)
including their concept-level `schema:` type mappings as
`rdfs:seeAlso`; per scheme the bundle carries `index.php` +
`.ttl`/`.json`/`.xml`, plus a `/ris/` overview page and combined
`schema.ttl`. The current published `doc-types` concepts are English
(Motion, Information, Agenda, Result, Decision, Report) — the URIs the
closeMatch bridges and the shared `ris` DB actually use. rdflib entered
the pinned `requirements.txt` for the cross-format checks.

## Retirement (2026-12-02, applied)

After full migration the legacy per-item tag tables were moved out of
the public schema into **`tag_retired`** (reversible — `ALTER TABLE
public."X" SET SCHEMA tag_retired`; nothing dropped, content preserved):

| Table (now `tag_retired.*`) | Rows |
|---|---|
| File_tags_assoc | 106,016 (incl. 6 excluded LLM-junk rows, kept as historical record) |
| Paper_tags_assoc | 13,904 |
| AgendaItem_tags_assoc | 5,241 |
| File_tags / Paper_tags / AgendaItem_tags (catalogs) | 58 / 7 / 14 |

Migration lineage: File (106,010 of 106,016 — 6 excluded-junk), Paper
(13,904), AgendaItem (5,241) — per-table `verify_counts` parity 1:1, and
the `--verify` parity check is schema-aware (falls back to
`tag_retired`). The unified store holds 125,155 Tag rows; duplicates on
the stable key: 0; grounded qualifiers: 2,455. Remaining in public:
`tag_assignments` + `tag_concept_labels` + the compat view (plus the kg
pair layer `kg_pairs`/`kg_statements`/...); the SQLite kg staging store
is governed by kg-statement-extraction.

## kg tag mirror retirement (2026-12-02, applied — kg-tuning-import)

The three kg tag mirrors were retired to `tag_retired` as a separate
step (change `kg-tuning-import`) after the row-level mirror
verification stood as migration evidence:

| Mirror (now `tag_retired.*`) | Rows | Verification |
|---|---|---|
| `kg_tags` | 23 | label-set equal to `tag_concept_labels` file-tags labels (23/23, exact) |
| `kg_qualifiers` | 9 | 9/9 pairs validate against the registry broader links |
| `kg_doc_qualifiers` | 2,455 | row-level match vs `tag_assignments.qualifier_uri`: 2,455/2,455, 0 differing |

The registry + unified assignment store are the sole tag
vocabulary/grounding authority; the migrator creates and writes no
mirror tables (their DDL is retired in `kgMigrate._DDL`), and the tag
import phase is gated by `verify_tag_counts` (stable-key coverage of
the staged rows; rejects and unresolved documents counted separately).
Rollback anchor:
`/mnt_ai/data/riski/snapshots/riski_agentic_2026-12-02_2325-pre-kgmirror-retire.dump`.

## Store census queries

Reference queries backing the numbers above:

```sql
-- file-tags label set (mirrors the registry scheme)
SELECT count(*) FROM tag_concept_labels
 WHERE uri LIKE 'https://ris-ki.de/ris/file-tags#%';                    -- 23

-- grounding-key labels (referenced scheme)
SELECT count(*) FROM tag_concept_labels
 WHERE uri LIKE 'https://ris-ki.de/ris/tag-qualifiers#%';               -- 9

-- unified store: total Tag rows / duplicates on the stable key
SELECT count(*) FROM tag_assignments WHERE reltype = 'Tag';             -- 125,155
SELECT count(*) FROM (
    SELECT from_uid, reltype, concept_uri, scheme_uri,
           count(*) AS n FROM tag_assignments GROUP BY 1,2,3,4 HAVING count(*) > 1
) d;                                                                     -- 0

-- grounded qualifiers on Tag rows
SELECT count(*) FROM tag_assignments
 WHERE reltype = 'Tag' AND qualifier_uri IS NOT NULL;                    -- 2,455

-- retired mirrors (lineage record)
SELECT 'kg_tags', count(*) FROM tag_retired.kg_tags                     -- 23
UNION ALL SELECT 'kg_qualifiers', count(*) FROM tag_retired.kg_qualifiers  -- 9
UNION ALL SELECT 'kg_doc_qualifiers', count(*) FROM tag_retired.kg_doc_qualifiers; -- 2,455

-- kg grounding records (kg-tuning-import)
SELECT count(*) FROM kg_groundings;          -- one per imported pair
```

Facet aggregation (`pgHybridSearch.facets`) reads the store (canonical
scheme names `paper-types`/`file-tags`); legacy mirrors only serve as
fallback for non-retired setups.

## Freeze and post-apply sequence (operator)

After code is live, the legacy production tag tables were frozen
read-only in code (`TagManager._MIRROR_EXCLUDED`) and are now retired
(see above). The operator sequence that was executed:

1. Pre-migration snapshot:
   `/mnt_ai/data/riski/snapshots/riski_agentic_2026-12-02_1520-pre-tagmigration.dump`.
2. Migrate the legacy rows (all three item tables):
   `python -m src.update.migrateTagLegacy --item-table File --item-table Paper
   --item-table AgendaItem --apply` — dry-run first; 106,010 + 13,904 +
   5,241 rows, 2,455 qualifiers grounded, 0 unresolved items.
3. kg layer via the retargeted migrator: `python -m src.kg.kgMigrate --apply`
   (52,912 store writes, 0 rejected).
4. Parity check: `python -m src.update.migrateTagLegacy --verify`
   (parity = True when every registered tag landed in the compat view;
   schema-aware after retirement).
5. Retire: `ALTER TABLE public."..." SET SCHEMA tag_retired`
   (see above; the kg tag mirrors followed on 2026-12-02,
   `kg-tuning-import` — anchors there).

## External counterpart fields (documents)

Documents carry optional, nullable fields `ext_name` / `ext_url` for
externally related information — e.g. a spreadsheet in the city's open
data portal that is the counterpart of a `Haushalt` document. They are
empty by default (no population source yet), preserved by every
enrichment pass, and anchored externally as `dcterms:relation`
(rismdl's vocabulary maps relations to `dcterms:relation`; a URL would
fit `dcat:Distribution` framing without schema changes). If multiple
counterparts per document are ever needed, graduate the columns to a
`file_external_refs` table.
