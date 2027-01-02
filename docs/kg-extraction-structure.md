# Knowledge Extraction — Code & Content Structure

> **Status: 2026-12-02 (v1)** — maintained as a dated snapshot; refresh
> instructions at the bottom ("Updating this document").
>
> **Terminology (owner 2027-01-02)**: `kg` = **knowledgeGrounding** (statement-grounding
> pipeline: verified `paper×meeting` facts + verdicts). The historical label
> "knowledgeGraph" matches the RETIRED full-graph idea (SKids/RDF triplestore in
> `utils/kg/`) only — the shipped system is NOT an entity-level graph; item
> interconnections live in `kg_pair_links`/tag co-occurrence/the network graph
> view. Use "grounding" (not "graph") whenever describing this layer.
>
> Scope: the knowledge-extraction layer (`src/kg/`, kg_* stores, kg
> surfaces in API/update/frontend). Answers: what code exists, in which
> region, how advanced it is, and how it participates in the regular
> update mechanism and the API.

## TL;DR

Knowledge-extraction started as a **full knowledge graph** idea
(SKids/RDF triplestore, semantic triples, ontology mapping over OParl).
That triplestore module (`utils/kg/` + its PostgreSQL tables) was
**retired 2026-11-19** after an orphan-table analysis proved nothing
consumed it. What replaced it — and what is now the de-facto architecture
— is a **statement-grounding pipeline**: LLM-extracted, cross-checked
facts about "paper × meeting" pairs, stored in typed `kg_*` tables and
consumed by the API as *grounding evidence*: grounded summaries, related
documents, follow-up questions, topic chips and a topic-focus retrieval
boost.

Grounding-first is the coherent, feasible path the system actually
follows today. Graph semantics survive only in three lightweight forms:
linear pair links (`kg_pair_links`), tag co-occurrence for related
documents, and a single-hop tag→retrieval boost. A true entity-level KG
(persons/organizations/relations, SPARQL-style queries) is **not
implemented and not planned**; the retired module's ideas remain
documented in `utils/kg/risKg-ideas.md` (ontology landscape: DCAT-AP,
GND, ORG, FOAF).

## 1. Concept history (why the code looks like this)

| Phase | Approach | State |
|---|---|---|
| 1. Initial "risKg" idea | SKOS-based vocabularies, `semantic_triples` table, LLM query-plan → SQL/CTE translation, OParl→RDF migration | **Retired 2026-11-19**: Python code removed, 7 tables + 2 materialized views dropped from `riski_agentic` (archive dump: `/mnt_ai/data/riski/snapshots/kg_orphan_tables_2026-11-19.dump`). SQL artifacts + rationale kept under `utils/kg/`. |
| 2. Grounding pipeline proposal | "kg-pre-pipeline": identify paper×meeting pairs, attach documents, extract per-field statements | Realized in `src/kg/` stages (see region map). |
| 3. App consumption | Reuse the extraced statements *inside the search/QA loop* (grounded summary, related docs, follow-ups, chips) | Realized 2026-11 (change `kg-app-integration`). |
| 4. PG-native store | Move the SQLite prototype store into `riski_agentic` as the typed `kg_*` layer | Realized (change `kg-postgres-integration`), and the CUTOVER is complete (change `kg-store-postgres-cutover`, 2027-01): the kg stages write the pg layer DIRECTLY — no SQLite write source remains; the retired file is consumed only through the legacy backfill (`kgMigrate --import-sqlite`). |

Key decision documents: `docs/kgpre-pipeline-proposal.md`,
`docs/pg-orphan-table-analysis.md` (why the triplestore died),
`docs/kg-migration-postgres-proposal.md`, `docs/kg-tag-interplay-analysis.md`.

## 2. Region map — what code belongs where

### Region A — Extraction pipeline (batch, writes the PostgreSQL kg layer)

Run manually per stage; resumable; each stage skips already-done items.

