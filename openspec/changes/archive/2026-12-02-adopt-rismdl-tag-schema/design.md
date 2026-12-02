# Design

## Context

Three tag stores exist today (see proposal.md — Why):

1. **`File_tags` / `File_tags_assoc`** (Postgres `riski_agentic`, `TagManager` in `src/update/pgTagMgr.py`): catalog of bare tag names + association rows `(tag_id, oparl_key, scheme, source, confidence)`. Two schemes in production: `document-type` (pgCategorise passes papertype → oparl-keyword → name-regex → llm) and `kg-topic` (kgMigrate bridge from the SQLite kg store, source `sysone`/`llm-kg`).
2. **SQLite kg store** (`results/kg_statements.sqlite` via `KgStore`): `tags(tag, description)`, `qualifiers(tag, qualifier, description)` with PK `(tag, qualifier)` enforcing legal pairs, `file_tags(doc_key, tag, confidence, qualifier, provenance)`, `doc_qualifiers` with FK onto `qualifiers`. Fed by `kgTagSystemOne` (SystemOne, 23 tags, construction qualifiers only when the parent tag fires).
3. **`config/kg_vocabulary.yaml`** section `file_tags`/`qualifiers`: authored by `kgTagSchema.seed()`, "single source of truth" for the extraction prompts.

rismdl (../rismdl, shared `ris` DB on localhost:5432, user `riski`, same credentials) provides the reference mechanism: `ris_schema/registry.py` (dataclasses `Ontology/Scheme/Concept/Mapping`, BASE_URI `https://ris-ki.de/ris`, concept URI = `{scheme_uri}#{name}`), vocabulary tables `concept_schemes`/`concepts`/`registered_ontologies`/`schema_mappings` in the `ris` DB public schema, `Relation` with reltype `Tag`→`dcterms:subject` and `Qualifier`→`skos:broader`, and `Grounding.facts` JSONB validated against the closed 15-key `grounding-keys` scheme with confidence inside `facts.provenance`. Its convergent seed prunes `schema_mappings` rows not present in its registry (concepts/schemes are upsert-only, never pruned). The content-tag vocabulary was deliberately trimmed from rismdl (spec: "Unused prototype schemes are absent") — riski supplies it. `ris_schema` is not installed in riski's environment.

## Goals / Non-Goals

