# riski — Ratsinformationssystem erklären

<a href="LICENSE">
  <img src="Lizenz-Badge-PSL-1.3.png"
       alt="License: PSL-1.3 — Permissive Software License with AI Notice"
       height="48">
</a>

**riski** makes the Karlsruhe [Ratsinformationssystem (RIS)](https://web2.karlsruhe.de/ris/oparl) — the city council's OParl open-data portal — searchable and explainable. It downloads the council's OParl data (meetings, agenda items, papers, files, consultations), imports it into a PostgreSQL database with a typed, relationally-linked schema, enriches it (LLM summaries and teasers, tags with provenance, geographic references, vector embeddings, protocol/vote extraction, knowledge-graph statements), and serves it as hybrid semantic search with intent routing, query-guided German answers, timeline, network graph and map views — via a FastAPI backend and a Vue 3 web app.

## Goals, AI usage and risks

- **Goal**: a public explainer over council business — *ask a question in German, get a grounded answer with the supporting documents* — not a raw portal mirror. QA strength (question → evidenced answer) plus exploration views (timeline, graph, map).
- **AI usage**: LLMs are a runtime component (summaries, teasers, OCR, embeddings, intent decoding, kg statement extraction) through the shared OpenAI-compatible `src/remote` layer — fully local operation (llama.cpp / ollama) as well as hosted APIs are supported. The codebase itself is developed with heavy assistance from AI coding agents (opencode); the whole change history lives in `openspec/`.
- **Risks**: the system is classified as **limited-risk under the EU AI Act** (Art. 50 transparency obligations) — see `docs/ai-transparency.md`. Implemented mitigations: visible AI-generation markings on every summary (also in the PDF export), a "KI & Risikoeinstufung" section on the home page, a per-summary feedback channel (`POST /feedback`), PII name masking at storage level (`File_chunks.text_pii` / `File.teaser_pii` mirrors) plus a summarizer-level guard, and evidence-grounded prompting with per-document inclusion verdicts. Limits: name masking is best-effort on unstructured text, and generated summaries can still err — every answer names its documents and prompts the user to read them.
- **License**: [PSL-1.3](LICENSE) — a permissive license that explicitly accommodates AI-generated material: it licenses the software even where AI-generated content may sit in a copyright grey zone, requires only notice preservation, and disclaims warranty for exactly those parts.

## Architecture

Four pipeline stages on two shared layers (`src/db` — central DB access with role caching and upsert helpers; `src/remote` — central model access `chat()` / `embed()` / `ocr()` with retry/back-off):

| Stage | What it does |
|---|---|
| **Acquire** (`src/update/oparlUpdate`) | Incremental OParl crawl (JSON + PDFs) using `modified_since` with capability fallback, per-page filter validation, run-state bookkeeping in the DB. |
| **Import** (`src/update/pgGen`) | Schema generator: detects entity types, relationships and scalar columns from the observed JSON; creates main + association tables and imports additively (upserts on `oparlId`, newer `modified` wins). New OParl fields never require a rebuild. |
| **Enrich** (`src/update/*`) | OCR (Mistral backend), chunk + embed documents, (re)generate summaries and teasers, geo references (streets/districts) with a two-layer noise gate, category tags with provenance, protocol classification + result extraction, PII-masked text mirrors, kg statement/topic layer. |
| **Search & serve** (`src/search/*`) | Hybrid multi-signal search with facets and match provenance, intent-routed QA (`/ask`), query-guided German summaries grounded in the verified response-side statement layer (authoritative baseline with a no-contradiction prompt rule; a "Fakten" popover shows the extracted facts per document), timeline/graph/geo serialization, FastAPI server (`src/search/apiServer.py`). |

## Setup

1. **Database**: PostgreSQL with `pgvector` and `pg_trgm`. One-time superuser bootstrap: create the `riski` role (`CREATEDB`), the database it owns, then `CREATE EXTENSION vector` (superuser while on pgvector 0.8.x; ≥ 0.10 is trusted) and `pg_trgm` (trusted, owner can do it).
2. **Credentials**: git-ignored `src/private.py` with `DB_USER`, `DB_PWD`, `DB_HOST`, `DB_NAME`, optional read-only `RO_USER`/`RO_PWD`, and model endpoints (`EMB_*`, `SUMMARY_*`, `OCR_*`). `DB_*` / `POSTGRES_URL` / `CHAT_*` / `EMBED_*` env vars work too (env wins over `private.py`).
   **Mistral reasoning models** (`src/remote`, ported from ../datencafe): `mistral-5*` model ids on a Mistral chat endpoint never receive an explicit `temperature` (the API refuses it with code 3051 — sampling is controlled by `reasoning_effort`); a bounded 3051 retry (payload then stays temperature-free) and typed-block answer flattening remain as safety nets, and an optional `REASONING_EFFORT` (private.py / env `REMOTE_REASONING_EFFORT`, enum `none|minimal|low|medium|high|xhigh|max`) is forwarded to Mistral endpoints only.
   **Local ollama embedding + API-restart warmup** (change: restart-api-preload-ollama-embed): when `EMB_URL` pins a *localhost* ollama endpoint, `scripts/restart-api.sh` leaves the configured model resident before uvicorn starts (`python3 -m src.remote.ollamaPreload`) — non-local URLs (cloud APIs, remote/shared ollama servers) and non-ollama loopback services are skipped with one line and zero load traffic, an already-resident model is left untouched (`/api/ps` match), and only a non-resident model is loaded via the native `/api/embed` carrying a `keep_alive` lease; every failure prints one warning line and the restart continues. Knobs (config-anchored, single source `config/instance.yaml.template`): `remote.ollama_preload` (default on), `remote.ollama_preload_timeout` (s, 120), `remote.ollama_keep_alive` (default `"-1"` = pin in memory; `5m`/`24h` forms accepted), env aliases `RISKI_OLLAMA_PRELOAD` / `RISKI_OLLAMA_PRELOAD_TIMEOUT` / `RISKI_OLLAMA_KEEP_ALIVE`. Runbook: a `model not found` load warning means `ollama pull <model>` on that host.
   **Person-privacy keys** (change: person-privacy-port): the shared RSA pair with rismdl at `~/.ris-keys/` — cron/update + API server need `PERSON_NAME_PUBLIC_KEY` (import) and `PERSON_NAME_PRIVATE_KEY` (masking vocabulary, PII guard, reveal); without the private key the masking/guard layers degrade loudly (mirrors stay verbatim → configure it before the first update run). Runbook incl. fresh-pair generation: `docs/dataprotection.md`.
3. **Dependencies**: one pinned `pip freeze` per supported Python minor (each includes the spaCy model `de_core_news_md` as a direct-URL wheel). Install the file matching the host's interpreter:
   - Python 3.12 (dev box / primary production): `requirements.txt` → `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`
   - Python 3.11 hosts: `requirements-py311.txt` → `python3.11 -m venv .venv && .venv/bin/pip install -r requirements-py311.txt`
   Do NOT cross-install: pins of compiled packages (numpy, blis, thinc, …) are interpreter-minor specific (first failure: `numpy==2.5.5` unresolvable on 3.11, candidates end at 2.4.6). Regenerate a freeze FROM that interpreter after dependency changes (`.venv/bin/pip freeze --exclude pip --exclude setuptools --exclude wheel > requirements-py<minor>.txt`) and verify with the unit suite (`pytest src/tests -m unit`); a consistency guard test keeps the files aligned (same package-name set; versions may differ per interpreter). Full py3.11 first-deployment flow (venv → config template → keys → `--check` → cron): `docs/deployment-py311.md`.

## Data model (PostgreSQL)

- **OParl entity tables** — `System`, `Body`, `LegislativeTerm`, `Meeting`, `Organization`, `Person`, `Paper`, `File`, `AgendaItem`, `Consultation`, `Location`, `Membership` — all keyed by `sid` / `oparlKey` / `oparlId`, with the raw record in a `data` JSONB column and the detected scalars extracted into typed columns (additive schema evolution from the observed JSON).
- **Association tables** — `<Src>__<relation>__<Tgt>` pairs with FK-backed composite PKs for every OParl relation (e.g. `File__paper__Paper`, `Meeting__agendaItem__AgendaItem`, `Paper__consultation__Consultation`). They are the graph model behind the network view and the kg pair chains.
- **Text store** — `File_chunks` (`file_sid`, `chunk_index`, `char_start`, `char_end`, `text`, `text_pii`) is the *single* text store: small documents carry their complete text as chunk 0, oversized documents are stored as heading-aware chunks; the legacy `File.content` column is retired. `File.teaser` / `File.teaser_pii` hold the one teaser per document (also for chunked documents: map-reduce over all chunks).
- **Embeddings** — `contentEmbeddings` (pgvector, unique per `oparlKey` + `chunk_index`, default 1024-dim bge-m3) at chunk granularity, and one `<Table>_name_vecs` vector table per entity for embedded names.
- **Tags** — unified assignment store `tag_assignments` in rismdl relation style (Tag/Qualifier rows over registry concept URIs with scheme/source/confidence; `file_tags_assoc_compat` keeps the legacy read shape), registry-managed vocabulary (`src/schema`, schemes/concepts synced to the shared `ris` DB; the full public vocabulary (8 schemes, 102 concepts) is also exported deterministically to the schema server at `https://ris-ki.de/ris/<scheme>` via `scripts/schemaExport.py` — see `docs/tag_vocabulary.md` and `docs/schema-server-upload.md`); derivation by `pgCategorise` (papertype backfill → name-regex → teaser-LLM escalation, registry-gated allowlist).
- **Geo** — `Street` / `District` tables carrying WGS84 GeoJSON geometries; four association tables (`__street__Street` / `__district__District`) with a `gate_status` column (`boilerplate` verdicts hide address-block noise from the map).
- **Protocols** — `File.isProtocoll` (tri-state), `protocolResult`, `protocolResultScope`; details in `docs/protocol-file-identification.md`.
- **Knowledge-grounding layer** (`kg` = *knowledgeGrounding* — historical "knowledgeGraph" naming only matches the retired full-graph idea; see `docs/kg-extraction-structure.md`: `kg_×` tables + `src/kg` build the *statement-grounding* pipeline, not an entity-graph; the lightweight item-interconnection remnants (`kg_pair_links`, tag co-occurrence, network graph view) stay separate) — `kg_pairs` (paper×meeting with verified outcomes), `kg_statements` (per-field failure flags; includes a validated rismdl-contract `grounding` stage row per pair — 15-key `grounding.facts` vocabulary with folded fields), `kg_groundings` (one grounded-facts record per pair, anchored at the response document), `kg_crosschecks`, `kg_ingestion_runs` (per-stage cursor, mirrors the `oparlUpdateRuns` pattern); kg topic tags live in the unified assignment store (registry `file-tags` scheme; the former `kg_*` tag mirrors are retired to schema `tag_retired`); see `docs/kg-integration-flow.md` and `docs/tag_vocabulary.md`.
- **Bookkeeping** — `oparlUpdateRuns` (crawl baseline/fallback visibility) and the per-File stage ledger (`File_fileStageStatus`: per stage `done`/`failed`/`empty` + reason + attempts) for resumable updates.
- **Person privacy** — person display names live ONLY encrypted in `"Person_meta"` (RSA-OAEP-SHA256 ciphertext + `algo`/`key_id`, one row per person), behind a deny-by-default FORCE-RLS gate (`app.access_level` credential; the `wiski` read-only role holds no privileges on the table). Cutover removes the `"Person".name/givenname/familyname` columns and redacts the name keys from the `data` JSONB; import encrypts, masking/guard/reveal decrypt with the private key (shared pair with rismdl, `PERSON_NAME_*` env vars). Details, trust matrix and key runbook: `docs/dataprotection.md`.

Full DDL snapshot: `docs/riski_ddl.sql`.

## Hybrid search

`/search` recalls per entity type over three signals and fuses them:

1. **Lexical** — `pg_trgm` similarity over indexed `name` columns; candidates carry `lexical_sim`.
2. **Name vectors** — pgvector cosine over the `<Table>_name_vecs` tables.
3. **Content vectors** — pgvector cosine over `contentEmbeddings` at chunk granularity; a document is recalled via its best-matching chunk (also the refiner's input).

Quoted query spans (`"die Anstoß"`) are searched as exact phrases: names containing the phrase are recalled by containment (`ILIKE`, scored by `word_similarity`), and files whose stored TEXT contains the phrase are recalled via the trgm-indexed `File_chunks.text` containment (best chunk becomes the refine input). Quoted spans are stop-term exempt, matches carry `phrase_match`/`phrase_chunk` provenance (ordered newest-first among containment hits), and the rerank override protects them. Prompt-facing stages and embeddings always receive the quote-free form; the kill switch is `RISKI_PHRASE_RECALL=0`.

Fusion uses score-normalized weighted blending (`fusion_mode: "scores"`) with tuned weights (lexical 1.5 > content-vectors 1.2 > name-vectors 0.8 in `config/instance.yaml`); `"rrf"` rank-only fusion stays available as a kill switch. Structured filters (`paperType`, year range, `AgendaItem.result`, consultation role, tags, district, organization) apply pre-fusion; results carry match-type provenance plus a facet listing for the filter dropdowns. With no cross-encoder configured (`RERANK_URL` unset), a **listwise chat rerank** surfaces reluctant matches (e.g. budget decisions buried in minutes bodies) over the top `listwise_window` (50) candidates — as up to 4 concurrent window shards (`listwise_shards: 4`, the shipped default; change ask-parallel-recall, small windows stay single-call, per-shard failure degrades to fused order, `RISKI_SEARCH__LISTWISE_SHARDS` env override) or as one call (`listwise_shards: 1`) when the chat model does not reason (model-dependent choice, measured 2026-12-29: sharding pays for reasoning models `mistral-5*`, regresses for mistral-small class; `RISKI_ASK_PARALLEL=0` also disables the parallel summary-context prewarm). A lexically-certain File always survives (`lexical_rerank_override`). Recall depth per signal: 100 → rerank window 60 → final `top_k`. Tuning guidance: `docs/search-weights.md` (kept in sync with the code by declared rule).

## Intent routing and request context (`POST /ask`)

A fast decision model (SystemOne protocol, `src/pgIntentRouter.py`) routes German questions against `config/intents.yaml`:

- `search_topic` (fallback) — hybrid search + query-guided summary.
- `ask_gremium_recent` — "was wurde im letzten Ortschaftsrat beschlossen": the gremium slot resolves to a generic body KIND (Gemeinderat/Ortschaftsrat/Ausschuss/Beirat) and the concrete body (district, topical committee) is extracted from the query text via compound containment + trigram matching against the `Organization` names/shortnames (change: generic-gremium-routing), scopes to the most recent meeting that carries documents, handles month filters, answers meeting-centric (agenda topics + session documents, direct DB queries, no graph/summary).
- `ask_decision_date` — "wann wurde X beschlossen": scopes to decision-type documents, drops future-meeting-linked docs.
- `ask_location` — "informationen zum friedrichsplatz": typo-tolerant trigram match against the street/district vocabulary, then retrieval through the geo association tables (deterministic recall); broad locations truncate newest-first with a hit-count note.

Under-specification is resolved with **slot options** (e.g. "wann war die letzte sitzung" → which body? ≤ 12 selectable options instead of a guessed search). SystemOne protocol limits apply per question (docs.greenpt.ai/systemone): EU endpoints read at most **26 options per `choice` question** — since change `generic-gremium-routing` the gremium slot carries only the 4 generic body kinds, so the production choice question is far below the limit; the chunking machinery (`SYSONE_CHOICE_OPTION_MAX`, `slot_gremium_<n>` questions merged by probability argmax in `src/pgIntentRouter.py`) stays as a safety net for larger vocabularies. 4xx bodies carry `{error, code}` naming the violated limit and surface in the fallback note. **Follow-up requests are facet amendments**: the effective query concatenates only the current topic chain (last ≤ 3 queries, 750-char cap), the routed intent stays pinned to the thread origin, up to 5 previously selected documents persist into the next response ("aus Ihrer vorherigen Anfrage"), and clarification chips are offered for follow-up turns. Person-addressing queries ("Wer …", "welche Person(en) …") are rewritten pre-retrieval to institutional targets (`config/queryRewrites.yaml`); the UI keeps showing the original question. Machine details: `docs/request-thread.md`.

## Summaries

The summary is a separate async step: `/search` returns immediately, the frontend fetches `POST /summarize` and fills the summary card. The summary is **query-guided** over document teasers in chronological order (newer documents supersede older ones), states the question, and names the key documents. Wide searches fetch off-topic documents, so the summarizer first evaluates each document against the question; the per-file verdict (berücksichtigt / nicht berücksichtigt) drives the interactive document list, and refused documents start excluded and drop out of map view. **Refine** ("Verfeinern") re-runs the summarizer on each included file's query-matched chunk; per-file include/exclude toggles re-run over the remaining set. Protocol files use a result-only branch (`protocolResult` first, fixed "please read the referenced document" wording). Every summary carries a provenance footer (model, endpoint, token usage, energy/emissions when reported) and is returned PII-guarded: person names never enter the prompt (consistent `[PERSON_n]` pseudonyms), and the output is detector-verified and deterministically redacted.

## Data update workflow

One command, cron-safe:

```bash
python src/riskiUpdate.py          # snapshot → sync → ocr → summaries →
                                   # content → teasers → geo → tags →
                                   # pii_masks → protocols → grounding
python src/riskiUpdate.py --check  # startup preflight only: create/prove all
                                   # target dirs + validate env of the selected
                                   # phases + provision the ingest-gate DDL
                                   # (sync/ocr; exit 0 = ready, problems listed)
```

- `snapshot` and `sync` are critical (run stops on failure; baseline stays put so the next run re-fetches the window); all enrichment phases are best-effort and idempotent — failed items are tracked in the stage ledger and retried next run.
- `grounding` (change: nemotron-import) runs the gated kg chain (`scripts/kgUpdateVerify.py`: snapshot → identify → chains → protocols → abstimmung → statements on the nemotron backend (`--endpoint deepinfra`) → SystemOne tags → authors → crosscheck-tune). New documents only at every layer (crawl windows; `kg_pairs` statuses; untagged-doc filter); since change kg-store-postgres-cutover the stages write the PostgreSQL `kg_*` layer directly — there is no SQLite staging store and no trailing `kgMigrate` phase (the migrator survives as the legacy `--import-sqlite` backfill only, see `docs/kgMigrateKnit.md`). ONE SNAPSHOT PER RUN (2027-01-02): in-run the chain does NOT pg_dump a second snapshot before grounding — it adopts the run's pre-phase dump (`--snapshot skip`, TOC-verified via `RISKI_RUN_SNAPSHOT`; the snapshot retention rule holds the dump past the sync when grounding is selected and deletes it after the chain succeeds). The chain's per-stage output STREAMS to the console (`[kg] …` lines, change 2027-01-01): the outer deadline is `RISKI_GROUNDING_TIMEOUT` (default 3 h), each sub-stage has `update.chain_phase_timeout` (default 4 h, env `RISKI_CHAIN_PHASE_TIMEOUT`, fallback `RISKI_PHASE_TIMEOUT`) — resume-safe, so a truncated statements run continues on the next run from the kg layer. The inline crosscheck critic rides the greenpt SystemOne decision model (`SYSONE_URL/SYSONE_MDL=metis/SYSONE_KEY` in `private.py`, threshold `noul ≥ 0.5` = contradiction; `--crosscheck-verdict-model` names a chat fallback only for SystemOne-unreachable runs — the deployed chain default is the client's chat model, `d3:2b` is the documented pin).
- Report (markdown) is re-rendered after every phase; a `Goals` section states verbatim what the run was asked to do (`--phases`/`--skip` subset or full pipeline), an `Outcome (goal check)` section splits it into completed / failed / timed out / never executed (after a critical stop) vs. phases intentionally not part of the run, with a verdict (GOALS MET / PARTIALLY MET / NOT MET) next to the exit code; a `Phase counters` block carries per-phase statistics/artifact paths (e.g. the erasure stage's masking counts and `results/` file locations); the `Enrichment stages` block is the persistent per-item stage ledger (crosses runs), not this run's phase list. Exit codes: `0` all done, `1` critical failure, `2` partial. Flags: `--phases`, `--skip`, `--last-date`, `--phase-timeout`, `--poison-threshold`.
- Cumulative summary log (change: update-summary-log): every run appends one JSON line to `results/update_summary.jsonl` — run date, exit code, sync retrieval counters (new/modified/errors), per-phase status/duration, per-stage processed counts (ledger summaries, table row deltas). Append-only history (one line per run, partial runs included); a failed append is a warning, never a run error. Path override: `RISKI_SUMMARY_LOG`.
- db-backed download gate (change: db-ingest-gate): the database decides which documents to download/process (checksum + meeting-date classification + derived completeness); the download folders are a working cache. Backfill/cleanup/verify CLI: `python -m src.update.pgIngestGate --help`; rules in `docs/ingestGate.md`; kill switch `RISKI_INGEST_GATE=legacy`. The gate DDL (`ensure`: File checksum columns + `file_ingest_state` view) is NOT a migration — the riskiUpdate preflight provisions it automatically when sync/ocr run; a host that never ran `ensure` degrades the crawler to folder behavior until then (checksum backfill still needs the manual CLI if the host holds pre-gate PDFs).
- New-entity reporting is per-run and per-type — including **new persons**: the crawler writes `oparlUpdateRunTypeCounts` (`element_type='Person'` with `new_count`/`modified_count`) and per-item rows in `oparlUpdateRunItems`; the update report's row-deltas table additionally carries the `Person` row count before/after every run. No separate detection step needed.
- `python src/syncIncremental.py` runs crawl + import alone; `python src/pgGen.py /path/to/json` imports a directory of OParl JSON (**windowed by default**, change windowed-oparl-import: the update pipeline imports ONLY the files of its crawl window plus DB-resolved closures — every ingested entity keeps its full raw payload in the `data` JSONB column, so references outside the window materialize from the DB and the crawl cache is never enumerated; a full-directory scan is only needed for the initial bulk import or an explicit backfill, reachable via `RISKI_PGEN_IMPORT_SCOPE=legacy` or the CLI without a window list). Import parallelism: `RISKI_IMPORT_WORKERS` (default 4).
- Snapshots are `pg_dump -Fc` files (verified before any write); restore swaps only after a fresh verified database is restored (`src.db.db_snapshot.restore_snapshot`). Nothing in the pipeline masks raw text — geo inference needs raw street names; the masked mirrors are separate `*_pii` columns.
- After Person imports changed names, force-rebuild the mirrors: `python -m src.update.pgPiiMask --force`. Post person-privacy cutover the masking vocabulary is decrypted from `"Person_meta"` (needs `PERSON_NAME_PRIVATE_KEY` in the cron env — without it the mirrors degrade loudly to verbatim copies; `docs/dataprotection.md`).
- `pii_masks` = vocabulary backfill **+ erasure stage** (change: pii-person-erasure-mirrors): the NER/LLM erasure engine (`scripts/pii_person_mask.py`, persistent decisions cache shared between runs) re-derives every run's changed mirror rows — chunk-stale sids plus new `File.sids` above a persisted watermark — so vocabulary mirrors of fresh content get upgraded to the multi-stage erasure quality. Limits so scheduled runs stay bounded (task 4.3): `RISKI_PII_ERASURE_MAX_FILES` (default 250 files/run, deferred sids roll over to the next run), per-row LLM discovery is capped at 12 windows by the engine, phase delegates `RISKI_PII_ERASURE_TIMEOUT` per table pass (default 5400 s), and `RISKI_PII_ERASURE=0` disables the stage. Change CSVs + statistics land under `results/pii_erasure_updates/<stamp>/` and per-run counts in the update report (task 4.2). `RISKI_PII_ERASURE_APPLY=0` observes without writes; the first run bootstraps the watermark to max(sid) — a one-off `--force` re-derives the full corpus.

- Startup preflight (change: update-preflight-dirs): before the phase loop, riskiUpdate creates and proves every target directory of the SELECTED phases — crawl json/pdf/log dirs, ocr md/pdf dirs, sums dir, erasure artifacts + watermark dirs, snapshot/report dir, summary-log dir — and validates the required env exports of those phases (`PERSON_NAME_PUBLIC_KEY` for sync, `PERSON_NAME_PRIVATE_KEY` for pii_masks, PEM-parsed), the `pg_dump`/`pg_restore` binaries (snapshot/grounding) and DB reachability. For the gate-consuming phases (sync/ocr) it also provisions the ingest-gate DDL (the `File` checksum columns + the `file_ingest_state` view — not a migration; same idempotent contract as `python -m src.update.pgIngestGate ensure`; `RISKI_INGEST_GATE=legacy` skips it), so a deployment without the gate schema self-heals at startup instead of silently degrading to folder behavior. A failed preflight stops the run BEFORE any phase with a named problem list; `python src/riskiUpdate.py --check [--phases …] [--skip …]` runs exactly the same preflight without executing any phase (exit 0 = ready).
- Data-root contract: `RISKI_DATA_DIR` rewrites the crawler's instance-config path defaults (`json_dir`/`pdf_dir`/`extracted_dir`/`sums_dir` = `<RISKI_DATA_DIR>/ko{,_pdf,_extracted,_sums}` — precedence `RISKI_PATHS__*` env > `RISKI_DATA_DIR` > config file > Karlsruhe defaults; the repo default layer (shipped template) pins `/mnt_ai` and cannot quarantine a `RISKI_DATA_DIR` deployment; the enrichment phase dirs follow the same instance-config `paths` section as the crawler). One env var re-routes crawler + enrichment phases onto the same tree; `RISKI_SNAPSHOT_DIR` moves the snapshots/reports (also honored by `scripts/kgUpdateVerify.py`).

Nightly cron pattern (deployment host `/srv/riski`, system `python3`):

```bash
0 3 * * * flock -n /tmp/riski-update.lock \
    /usr/bin/python3 /srv/riski/src/riskiUpdate.py >> /var/log/riski-update.log 2>&1
```

On a dev box (system `python3` may lack spacy/pgvector) run the pipeline and all module commands with the project venv instead: `.venv/bin/python src/riskiUpdate.py` (and analogously `.venv/bin/python -m …` / `.venv/bin/python scripts/…`). The `.venv` is created per the Setup section and contains the full pinned dependency set (same on py3.11 hosts — `docs/deployment-py311.md`).
Update-pipeline phases are window-scoped by default (change windowed-oparl-import + same-day follow-ups): the import reads only the crawl window plus DB-resolved closures (`data` JSONB); OCR/summaries consume this run's capture lists, content/tags/teasers/geo/protocols are narrowed with sid/stem/items lists from the run's own capture or the run's item log (AgendaItem window resolved via `oparlUpdateRunItems` → `AgendaItem.oparlId`), and the pre-run snapshot is deleted after a successful sync. An EMPTY window is an empty pass in every phase (never a full re-scan); full-cache scans stay reachable only as explicit backfills via the `legacy` scopes (`RISKI_PGEN_IMPORT_SCOPE` / `RISKI_OCR_SCOPE` / `RISKI_SUMMARIZE_SCOPE` / `RISKI_TAGS_SCOPE`) or the CLI without a window. A run whose tree predates the fixes ends cheap: pull the revisions and rerun — `docs/todo.md` §28 holds the per-phase audit, §29+ the windowed-family resolution trail, and §30/§31 the content-phase md-map + security sweep results.

## Person privacy: encryption & decryption workflow

Person display names are stored ONLY encrypted (`"Person_meta"`, RSA-OAEP-SHA256 + `key_id`, RLS-gated; the `wiski` RO role sees no ciphertext). Use the workflows below whenever encrypted/decrypted person information is required — full details (attacker model, trust matrix, SQL-console trap): `docs/dataprotection.md`.

**Env vars / use-case split** (shared pair with rismdl; PEM path, `file://` path or inline PEM — `_FILE` aliases accepted). Two supported modes, enforced by the DB either way:
- **Public website serving** — NO keys needed: the `wiski` RO role cannot reach `"Person_meta"` and `"Person"` carries no name columns; the guard runs in *mirrors-only* mode (INFO in the log; prompts come from the public-readable `File.text_pii`/`File.teaser_pii` mirrors, which contain no names). This is the default in `riski-api.supervisor.conf`.
- **Internal / bookkeeping serving** — add `PERSON_NAME_PRIVATE_KEY` (+ `PERSON_NAME_PUBLIC_KEY` for later imports) to enable in-memory person-name matching: full pre/post-generation guard (prompt scrubbing + output redaction for hallucinated names).
The update pipeline (`pii_masks` phase) always needs `PERSON_NAME_PRIVATE_KEY` in the cron env.

```bash
# 0. keys — verify the shared pair loads and is coherent (private decrypts public)
.venv/bin/python - <<'PY'
import os
os.environ["PERSON_NAME_PUBLIC_KEY"] = "/home/agent/.ris-keys/person_names_public.pem"
os.environ["PERSON_NAME_PRIVATE_KEY"] = "/home/agent/.ris-keys/person_names_private.pem"
from src import privacy
ct, kid = privacy.encrypt_name("Check")
assert privacy.decrypt_name(ct) == "Check"
print("shared pair coherent, key_id:", kid)
PY
# fresh pair / rotation: see docs/dataprotection.md (openssl genpkey / openssl pkey -pubout)

# 1. encrypt at ingest — automatic: src/pgGen imports store names ONLY as
#    ciphertext; without PERSON_NAME_PUBLIC_KEY the import FAILS LOUDLY
#    (post-cutover privacy mode; no plaintext ever lands in the DB)

# 2. decrypt for masking/guard — automatic in the update pipeline and
#    apiServer (both need PERSON_NAME_PRIVATE_KEY); decrypted names exist
#    strictly in memory, never in tables/logs/reports:
.venv/bin/python -m src.update.pgPiiMask --limit 50   # vocabulary smoke (needs private key)

# 3. reveal names (the ONLY plaintext-output path; credential + private key)
.venv/bin/python -m scripts.person_reveal --limit 10 \
    --private-key-file ~/.ris-keys/person_names_private.pem   # without key: ids only

# 4. verify the access gate on the live database
.venv/bin/python -m scripts.person_rls_gate_verify   # exit 0 = deny-by-default intact

# 5. one-off migration of a legacy database (encrypt-then-drop, snapshot first)
.venv/bin/python -m scripts.person_privacy_migrate --dry-run
.venv/bin/python -m scripts.person_privacy_migrate            # --force = drop without encryption
```

Key rotation is a CROSS-project concern (the pair is shared with rismdl — identical `key_id`): generate a new pair, switch `PERSON_NAME_*` in BOTH projects, archive the old private key while any row still references it, re-ingest (`key_id` stays traceable per row).

## Running the backend and frontend

```bash
# API server (interactive docs at /docs)
uvicorn src.apiServer:app --port 8000

# web app (vite dev server; proxies /api → localhost:8000)
cd app && npm run dev

# production: API expected under the same origin at /api/... (override: VITE_API_BASE)
```

### API endpoints (staged contract)

| Endpoint | Purpose |
|---|---|
| `POST /search` | Stage 1 recall (no timeline/graph): top files, entities, facets, provenance. Queries are sanitized (German letters/umlauts, digits, punctuation, ≤ 250 chars → HTTP 400 otherwise). |
| `POST /ask` | Stage 1 with intent routing, slots, options/carry-over (see above). |
| `POST /followup` | Explicit follow-up turn against the sealed thread state. |
| `POST /timeline`, `POST /graph` | Stages 2/3 per session (fetch whenever; out-of-order-safe). `scope: documents\|full`. Timeline file events are scoped to the summary pane's document set (packet/agenda siblings the summary never lists are suppressed; meeting/paper/agenda context passes — change: `timeline-files-match-summary`; the stage also performs the canonical agenda-block expansion, so both request orders converge). |
| `POST /expand` | Depth-1 graph neighborhood for client-side merge (Organisation nodes are leaves). |
| `GET /geo/{session_id}` | GeoJSON FeatureCollection (streets as lines, districts as polygons) for the map — scoped to the summary's enabled documents. |
| `POST /summarize` | Query-guided summary + per-file metadata; `refine`, `exclude`. |
| `POST /feedback` | Summary feedback `{verdict, privacy, summary, state?}` → `log/feedback.json` (capped, owner-only). |
| `GET /instance`, `GET /facets`, `GET /health`, `GET /sessions/{id}`, `GET /file-proxy/{oparl_key}` | Branding/config for the frontend, facets, health, debug dump, PDF streaming proxy. |

Request-flow trace: `RISKI_API_TRACE=1 uvicorn src.apiServer:app` → correlated JSON events in `log/api_debug.log` (`API.md` § Debug trace).

### Frontend (`app/`, Vue 3 + ECharts + Leaflet)

Hash-routed single-page app with a menu dropdown:

- `/` — home: search entry, privacy note, "KI & Risikoeinstufung" AI-Act section.
- `/work` — the search/exploration UI: summary card (with AI-Act markings, feedback buttons and PDF export), document list, related hints, map, 30-day timeline (file events scoped to the summary pane's document set; meeting events carry the public Sitzungskalender web view ("Web-Ansicht") next to the OParL detail link), network graph (documents-scope default; "Nachbarn laden" expands depth-1), detail panel with OParl record + PDF links + meeting-calendar anchors. The default query is answered from a bundled snapshot (`app/src/assets/sampleData.json`, regenerate with `scripts/capture_initial_response.py`) so the landing view needs no backend call.
- `/dokumentation` — German user documentation; `/wissen` — knowledge-graph teaser; `/datenschutz`, `/impressum` — legal pages.

Branding, legal links, map center and default query come from `GET /instance` at startup (Karlsruhe defaults as fallback).

### Production serving (Apache)

Apache must serve the **whole** built `app/dist/` tree (hashed bundles plus the public-derived files like `icons/`, `favicon.ico`) — a deploy that refreshes only `assets/` leaves public-derived paths 404 while the UI still loads.

Ubuntu's `apache2.conf` ships a global alias that shadows docroot paths starting with `/icons/` (`Alias /icons/ "/usr/share/apache2/icons/"` — the directory-index glyph set): requests to `/icons/ai-act/….svg` are answered from the system icon directory and 404 even though the files exist in the docroot. The vhost needs the specific alias:

```xml
Alias /icons/ai-act/ /var/www/html/riski2/icons/ai-act/
<Directory /var/www/html/riski2/icons/ai-act>
    Options -Indexes
    Require all granted
</Directory>
```

Apache picks the most specific alias, so `/icons/ai-act/` wins over the global one. Apply in the site's vhost (443), then `apachectl configtest && systemctl reload apache2`; verify with `curl -I https://<host>/icons/ai-act/LABEL_AI_MODIFIED_black_transparent.svg`. Asset filenames are space-free (`LABEL_AI_MODIFIED_black_transparent.svg` — spaced names broke one serving layer; commit `c0892e7`).


## Configuration

City-specific knowledge lives in `config/`, not in code. Resolution order per value: **environment** (`RISKI_<SECTION>__<KEY>`, double underscore nests — e.g. `RISKI_OPARL__SYSTEM_URL`, `RISKI_GEO__CITY`, `RISKI_SEARCH__FUSION_WEIGHTS`, `RISKI_PII__USE_PII_TEXT=false`) → **`config/instance.yaml`** (path override `RISKI_INSTANCE_CONFIG`) → **code defaults** (Karlsruhe).

| File | Purpose |
|---|---|
| `config/instance.yaml` (git-ignored; tracked template `config/instance.yaml.template` — copy it on a new deployment) | OParl system URL, bodies, page limit, request delay; data directories; geo sources + city + map center; search fusion (weights, mode, calibration, per-signal depth, rerank window, listwise switch); PII consumption switch; city rules (address-regex city, venue-noise regexes, `Haushalt` codes, organization classification rules); web CORS origins; frontend branding (title, footer, default query, data sources). **The template is the SINGLE defaults source** (owner rule, change defaults-single-source-instance-yaml): every default value lives here — code carries only structural wiring (`ALIASES` env-name mapping, required-key manifest, `RISKI_DATA_DIR` derivation; `flag()`/`setting()` helpers resolve env → config file → shipped defaults); call sites never carry verbatim defaults (unit-guarded, bootstrap/credentials exempt). |
| `config/intents.yaml` | Intent definitions for `/ask`: name, German matching description, example utterances, negative examples, route (handler/answer_mode/filters), slot vocabularies (DB + hard) and trigram body-resolution sources (e.g. the gremium kinds + kind_scoped organization matching; locations see `Street`/`District`). Doubles as test fixture for the decoder harness. |
| `config/queryRewrites.yaml` | Pre-retrieval query rewrites (person-addressing → institutional targets). |
| `config/instruction_prompts.json` | Every LLM instruction text (ids + verbatim wording + source pointers). No prompt wording in module code; path override `RISKI_PROMPTS_CONFIG`. Every prompt-bearing call carries `prompt_id` + `call_id`, is enforced (`REMOTE_PROMPT_ENFORCE=strict` refuses violations) and logged with full prompt + result to `log/llm_debug.log` (`REMOTE_LLM_LOG=0` disables) — see `docs/prompt-registry.md`. |
| `config/lexical_stop_terms.txt` | Terms with no discriminative power (e.g. the city name); stripped from lexical signal and query embedding only — never requires re-embedding. |
| `config/meeting_web_url.txt` | Base URL of the public meeting calendar (graph links `termin-<number>`; agenda items get `#dtop<top>` anchors). Missing → no calendar links. |
| `config/kg_vocabulary.yaml` | Controlled vocabularies for the kg layer (consultation roles, file tags, meeting scope, outcome anchors, party variants, qualifiers, results). |

Both config legacy paths (`lexical_stop_terms`, `meeting_web_url`) can also be pointed elsewhere via `private.py`/env. Logs and debug knobs: `RISKI_TIMING=1` (pipeline timings), `RISKI_API_TRACE=1` (request trace), `RISKI_PHRASE_RECALL=0` (disables quoted-phrase recall), `REMOTE_LLM_LOG`/`REMOTE_LLM_LOG_PATH` (LLM call recording), `RISKI_PROMPTS_CONFIG`, `REMOTE_PROMPT_ENFORCE`. Person-privacy keys: `PERSON_NAME_PUBLIC_KEY` / `PERSON_NAME_PRIVATE_KEY` (see the workflow section above and `docs/dataprotection.md`).

## Second instance

The pipeline is instance-agnostic: one config file + env vars cover OParl endpoint, paths, geo sources, matching rules and branding — verified against Dresden (public OParl 1.1). Write a second config file (copy `config/instance.yaml.template` to `config/instance.yaml` and point at it:

```bash
export RISKI_INSTANCE_CONFIG=/path/to/dresden.yaml
export DB_NAME=riski_dresden                      # own database AND own data dirs!
export RISKI_OPARL__SYSTEM_URL=https://oparl.dresden.de/system
scripts/bootstrap_instance.sh                     # --dry-run prints the plan
```

LLM prompts stay German (per design). A second instance never shares the Karlsruhe database or download folders.

## Tests

```bash
python -m pytest src/tests -m unit          # fast, mocked, no network — baseline is GREEN
python -m pytest src/tests                  # full suite incl. live-DB integration
python -m pytest src/tests -m integration   # only live-DB / live-endpoint tests
```

Integration tests touch only `test_*`-prefixed tables and skip automatically when credentials or live LLM endpoints are missing. Live-corpus assertions are corpus-relative; frozen absolute counts are treated as stale-fixture regressions.

## Further reading

- `API.md` — deployment, monitoring, endpoint contract, debug trace.
- `docs/` — module documentation: `search-weights.md`, `request-thread.md`, `prompt-registry.md`, `protocol-file-identification.md`, `ai-transparency.md`, `dataprotection.md` (person-privacy: keys, RLS gate, trust matrix, rotation), `kg-integration-flow.md`, `tag_vocabulary.md` (registry + sync), `schema-server-upload.md` (publishing the vocabulary to ris-ki.de/ris), DDL (`riski_ddl.sql`) and kg exploration notes.
- `openspec/specs/` — capability specs per module; `openspec/changes/archive/` — full implementation history.
- `docs/20261023-hermes/` — cross-repo analysis of related Karlsruhe-RIS projects.
- `utils/` — auxiliary tooling (video trailer, kg experiments, street geometry helpers).