| Module | Purpose | Maturity |
|---|---|---|
| `src/kg/kgVocab.py` | Load `config/kg_vocabulary.yaml` (topics, outcome anchors, roles, qualifiers) — single source of truth shared with tags/vocabulary config | stable, production |
| `src/kg/kgStore.py` | Typed store over the kg layer of `riski_agentic` (`kg_pairs`/`kg_pair_documents`/`kg_pair_links`/`kg_statements`/`kg_crosschecks`/`kg_file_meta`/`kg_groundings`/`kg_ingestion_runs`): cached oparl-key → sid resolution, upsert-only writes with `lock_timeout 10s`, stage cursors (`record_stage_run`), grounding materialization, unified-store tag publisher; DDL self-provisioning (`ensure_ddl` — the kg stages self-heal the schema). Legacy: `SqliteStore` = the retired SQLite prototype store reader (the backfill's source; backup-API/rotation retired with the kpost rule — the kg layer is inside the pg snapshot instead). | stable (change kg-store-postgres-cutover) |
| `src/kg/kgIdentify.py` | Stage 1: discover request/response document pairs from OParl (`pair_key`, resumable set-diff) | stable |
| `src/kg/kgEscalate.py` | Tier-2/3 pair identification escalation (longer pairs, different signals) | stable, exercised |
| `src/kg/kgChains.py` | Reconstruct item history chains → `pair_links` (prev/next, linear). The only "graph-ish" stored structure | small (117 LOC), stable |
| `src/kg/kgProtocols.py` | Attach verified meeting protocols as response documents | stable, OCR-gated |
| `src/kg/kgAbstimmung.py` | Attach per-TOP ballot screenshots (`Abstimmung%`) to pairs | stable, OCR-gated |
| `src/kg/kgAuthors.py` | Attribute authoring party (fraction/administration) of request documents | stable |
| `src/kg/kgStatements.py` | Stage 4: extract per-field request/response statements (LLM, cloud models) | stable |
| `src/kg/kgCrossCheck.py` | Round-trip fact cross-check → verdicts (D12/D14 loop, tiebreak prompt) | stable |
| `src/kg/kgFlagFailures.py` | Field-level failure flags / `_flagged` notes (QA hardening; blanked values are non-groundable) | stable |
| `src/kg/kgTagSystemOne.py` | One-call SystemOne topic tagging per document (23 ris-ki topics + qualifiers) | stable |
| `src/kg/kgTagSchema.py` | Author/seed the tag schema | stable |
| `src/kg/kgTune.py`, `kgModelSelect.py`, `kgStats.py`, `kgStatus.py`, `kgExport.py` | Tuning/diagnostics: cross-check diagnosis, model comparison, stats report, console status, JSON export | tooling |

### Region B — Legacy backfill tool (SQLite → PostgreSQL, one-off)

| Module | Purpose | Maturity |
|---|---|---|
| `src/kg/kgMigrate.py` | `--import-sqlite` legacy backfill: full-fidelity import of the retired store (real `pairs.status`/`pre_stage`, statement doc-level rows resolved to `file_sid`, verify_note overwrite) with the cutover gates — source-scoped per-table counts, per-status distributions, and the frozen golden sample (`results/kg_backfill_golden_sample.json`, ≈10 statement-bearing pairs, deterministic selection, field-by-field comparison) | complete, live-verified (see `docs/kgMigrateKnit.md` runbook); NOT a chain phase anymore |
| `scripts/kgUpdateVerify.py` | Snapshot-backed dry-run/verify of the *whole kg phase chain* (pg_dump → identify…migrate → PG baseline delta → markdown report). Proves the stages compose in the update-workflow phase pattern | complete, 9/9 phases verified live (2026-11-20); NOT yet a scheduled update stage |
| `scripts/test_kg_api.py` | End-to-end API exercise incl. kg fields | tooling |

### Region C — App/runtime API surfaces (read PG, no SQLite)

| Module | Purpose | Maturity |
|---|---|---|
| `src/kg/kgQueries.py` | Read access to `kg_*` PG layer for the app: `statements_for_papers` (grounding), `related_by_tags` (≥ 2 shared file-tags), `topic_focus_for_query`; grounded content is the **response stage only** (kg-grounding-priority) and informative pairs are filtered out at read time. Tag reads go through `file_tags_assoc_compat` (scheme `file-tags`) since adopt-rismdl-tag-schema | stable |
| `src/kg/kgFollowups.py` | Sealed-state conversation tokens (HMAC), thread bookkeeping (`new_thread`/`advance_thread`/`effective_query`), LLM follow-up question generation (grounded in response statements only) | stable, live |
| `src/kg/kgRemote.py` | Ollama/cloud model client for the kg pipeline (extraction side) | production for extraction only |
| `src/search/apiServer.py` | kg enrichment hooks: `_kg_enrich` (related + followups + clarification) in `/search` and `/ask`; `/followup` endpoint; thread turns/chips | stable |
| `src/search/pgResultSummarizer.py` | `_grounding_entries()` (response-stage selection; flagged fields excluded) + prompt blocks + the cataloged `kg-grounding-priority-rule` section (no-contradiction guarantee) on BOTH call paths + `grounding=kg-StatementLayer/pairs=N` footer statement + per-file `grounding {pair_id, fields}` client payload | stable |
| `src/search/graphModel.py` | `/expand` File nodes carry the same `grounding` payload (`_attach_file_grounding`, best-effort) | stable |
| `src/search/pgTimeline.py` | Topic-focus boost from kg queries (×1.2 on documents carrying the focus tag; non-destructive) | stable |

### Region D — Frontend

| Component | Purpose |
|---|---|
| `app/src/components/RelatedDocsList.vue` | Related-document list (download links, shared-tag tooltip) |
| `app/src/components/FollowupChips.vue` | Follow-up question chips (≤ 5), click round-trips sealed state |
| `app/src/components/FactsPopover.vue` | "Fakten" button + popover per grounded file row (client-side, no extra fetch; change: kg-grounding-priority) |
| `app/src/components/RelatedHintsCard.vue` | Renders clarification options (`{mode: "options"}`) and chips |

### Region E — Retired / history

`utils/kg/` — Apache-Jena-era SQL snapshots, ideas notes
(`risKg-ideas.md`: OParl-as-RDF analysis, DCAT-AP/GND/ORT recon), schema
docs for the dropped tables. Reference only; data lives in an
`/mnt_ai/data/riski/snapshots/` dump.

## 3. Data stores

| Store | Role | Notes |
|---|---|---|
| `results/kg_statements.sqlite` (retired 2027-01, kept on disc = cold evidence) | Prototype extraction store = pre-cutover write source; nothing writes or reads it in the active pipeline (legacy backfill only); keys (pair key composites, doc urls) swapped web1 → web2 on 2026-12-02 after the OParl endpoint migration (`docs/kgMigrateKnit.md`); backup `results/kg_statements.sqlite.bak-web1-2026-12-02` | 8,301 pairs / 15,400 statements / 52,912 kg-topic tags / 8,094 cross-checks (7,708 passed) as of 2026-11-19 (per `docs/kgStatus.md`) |
| `riski_agentic` PostgreSQL `kg_*` tables | **Normative read store** for the app: `kg_pairs`, `kg_statements`, `kg_groundings` (one validated per-pair grounding record, `kg-tuning-import`), `kg_file_meta`, `kg_pair_documents`, `kg_pair_links`, `kg_crosschecks`, `kg_ingestion_runs` | `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` are retired to `tag_retired` (change `kg-tuning-import`; the registry + `tag_assignments` store carry tags/qualifiers) | upsert-loaded by `kgMigrate --apply`; `kg_ingestion_runs` stage cursor mirrors `oparlUpdateRuns` semantics |
| `config/kg_vocabulary.yaml` | Controlled vocabularies (topics, outcome anchors, party variants, qualifiers, results) | shared by tags, stats, chips |
| `config/instruction_prompts.json` | All extraction/verification/follow-up prompt texts (`kg-statement-*`, `kg-contradiction-*`, `kg-tag-*`, `kg-followup-questions`, …) | registry documented in `docs/prompt-registry.md` |

## 4. Update-path integration (how extraction fits the update cycle)

**Current state: the regular update does NOT run the kg stages.**
`src/update/oparlUpdate.py` (OCR → chunks/embeddings → summaries →
teasers → geo → category tags → PII mirrors → protocol classification)
has **no kg hooks**.

Instead:

1. **Manual chain** — an operator runs the stages (or
   `scripts/kgUpdateVerify.py`, which wraps snapshot → identify → chains
   → protocols → abstimmung → statements+crosscheck → tags → migrate →
   verify → report). Idempotent by construction (set-diff identify,
   skip-already-tagged, upsert migrations).
2. **Cursor** — `kg_ingestion_runs` records per-stage last status/count;
   verification compares PG counts against the previous baseline
   ("residue picked up next apply").
3. **Deferred wiring** — hooking the kg phases into the real update
   orchestrator is deliberately deferred to the `unified-update-pipeline`
   change; the verify script's phases are meant to port 1:1
   (`scripts/kgUpdateVerify.py` header, task note in
   `docs/kgStatus.md`).
4. **Dual-store caveat** — until the orchestrator wiring lands, SQLite
   remains the write target and PG is refreshed via `kgMigrate --apply`.
   This is the one operationally sensitive part of the design
   (`docs/kgMigrateKnit.md`: "critical while the SQLite bulk keeps
   appending").
5. **Tag integration** — migrated kg topics land in the unified
   assignment store `tag_assignments` (registry `file-tags` scheme,
   sources `sysone`/`llm-kg` in `_VALID_SOURCES`, no DDL; legacy tag
   tables are frozen read-only and retired to schema `tag_retired`,
   change: adopt-rismdl-tag-schema). Re-classification must `DELETE`
   the `file-tags` scheme assignment rows first
   (`docs/kg-tag-interplay-analysis.md`).

## 5. API-path integration (what /search, /ask, /followup see)

All app surfaces read **PG only** (`kgQueries`); conversation state is
sealed-stateless (no server-side conversation table).

| Endpoint | kg participation |
|---|---|
| `POST /search` / `POST /ask` | `_kg_enrich`: `related_by_tags` documents, `generate_followups` (only for follow-up turns), clarification mode (short + multi-cluster query → cluster chips, sealed state), 5 kg-topic chips on under-specified requests; topic-focus boost inside recall (×1.2 on `file-tags`-tagged files). Gremium slot options are *not* kg (they query OParl tables directly). |
| `POST /followup` | Open sealed state (tamper→400, expiry→fresh), thread follow-up semantics, statements of prior top-docs as grounding, related docs, fresh follow-ups, re-sealed token |
| `POST /summarize` | Statement-grounded prompt per grounded document ("Extrahierte Fakten" blocks; flagged fields excluded unless `__unsicher`) + `grounding=kg-StatementLayer/pairs=N` in the provenance footer when ≥ 1 doc grounded |
| `POST /timeline`, `POST /graph` | **Not kg** — built from OParl association tables (`pgTimeline.graph_stage`); kg only touches candidate *scoring* upstream |

## 6. Maturity & quality snapshot (2026-12-02)

- **Unit tests**: `src/tests/test_unit_kg_{authors,chains,crosscheck,escalate,protocols,queries,store,vocab}.py` + `test_unit_kgFollowups.py` + `test_unit_pgResultSummarizer.py` (grounding blocks, footer); full suite is the pre-archive gate.
- **Live e2e**: 4-feature walkthrough verified during `kg-app-integration` (related docs, grounded summary, topic focus, chip → grounded follow-up); `scripts/kgUpdateVerify.py` 9/9 phases ok, PG delta 0 on the converged store.
- **Result quality anchors** (2026-11-19, `docs/kgStatus.md`): 8,301 pairs, 15,400 statements, 8,094 cross-checks with 7,708 passed ≈ 95.3 %; SQLite/PG counts verified identical at migration gates.
- **Docs**: per-stage documentation under `docs/kg*.md` (kgIdentify,
  kgStatements, kgCrossCheck, kgChains, kgProtocols, kgAuthors,
  kgMigrateKnit, kgStatus, kg-integration-flow), all English, kept in
  sync by the spec-driven change workflow.

## 7. Findings & open gaps

0. **Pairing has a structural coverage ceiling (~52 % of files).** Pairs
   form only for request-class papers (beschlussvorlage, antrag,
   anfrage, aenderungsantrag → their decision/response documents;
   `config/kg_vocabulary.yaml → papertypes`). 27 747 of 53 590 PG files
   are pair-attached; informative documents (informationsvorlage) pair
   only as response documents (68 pairs / 257 files) and are otherwise
   deliberately outside pairing. Feedback-log reality check
   (log/feedback.json, 2026-12-02): 35 of 50 distinct fed-back document
   keys sit in the pair store — above the ceiling because user
   questions concentrate on request/decision documents.
   Grounding consumes **response-stage statements only** (change:
   kg-grounding-priority) and skips informative pairs at read time —
   the informative docs stay listed documents / related-doc add-ons.

1. **Grounding over graph is the right call for feasibility.** The
   triple store needed a consuming query layer that never materialized
   (`docs/pg-orphan-table-analysis.md`); the statement layer, by
   contrast, has one consumer per feature already in production.
2. **"Graph" content today is deliberately shallow**: linear
   prev/next pair links, tag co-occurrence edges computed at query time
   (not stored), single-hop topic_boost. No entity nodes (persons,
   organizations) and no relation typing beyond pair lineage.
3. **Update-cycle integration is the main structural gap**: extraction
   is operator-triggered; the scheduled update never refreshes the kg
   layer. The `kgUpdateVerify` phase registry makes the eventual port
   mechanical, but a schedule + freshness policy still needs a decision.
4. **Dual-store drift risk exists until SQLite retirement**: anything
   that writes SQLite between `--apply` runs is invisible to the app.
   Consider making `kgMigrate` the only writer (PG-direct) once the
   orchestrator wiring lands.
5. **Prompt-catalog is the integration glue**: every extraction call is
   prompt-id+call-id logged (`docs/prompt-registry.md`), which makes
   model swaps (kgTune/kgModelSelect) auditable — keep that discipline
   when models change.
6. **If a real KG is ever revisited**, the retired module's archived
   schema + `utils/kg/risKg-ideas.md` (reuse DCAT-AP/GND/ORLO instead of
   inventing) are the starting point; the pragmatic intermediate step
   would be stored relation rows (document↔topic, pair↔pair typed edges
   beyond prev/next) in PG, not a triplestore.

## Updating this document

Refresh on material changes: new/renamed `src/kg` modules, changes to the
update wiring (orchestrator hooks), new API surfaces, a SQLite→PG writer
migration, or changed store stats.

Steps: (1) re-read §2–§4 against `ls src/kg`, `ls src/update`,
`grep -rn "from src.kg" src/search src/update`, `git log --oneline -10 -- src/kg`;
(2) re-verify PG table list
(`SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'kg%'`);
(3) pull fresh counts from `docs/kgStatus.md` or a `kgMigrate` verification
run; (4) bump the status header date and adjust maturity column entries.