**Goals:**
- One rismdl-pattern registry in riski: local schemes (file-tags, tag-qualifiers, paper-types) + external scheme references (rismdl's five schemes) + external ontology registrations — self-contained, no import of the rismdl package.
- One rismdl-style assignment store in `riski_agentic` for all tagged item types (Paper, AgendaItem, File), with per-row provenance/confidence and concept-URI references.
- Qualifier pair validation driven by the registry (`skos:broader` links) instead of the SQLite FK.
- Sync + drift check between the local registry and the shared `ris` DB vocabulary tables.
- Full migration mapping (below) and an idempotent, verified migration of existing rows.
- Grounding mechanism alignment with rismdl's contract (15-key facts, provenance object) so kg statements emit validating facts.

**Non-Goals:**
- Modifying the rismdl checkout, its registry, seed, or specs.
- Populating rismdl's `Grounding` table (follow-up change; here only the validation contract is adopted).
- Retiring the SQLite kg staging store (`kg-statement-extraction` behavior unchanged).
- Changing extraction prompts or confidence semantics.
- GND / party-scheme-per-term `skos:exactMatch` bridges (rismdl defers these too).

## Decisions

### D1 — Local registry module, rismdl dataclass pattern, no package dependency
`src/schema/` (pure dataclasses + pure functions, mirroring `ris_schema/registry.py`: `Scheme`, `Concept` with `broader_concept_id`/`notation`, `Ontology`, `Mapping`, `concept_uri()`, plus a `validate_qualifier(tag, qualifier)` helper). Same BASE_URI and URI pattern.

*Why*: the user requirement is "riski must be self-contained, sync between riski and rismdl preferred"; `ris_schema` is not installed here; rismdl's trimming spec forbids pushing content tags into its registry unilaterally. A copy of the *pattern* (not the data) keeps both projects free while parity checks keep the data aligned.
*Alternative considered*: path-dependency on `../rismdl/ris_schema` — rejected (fragile cross-repo import, couples riski runtime to a project it does not own).

### D2 — Scheme inventory and URIs
| Kind | URI | Content |
|---|---|---|
| local | `https://ris-ki.de/ris/file-tags` | the 23 topic tags as concepts (prefLabel = current tag string exactly, e.g. `Building Construction`, `Work/Labour`; definition = current German description; URI fragment = ASCII name e.g. `BuildingConstruction`, so LLM prompt strings and DB tag strings stay byte-identical today) |
| local | `https://ris-ki.de/ris/tag-qualifiers` | the 9 concrete qualifier values as concepts; each concept's broader link points at its parent tag concept (Building Construction: Neubau/Sanierung/Erweiterung/Rückbau; Road construction: +Ausbau) |
| local | `https://ris-ki.de/ris/paper-types` | German papertype values with no rismdl doc-types counterpart (see mapping table), `notation` carries the canonical tag string |
| external | `https://ris-ki.de/ris/{doc-types,rel-types,grounding-keys,access-levels,organization-classes}` | rismdl schemes referenced by URI (sync resolves against the shared `ris` DB / rismdl TTL for parity) |
| external | the 5 registered ontologies | Schema.org, SKOS, DCAT, DC Terms, ORG — registered verbatim from rismdl's registry (same URIs/titles) |

Mappings: reuse rismdl's existing rows only (`Tag→dcterms:subject`, `Qualifier→skos:broader`, `Motion→schema:ProposedObject`, `Information→…` etc.); riski adds **no new `schema_mappings` rows** because rismdl's convergent seed would prune them.

*Headline mappings (concept-level)*: `doc-types#Motion closeMatch paper-types#Antrag`, `doc-types#Information closeMatch paper-types#Informationsvorlage` — carried as local `Mapping` entries whose *source* targets are local concepts, so nothing new lands in the shared `schema_mappings` table.

### D3 — Assignment store: relation-style rows, compatibility view
Single table `tag_assignments` in `riski_agentic` following rismdl's relation model:

```
tag_assignments(id, uid UNIQUE, reltype CHECK IN ('Tag','Qualifier'),
                from_uid VARCHAR(300),          -- '{table}_{sid}', e.g. file_24623
                from_oparl_key VARCHAR(500),    -- direct join anchor for consumers
                concept_uri VARCHAR(300),       -- e.g. https://ris-ki.de/ris/file-tags#Mobility
                qualifier_uri VARCHAR(300) NULL,-- set on 'Tag' rows when grounded
                scheme_uri VARCHAR(300),
                source VARCHAR(32) CHECK IN (_VALID_SOURCES ∪ {'sysone','llm-kg'}),
                confidence REAL NOT NULL DEFAULT 1.0,
                created_at)
```

- `from_uid = {item_table}_{sid}` documents the endpoint rismdl-style (polymorphic, no FK, uid rule documented; riski does NOT adopt rismdl's `uid_counter` allocation — ids already exist as sids).
- A `Tag` row with `qualifier_uri` set is the unit "tag + qualifier" (max one qualifier per tag assignment, matching today's `file_tags.qualifier` semantics; `doc_qualifiers` multi-row capability is preserved by allowing additional `Qualifier`-reltype rows only for verifier/evidence use — the tagger writes at most one).
- Pair validation at write time: `concept_uri` must be a file-tags concept; `qualifier_uri` must be a tag-qualifiers concept whose broader = the tag concept (registry helper, mirroring `validate_grounding_facts` strictness). No DB-level FK possible for URIs — enforced application-side, same as rismdl validates grounding keys.
- `File_tags`/`File_tags_assoc` stay as tables (addon data), and a compatibility **view** `file_tags_assoc_compat (oparl_key, tag, qualifier, scheme, source, confidence)` serves existing consumers; `TagManager` reads/writes are re-pointed to the new store behind the same API.

*Implementation refinements (as built):* a `tag_concept_labels` map (uri → label/kind/parent) resolves concept URIs to exact tag strings in SQL; assignment rows carry both `scheme_uri` (registry) and `scheme_label` (caller-level name, legacy names preserved) so legacy scheme filters keep working; per-item mirror tables remain write-through for non-frozen item tables while `File`/`Paper`/`AgendaItem` are frozen (mirror bypassed; calls raise unless `store_only=True`), and store queries scope to items existing in the bound item table (reproduces the per-table legacy semantics).

*Why not fully clone rismdl's `relation` table name/shape*: riski has item tables (Paper/AgendaItem/File) with `sid`/`oparlKey`, no `document` rows keyed by rid; a faithful-but-adapted table avoids a dual uid space. Same reasoning as `kg-postgres-store` (native sids + oparlId retained for cross-checking).
*Alternative considered*: keep per-item `_tags_assoc` tables and only rename schemes — rejected: that is the split being consolidated.

### D4 — Migration mapping: direct matches vs extra work

**Direct matches (mechanical, pure rename/relayout):**

| Current | Target | Notes |
|---|---|---|
| kg topic tags, 23 tag strings + German descriptions (`file_tags` in yaml/SQLite) | `file-tags` concepts, reltype `Tag` rows | 1:1; strings preserved as prefLabel |
| kg qualifiers, 9 (tag, qualifier) pairs + descriptions | `tag-qualifiers` concepts with broader→tag; `qualifier_uri` on the Tag row | 1:1; pair semantics identical to the SQLite PK |
| Qualifier gating rules (only when parent tag fired; Ausbau only Road construction) | registry broader structure (identical consequence) | code condition replaced by pair validation |
| per-row `source` ∈ {papertype, oparl-keyword, name-regex, llm, manual, sysone, llm-kg}, `confidence` | same columns on `tag_assignments` | unchanged values |
| SQLite `doc_qualifiers` FK pair rejection (`rejected_qualifiers` stat) | write-time pair validation | behaviour preserved incl. the stat |
| `kg-topic` scheme tags in `File_tags_assoc` | `Tag` rows, scheme_uri = `https://ris-ki.de/ris/file-tags` | kgMigrate retargeted |

**Direct matches needing a mapping decision (closeMatch, both sides kept):**

| Current tag (document-type scheme) | rismdl doc-types concept | Work |
|---|---|---|
| Antrag, Anfrage, Änderungsantrag, Beschlussvorlage, Ergänzungsantrag | `doc-types#Motion` | closeMatch mappings, prefLabels German |
| Informationsvorlage | `doc-types#Information` | closeMatch |
| (regex over meeting docs: Tagesordnung, TOP) | `doc-types#Agenda` | closeMatch on Tagesordnung only |
| `Haushalt` (papertype pass) | `doc-types#Information` | closeMatch: genre = information/informational disclosure, subject = budgetary planning (Titelhaushalt THH codes stay derivable from `Paper.data`); budget planning as recurring-item home is rismdl's `Recurrent` reltype (explicitly its budget-planning example) — Recurrent rows are future scope, the closeMatch carries the genre today |
| `Offenlage` (papertype pass) | `doc-types#Result` | closeMatch: publication of results from non-public meetings — the same result/decision-publication genre as a Beschluss result document |
| Protokolle | `doc-types#Report` | closeMatch confirmed: protocols/results-of-session documents are reports |

**Extra work (no direct rismdl counterpart):**

| Current | Gap | Approach |
|---|---|---|
| name-regex/llm structural tags without a doc-types counterpart: `TOP`, `Vorlagen`, `Anlagen`, `Beschlüsse`, `Bebauungspläne`, `Bekanntgaben`, `Mitteilungen`, `Bauanträge`, `Prüfung`, `Bürgerfragestunden`, `Jahresabschluss`, `Abstimmungen`, `Finanzen`, `Satzungsänderung`/`Satzungen`/`Satzung`/`Satzungsvorlage`, `Bericht`/`Berichte`, `Verträge`, `Vergabe`, `Vereinbarungen` | structural filename/genre categories, not document types | keep in `paper-types` as-is; candidates for later deprecation, not mapped now |
| Singular and plural tag strings coexist (`Antrag`/`Anträge`, `Anfrage`/`Anfragen`, `Bericht`/`Berichte`, `Satzung` family; papertype pass yields singular, regex/llm yields plural) | two spellings of one concept | ACCEPT both as-is: no folding — singular and plural forms are each registered as paper-types concepts and the llm allowlist gates on the registered set (both forms pass); legacy rows keep their original string |
| ungated llm singletons: `unverständlich`, `Spam`, `Wirtschaft`, `Umwelt`, `Projekte`, `Bildungspolitik` (1 row each) | not vocabulary values — un-gated LLM output | do NOT register; add a registry-gated allowlist to the llm pass so future out-of-vocabulary outputs are dropped |
| Multilingual mismatch (German tags vs English doc-types prefLabels) | vocabulary language field | schemes carry `language`; closeMatch bridges, no relabeling |
| `Work/Labour`, `city development`, `smart city` (non-ASCII-URI / odd-cased tag strings) | URI fragments must be stable | fragment = ASCII-normalized name (`WorkLabour`, `CityDevelopment`, `SmartCity`); prefLabel keeps the exact string |
| kg statements → rismdl grounding contract | two-stage request/response field bags vs one 15-key facts object per document | adopt `grounding-keys` scheme + `validate_grounding_facts` semantics; fold per rismdl's KG_FIELD_TO_KEY (requested_action+planned_action→action, involved_cost+expected_cost→cost, expected_benefit+intended_impact→impact, result/outcome/response_type→outcome, action_actor+action_executor→actor, …); link stage is NOT grounding (→ future relation rows) — validated facts emitted now, `Grounding` population deferred |
| confidence semantics (0..1 scalar row value vs rismdl facts.provenance.confidence) | two confidence notions coexist | keep row-level confidence for assignments; facts.provenance.confidence reserved for grounding |

### D5 — Sync and drift checking with the shared `ris` DB
One module (e.g. `src/schema/sync.py`) with two commands:
- `push`: upsert riski's local schemes/concepts + the 5 ontology registrations into the shared `ris` DB vocabulary tables (same idiom as rismdl's seed: `ON CONFLICT (uri) DO UPDATE`; **never** `DELETE`, never touch `schema_mappings`). Rows rismdl already manages (5 schemes, 36 concepts, 5 ontologies, 53 mappings) are compared and reported, not rewritten.
- `check`: drift report local registry ↔ `ris` DB tables (and optional `--rismdl-registry ../rismdl` import for repo-level parity); exit non-zero on drift — the same discipline as rismdl's `test_ris_schema.py` parity tests.
Credentials reuse the existing `src.db` path (same host/user; the `riski` role owns the `ris` schema there, so writes are possible).

### D6 — Flow wiring
- `kgTagSchema.seed()` reads concept definitions FROM the registry and regenerates the yaml (yaml becomes derived, registry is the source — direction reversed from today).
- `kgTagSystemOne` unchanged logic; qualifier validation of its SQLite writes keeps working as-is (SQLite store untouched); authoritative pair validation happens when rows land in `tag_assignments`.
- `kgMigrate` retargeted: kg-topic rows land as `Tag`/qualifier rows in `tag_assignments` (dry-run/default semantics and verification gates preserved per `kg-postgres-store`).
- `pgCategorise` writes via the new store with scheme_uri references; precedence/coverage logic unchanged; `pgCoverage` reports by scheme_uri.
- Prompt registry ids and instruction texts unchanged (`centralize-llm-instruction-prompts` untouched).

### D7 — Optional external counterpart fields on documents (empty for now)
Documents (the `File` table, riski's document carrier) MAY carry optional fields `ext_name` and `ext_url` for external related information — e.g. a spreadsheet in the city's open data portal that is a counterpart of a Haushalt document, or any other external resource tied to a document. Both fields are nullable, have no default population source in this change, and stay empty until a dedicated population step exists; the documentation describes their intended use and the external anchoring (`dcterms:relation`, in line with rismdl's vocabulary where relations carry the external reference). This is document-level metadata, deliberately not a tag: it attaches to the document, not to an assignment. Rismdl-side, a populated URL would map as `dcterms:relation` / `dcat:Distribution`-style linkage without schema changes.

*Why columns on `File` rather than a link table*: the requirement is name + URL with at most one counterpart in mind for now; columns keep it queryable and additive. A future multi-counterpart need would graduate to a `file_external_refs` table without touching the columns.

## Risks / Trade-offs

- [rismdl seed prunes unexpected shared-table rows] → riski's `push` writes concepts/schemes/ontologies only (upsert, no delete) and adds no `schema_mappings` rows; `check` runs in CI to detect pruning early.
- [Two vocabularies drift silently (riski local vs rismdl/ris DB)] → `check` drift report + non-zero exit; pipeline stages that mutate vocabulary call `check` first.
- [Consumer breakage from scheme rename (`kg-topic`/`document-type` → URIs)] → compatibility view + dual-write transition window; consumers switch to the view first, direct-table reads deprecated.
- [URI fragment vs tag-string identity bugs (casing, slashes)] → fragment = documented ASCII fold; parity test asserts `concept_uri(pref_label)` round-trips for all 23 tags + 9 qualifiers.
- [Lossy qualifier cardinality when merging legacy rows] → migration keeps one qualifier per (doc, tag) exactly as today (`file_tags` PK) and copies rejected `doc_qualifiers` extras into `Qualifier`-reltype evidence rows rather than dropping them.
- [Write access to shared `ris` DB unavailable in some environments] → `push` is optional at runtime; riski functions fully from its local registry/tables; `check` degrades to a warning.
- [Migration double-counts rows on re-run] → upsert keyed on `(from_uid, reltype, concept_uri)`; row-count verification gates as in kgMigrate.

## Migration Plan

1. Land registry + sync module with parity tests (no behavior change).
2. Create `tag_assignments` + uniqueness/constraints + compatibility view (additive DDL).
3. `push` file-tags/tag-qualifiers/paper-types to `ris` DB vocabulary; run `check`.
4. Backfill: migrate `File_tags_assoc` (both schemes) and kg-topic/qualifier data into `tag_assignments` with dry-run default, apply flag, count verification (kgMigrate contract).
5. Retarget writers (pgCategorise, kgMigrate) and readers (coverage, topic routing) to the store/view; keep `File_tags_assoc` frozen as read-only legacy.
6. Reverse kgTagSchema.yaml derivation direction; adopt grounding validation in kg statements emission.
7. Rollback: legacy tables remain intact through step 6; dropping the new tables/view restores prior behavior deterministically.

## Open Questions

None. (Singular/plural folding was resolved: both forms are accepted and registered; see D4.)
