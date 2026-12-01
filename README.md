# riski — Ratsinformationssystem erklären

<!-- 
[![License: PSL-AI 1.3](Lizenz-Badge-PSL-1.3.png)](LICENSE) 
-->

<a href="LICENSE">
  <img src="Lizenz-Badge-PSL-1.3.png"
       alt="License: PSL-AI 1.3"
       height="48">
</a>


> **Note on AI use:** this project is developed with heavy assistance from AI coding agents (Claude Code / opencode); LLMs are also a runtime component (summaries, teasers, OCR, embeddings) via the shared `src/remote` layer.

**riski** is a Python toolkit that makes the Karlsruhe [Ratsinformationssystem (RIS)](https://web2.karlsruhe.de/ris/oparl) — the city council's open-data portal — searchable and explainable. It downloads the council's OParl data (meetings, agenda items, papers, files, consultations), imports it into a PostgreSQL database with a typed, relationally-linked schema, and then enriches it with semantic layers: LLM-generated German summaries and teasers, document tags, geographic references (streets and districts), and vector embeddings. On top of that data it offers semantic search, graph queries, and an interactive timeline view that shows *when* and *in which context* a topic appeared in council business.

## How it works

The pipeline has four stages, all built on two shared layers in `src/`:

| Stage | Modules | What they do |
|---|---|---|
| **1. Acquire** | `oparlUpdate` | Incremental crawl of the OParl API (JSON + PDFs), with URL fixing and run-state bookkeeping. |
| **2. Import** | `pgGen` | Schema generator: detects entity types, relationships and scalar columns from the observed OParl JSON, creates main + association tables and imports everything (additive, non-destructive re-runs). |
| **3. Enrich** | `pgAddSummaries`, `pgAddNameVectors`, `pgBackfillNameVecs`, `pgAddVecs`, `pgAddStreets`/`pgAddDistricts` (+ `pgAddStreetRefs`/`pgAddDistrictRefs`), `pgTagMgr`, `pgCategorise`, `pgAddTags`, `pgSummarize`, `pgTeasers`, `pgCoverage`, `pgProtocolClassify` | Load streets/districts, link agenda items that mention them, manage tags with provenance (scheme/source/confidence), derive canonical document-type categories, update file contents, generate LLM summaries and teasers, compute pgvector embeddings (content + name vectors), report enrichment-layer coverage, classify protocol files (`File.isProtocoll`/`protocolResult`/`protocolResultScope`) and extract their voting results. Rule details and per-instance adaptation points: [`docs/protocol-file-identification.md`](docs/protocol-file-identification.md). |
| **4. Search & analyse** | `pgVecSearch`, `pgHybridSearch`, `pgTimeline`, `pgFileQuery`, `graphModel`, `pgResultSummarizer`, `pgIntentRouter`, `pgLocationSearch`, `apiServer` | Hybrid multi-signal search (trigram lexical + name vectors + content vectors, RRF-fused, faceted filters), intent-routed question answering (`/ask`: gremium sessions, decision dates, locations), query-guided German summaries, graph serialization/expansion over the OParl association tables, and a FastAPI layer serving the interactive web app. |

### Shared layers

- **`src/db`** — centralised database access: credential resolution (`private.py` → environment → defaults, `POSTGRES_URL` override), a cached engine per role (read/write + read-only), `table_exists`, a generic PostgreSQL upsert helper, and a connection context manager.
- **`src/remote`** — centralised model access against OpenAI-compatible endpoints: `chat()`, `embed()` and `ocr()` with retry/back-off. Endpoints are configurable for fully local operation (llama.cpp / ollama) as well as hosted APIs; keys live in the git-ignored `src/private.py` or environment variables.
- **Instruction prompt registry** (change: centralize-llm-instruction-prompts) — every instruction part of the prompts sent to `/chat/completions` / `/systemone` endpoints lives in `config/instruction_prompts.json` (verbatim texts, ids, source pointers); `get_prompt(id)`/`has_prompt(id)` resolve them, the path can be redirected with `RISKI_PROMPTS_CONFIG`. Prompt-bearing calls (via `src.remote.chat`, `remote._post`, `KgRemote.chat/chat_json/systemone` and `SystemOneDecoder.decode`) carry a `prompt_id` plus a `call_id` (`<script>.<function>.<call-index>`): a call without these ids is flagged and logged as an error (soft mode) — set `REMOTE_PROMPT_ENFORCE=strict` to refuse such calls before they are sent. Every prompt-bearing call is additionally recorded with full prompt and full result (single-line JSON: ids, endpoint, model, status, duration) in `log/llm_debug.log` for end-to-end inspection; logging is on by default and can be turned off with `REMOTE_LLM_LOG=0` (path override: `REMOTE_LLM_LOG_PATH`).

## Setup

1. **Database**: PostgreSQL with the [`pgvector`](https://github.com/pgvector/pgvector) and `pg_trgm` extensions. Fresh deployment (one-time superuser bootstrap):
   ```sql
   -- as superuser: role + database owned by the app role
   CREATE ROLE riski LOGIN PASSWORD '…' CREATEDB;
   CREATE DATABASE riski_agentic OWNER riski;
   -- extensions: vector 0.8.x is NOT a trusted extension (only superusers
   -- can create it); pg_trgm IS trusted (the database owner can install it)
   \c riski_agentic
   CREATE EXTENSION IF NOT EXISTS vector;      -- superuser, one-time
   CREATE EXTENSION IF NOT EXISTS pg_trgm;     -- owner can do this
   GRANT ALL ON SCHEMA public TO riski;
   ```
   Notes:
   - `pgvector` ≥ 0.10 is a *trusted* extension — once the server package is
     upgraded, the database owner can `CREATE EXTENSION vector` itself and
     fresh deployments need superuser only for the role/database.
   - Check `pg_hba.conf`: the app role must be allowed to connect to the
     databases it needs (on this deployment the host rule is
     database-specific; a freshly created database is not covered by it).
   - `fuzzystrmatch` is optional (used by some analysis scripts), same
     trusted behaviour as `pg_trgm`.
   - **Troubleshooting `function similarity(text, unknown) does not exist`**:
     extensions are per-database (not cluster-wide) and permanent — reboots
     never remove them. If `similarity()` (or another extension function)
     suddenly stops resolving, check: (a) you are connected to the database
     the app actually uses (`DB_NAME` in `src/private.py`) — `vector` being
     present in one database says nothing about `pg_trgm` in another;
     (b) the extension's schema is on the app's `search_path`
     (`SELECT extname, extnamespace::regnamespace FROM pg_extension;` vs.
     `SHOW search_path;`). Genuine disappearances mean something ran
     `DROP EXTENSION` — check the server log. Recreating the extension is
     safe and idempotent; afterwards recreate the trigram GIN indexes
     (`idx_*_name_trgm`) or re-run `python -m src/pgGen.py` (all
     `IF NOT EXISTS`). Losing `pg_trgm` only degrades lexical recall — the
     hybrid search catches the error per-signal and continues with the
     remaining signals, so check logs for `failed:` lines after any fix.
2. **Credentials**: create `src/private.py` (git-ignored) with `DB_USER`, `DB_PWD`, `DB_HOST`, `DB_NAME`, optionally read-only credentials `RO_USER`/`RO_PWD`, and model endpoint configuration (`EMB_*`, `SUMMARY_*`, `OCR_*`, `VIDEO_API_KEY`). Alternatively set `DB_*` / `POSTGRES_URL` / `CHAT_*` / `EMBED_*` environment variables. For test runs with database writes, `.env` may provide `RW_USER`/`RW_PWD`.
3. **Instruction prompts**: the texts of the LLM instruction parts live in the committed catalog `config/instruction_prompts.json` (no prompt wording in module code; path override `RISKI_PROMPTS_CONFIG`). Every prompt-bearing model call carries a `prompt_id` + `call_id` and is recorded with full prompt and result in `log/llm_debug.log` — details and inspection recipes in `docs/prompt-registry.md`.
4. **Dependencies**: SQLAlchemy, psycopg2, pgvector, requests, numpy, pandas, geopandas (street/district loading), pytest (tests).

## Usage

Scripts can be run directly or as modules — both work:

```bash
# one-command incremental synchronisation (crawl + DB import)
python src/syncIncremental.py

# incremental crawl only (no DB import)
python src/oparlUpdate.py

# (re)create/update the schema and import a directory of OParl JSON files
python src/pgGen.py /path/to/oparl/json

# OCR PDFs that have no extracted markdown yet (Mistral OCR backend)
python src/pgOcr.py

# one-off: rebuild content embeddings from a .npz vector dump
python src/pgAddVecs.py vectors.npz

# (re)derive canonical document-type tags (papertype → name-regex → LLM)
python src/pgCategorise.py all          # or: papertype | regex | llm

# coverage report over all enrichment layers (content, teasers, vectors, tags)
python src/pgCoverage.py

# name-vector backfill (resume-safe; ~8 vectors/s with 6 workers)
python src/pgBackfillNameVecs.py --workers 6

# interactive semantic search with timeline output (results + graph +
# facets)
python src/pgTimeline.py

# regenerate the frontend's canned landing view (app/src/assets/
# sampleData.json) after changing the default query or the pipeline
# contract — the work page answers its default query from this snapshot
# without a backend retrieval cycle (change: initial-query-snapshot)
python scripts/capture_initial_response.py

# or as a package module
python -m src.pgVecSearch
```

## Data update workflow

### One command

`python src/riskiUpdate.py` (or `python -m src.riskiUpdate`) runs the
complete update as a cron-safe phase sequence:

```
snapshot → sync → ocr → summaries → content → teasers → geo → tags → pii_masks → protocols
```

- **Criticality**: `snapshot` and `sync` are critical — on failure the run
  stops (the sync baseline stays put, so the next run re-fetches the
  window). All enrichment phases are best-effort: a failure (e.g. OCR
  backend down) is recorded and the remaining phases still run.
- **Retry-on-next-run**: every phase is idempotent; failed items are
  tracked in the per-File stage ledger (`fileStageStatus`: per stage
  `done`/`failed`/`empty` with reason + attempts) and picked up again on
  the next run — the snapshot is a *manual recovery point*, never an
  automatic rollback.
- **Report**: a markdown report is written to the snapshot directory and
  re-rendered after every phase (an interrupted run still leaves a usable
  report): per-phase durations/statuses, sync counters, per-stage
  done/failed/empty counts, poison items (≥3 consecutive failures), row
  deltas for the main tables incl. `File_chunks`.
- **Exit codes**: `0` = all executed stages done/empty, `1` = critical
  failure, `2` = partial (recorded stage failures).
- **Flags**: `--phases sync,enrich`, `--skip teasers`, `--last-date ISO`
  (override the tracked baseline once), `--phase-timeout SECONDS` (default
  7200 via `RISKI_PHASE_TIMEOUT`), `--poison-threshold N`.

```bash
# nightly invocation (exclusive lock; a second overlapping run exits 0)
0 3 * * * flock -n /tmp/riski-update.lock \
    /usr/bin/python3 /srv/riski/src/riskiUpdate.py >> /var/log/riski-update.log 2>&1
```

**Raw-text guarantee (PII/geo interplay):** nothing in the update
pipeline applies the PII guard — stored pipeline text (`File.content`,
`File_chunks`, teasers, summaries) is never masked, because geo
inference reads raw street/district names (e.g. "Marie-Alexandra-Straße").
PII redaction is a request-path control only
(`src.search.pgResultSummarizer`),
and even there street/district compounds derived from person names are
exempt — bare person mentions stay protected. The one exception is the
trailing `pii_masks` phase (change `mask-pii-text`): it runs on every
update and writes *derived* mirror columns (`File_chunks.text_pii`,
`File.teaser_pii`), leaving the raw columns untouched — see "PII-masked
text mirrors" under Summaries.

**Snapshot/restore:** the snapshot phase dumps with `pg_dump -Fc` into
`/mnt_ai/data/riski/snapshots/` and verifies the dump before anything is
written. For disaster recovery the operator invokes
`src.db.db_snapshot.restore_snapshot(dump_path, db_name)` — it restores
into a fresh verified database and only then swaps (the replaced database
is kept, not dropped).

### Manual per-script flow (appendix — what the phases run)

The phases above are thin adapters over these commands; they remain usable
individually. Every step is **idempotent and resumable** — re-running
never duplicates rows and skips already-processed items.

```bash
# 0) Snapshot (hard prerequisite — do not skip)
PGPASSWORD=... pg_dump -Fc -h localhost -U riski -d riski_agentic \
    -f /mnt_ai/data/riski/snapshots/riski_agentic_$(date +%F).dump
pg_restore --list /mnt_ai/data/riski/snapshots/riski_agentic_*.dump   # verify

# 1) Crawl + import in one command. Writes JSON/PDFs under
#    /mnt_ai/data/odd26/ris/{ko,ko_pdf}, then imports via pgGen.
#    The tracked baseline (oparlUpdateRuns) advances only when the
#    import succeeds.
python src/syncIncremental.py
#    Two-phase alternative: python src/oparlUpdate.py  &&  python src/pgGen.py /mnt_ai/data/odd26/ris/ko
#    Import parallelism: RISKI_IMPORT_WORKERS (default 4) threads. Observed
#    profile (2026-10-24): 1 Python core at ~100%, Postgres backends at ~5%
#    each — expected, see the GIL note under "Import performance notes" below.
#    Incremental mechanics (OParl 1.1 update mechanism): all 9 Karlsruhe
#    collections are requested with modified_since=<baseline> (spec
#    underscore spelling — the camelCase variant is silently ignored!),
#    page size limit=1000, only pagination links and PDF downloads are
#    followed (resource references are never dereferenced). Every
#    collection page is validated against the baseline (an honouring
#    filter never returns older items); a violating page falls back to
#    created_since, then to a full fetch (visible in
#    oparlUpdateRuns.full_fetches). The same
#    approach is used by the independent karlsruhe-oparl-syndication
#    crawler (github.com/digital-codes/karlsruhe-oparl-syndication), which
#    additionally reconciles fully every 7 days — a reasonable pattern to
#    adopt via cron for this pipeline too.
#    Note: pgGen must see the FULL ko/ directory (not just new files) —
#    association URLs are resolved within the passed directory only.

# 2) OCR: for every PDF in ko_pdf without ko_extracted/<stem>.md, run
#    Mistral OCR (keys in src/private.py: OCR_URL/OCR_KEY). Large
#    documents are OCR'd only up to the first 12 pages (--max-pages 0
#    disables the cap). Skips existing outputs; failures are logged and
#    do not abort the run. If OCR fails, the PDF itself is checked
#    before any retry (pdf_status(): pdfinfo preferred, `file` fallback
#    detecting "empty"/"0 pages"/non-PDF; a missing tool keeps retry
#    semantics) — invalid/empty PDFs are classified terminal `empty` in
#    the stage ledger and are never retried.
python src/pgOcr.py

# 2b) Chunk + embed oversized documents (> 8.000 bytes): heading-aware
#    plaintext chunks in File_chunks, one embedding per chunk; NO LLM
#    summary for these documents. Resumable.
#    Since change unify-file-content-in-chunks, File_chunks is the SINGLE
#    text store: smaller documents carry their complete text as chunk 0,
#    File.content is retired (NULL) and no pipeline step reads or writes it.
python src/pgChunks.py

# 3) Summaries: for markdown >8000 chars, store an LLM summary
#    (≤8000 chars, mistral-small) instead of the full text; smaller
#    files are copied unchanged. Run from the data directory (relative
#    ./ko_extracted → ./ko_sums) or pass explicit dirs:
python src/pgSummarize.py --src-dir /mnt_ai/data/odd26/ris/ko_extracted \
                          --dst-dir /mnt_ai/data/odd26/ris/ko_sums

# 4) File contents + embeddings: match ko_sums markdown to File rows
#    (by filename stem) and store the text in File_chunks (small files as
#    chunk 0, oversized as chunks 1..n — change unify-file-content-in-chunks).
#    --embed-missing embeds ONLY files without a contentEmbeddings row.
python src/pgAddSummaries.py -s /mnt_ai/data/odd26/ris/ko_sums \
                             -f /mnt_ai/data/odd26/ris/ko_extracted \
                             --embed-missing
#    (use -e instead of --embed-missing to re-embed everything)

# 5) Teasers: LLM teaser for every File that has content but no teaser.
#    DB via the shared src.db layer; LLM via the shared src.remote client —
#    the configured summary model by default (SUMMARY_URL/SUMMARY_MDL,
#    legacy LLM_URL/LLM_MDL honoured), or --model for one run:
python src/pgTeasers.py
# python src/pgTeasers.py --model mistral-small-2603

# 6) Geo references (idempotent, existing pairs are skipped):
python src/pgAddFileGeoRefs.py --prune   # file name/teaser → streets/districts
python src/pgAddStreetRefs.py            # agenda item names → streets
python src/pgAddDistrictRefs.py          # agenda item names → districts

# 7) Tags/categories: papertype backfill → name-regex → teaser LLM
#    escalation. Skips already-tagged items (use --force to re-run LLM).
python src/pgCategorise.py all

# 8) Verify:
python src/pgCoverage.py
```

**Duplicate-safety guarantees:** `pgGen` upserts on `oparlId` (newer
`modified` wins), `pgSummarize`/`pgOcr`/`pgTeasers` skip existing
outputs, `pgAddFileGeoRefs`/street/district refs preload existing pairs,
`pgCategorise` skips already-tagged items, embeddings upsert on
`oparlKey`. A crash mid-run is recovered by simply re-running the step.

**Notes:**
- The orchestrator writes markdown into the canonical data dirs; the
  canonical data dirs (`/mnt_ai/data/odd26/ris/ko*`) are owned by the
  `kugel` user and steps ocr/summaries write there — run `riskiUpdate` as
  that user (or mirror+copy per the commands below), e.g. when running as
  `agent`:

  ```bash
  # steps 2–3 with a writable mirror
  python src/pgOcr.py --out-dir /home/agent/ris_update/ko_extracted_new
  python src/pgSummarize.py --src-dir /mnt_ai/data/odd26/ris/ko_extracted \
                            --dst-dir /home/agent/ris_update/ko_sums_new
  # copy the new markdown into the canonical folders (as kugel, or with
  # write permission) — the DB is populated from the mirrors either way
  cp /home/agent/ris_update/ko_extracted_new/*.md /mnt_ai/data/odd26/ris/ko_extracted/
  cp /home/agent/ris_update/ko_sums_new/*.md      /mnt_ai/data/odd26/ris/ko_sums/
  ```
- File matching in step 4 works on the numeric filename stem
  (`00030895.md` ↔ `File.filename = "00030895.pdf"`); files without a
  markdown source keep no text (no `File_chunks` rows — they are skipped
  by search).
- `pgGen` detects new scalar columns/tables from the observed JSON and
  adds them additively — new OParl fields never require a rebuild.

### Snapshots and restore (best practices)

Snapshots live in `/mnt_ai/data/riski/snapshots/` (custom format,
~680 MB each). Restoring one on a **different machine** requires a small
bootstrap, because the dump contains the extension definitions and the
object ACLs:

1. **Role must exist**: the dump's ACL statements reference the `riski`
   role — create it (with `CREATEDB`, matching this deployment's rights:
   database owner, no superuser) before restoring.
2. **Database must exist and be owned by that role** — do not restore into
   the `postgres` database.
3. **Extensions must exist before the restore**: the dump's pre-data
   section contains `CREATE EXTENSION vector / pg_trgm / fuzzystrmatch`.
   `vector` 0.8.x is **not** a trusted extension (superuser-only), so a
   non-superuser restore fails there even when the extension is already
   present — `pg_restore` re-runs `CREATE EXTENSION` regardless. Options:
   - as superuser on the target: `CREATE EXTENSION IF NOT EXISTS vector;`
     in the target database, then restore (the dump's duplicate
     `CREATE EXTENSION` errors are benign — do **not** use
     `--exit-on-error`), or
   - filter the extension statements out of the table of contents:
     ```bash
     pg_restore -l dump | grep -viE 'EXTENSION|COMMENT - EXTENSION' > toc.list
     pg_restore --no-owner --no-privileges -L toc.list -d riski_agentic dump
     ```
   - `pg_trgm`/`fuzzystrmatch` are trusted — the database owner can create
     them itself; `pgvector` ≥ 0.10 will also be trusted (this host runs
     0.8.0), after which the superuser bootstrap becomes unnecessary.
4. **Connection rights**: restore into the database itself
   (`-d riski_agentic`); if `pg_hba.conf` restricts the app role to
   specific databases, the superuser bootstrap also needs an hba entry or
   must run over the local socket.

```bash
# one-time bootstrap on the target (superuser)
psql -c "CREATE ROLE riski LOGIN PASSWORD '…' CREATEDB;"
createdb -O riski riski_agentic
psql -d riski_agentic -c "CREATE EXTENSION IF NOT EXISTS vector;
                          CREATE EXTENSION IF NOT EXISTS pg_trgm;"
# restore (app role; ownership/ACL errors are avoided by --no-owner)
pg_restore --no-owner --no-privileges -d riski_agentic     /mnt_ai/data/riski/snapshots/<dump>.dump
# verify
psql -d riski_agentic -c "SELECT count(*) FROM \"Paper\";"
```

Also verify the target's `pgvector` version is ≥ the dump's
(`SELECT extversion FROM pg_extension WHERE extname='vector';` — this
deployment: 0.8.0); older versions may lack types used by the schema.

### Import performance notes (GIL)

The import's parallelism (`RISKI_IMPORT_WORKERS`, default 4) is thread-based.
Observed profile (2026-10-24, full 107k-entity import): **1 Python core at
~100%, Postgres backends at ~5% each**. This is expected, not a
misconfiguration: the GIL pins Python-side work (statement compilation, row
building, JSON/entity parsing) to a single core, and the worker threads only
overlap the network/disk waits — which is exactly where the measured gain
comes from (full import 7.5 → 3.5 min). Adding workers will not raise CPU
utilization. True multi-core would require multiprocessing (expensive here:
~0.5–1 GB of entity state per worker would need to be shipped between
processes) or a faster JSON parser (`orjson`) for pass 1 — the latter is the
cheap future win.

## Interactive search — web app + API

```bash
uvicorn src.apiServer:app --port 8000   # API (also: interactive /docs)
cd app && npm run dev                   # web app (vite dev server)
```

The app (`app/`, Vue 3 + ECharts) issues hybrid searches against the API
and renders the answer set three ways: a 30-day timeline, an interactive
**network graph** (files, papers, agenda items, meetings, consultations,
organizations and their OParl relations), and a query-guided German
**summary**. Clicking a node opens a detail panel with the OParl record,
the PDF download (files) and the public meeting-calendar page (meetings,
agenda items with their TOP anchor). "Nachbarn laden" expands a node's
depth-1 neighborhood into the graph (merge-by-id, positions preserved) —
for File, AgendaItem, Paper, Meeting and Consultation nodes. The graph
**stops at Organisation**: organisations appear as leaf nodes and cannot
be expanded (change: disable-organisation-expansion), and a scope toggle
switches between the **documents** scope (default — only the nodes around
the top_k answer documents) and the **full** result-list traversal
(agenda-item seed blocks included).

The work page opens with the instance's **default query** answered from a
bundled snapshot (`app/src/assets/sampleData.json`, regenerated by
`scripts/capture_initial_response.py`) — the landing view needs no backend
call; pressing "Suchen" always runs the live pipeline. User requests are
sanitized on the API side: letters (including German umlauts), digits and
common punctuation only, max 250 characters — violations get an HTTP 400
with a German message (change: sanitize-queries-and-initial-response).
Directly after sanitation, person-addressing queries are rewritten to
broader institutional targets (`config/queryRewrites.yaml`, change:
query-person-rewrite): e.g. "Wer …" / "welche Person(en) …" / "welche
Frau(en) …" / "welcher Herr/Herrn/Herren …" / "welcher Mann/Männer …"
become "welches Gremium, Amt, Fraktion oder Partei …" — applied to `/ask`,
`/search` and `/followup`, idempotent, and the sealed follow-up state only
ever carries the rewritten form; the answer UI still shows the original
question in header/title only.

### Request context (change `request-thread-facets`)

- **Follow-up requests are facet amendments**: a classified follow-up
  keeps the topic — the request history amends the effective query AND the
  prior answer set persists: up to 5 previously selected documents travel
  into the next response (`via: "aus Ihrer vorherigen Anfrage"`), ranked
  after the new hits. An empty new search leaves the carried answer set.
- **Follow-up decision (change `fix-followup-deixis`)**: configured slot
  decision `topic_follow` (on `search_topic` in `config/intents.yaml`,
  prompt `topic-follow-slot-question`): the model receives BOTH queries and
  answers "nachfrage"/"neues Thema"; the deictic lexicon stays as an OR
  fallback. A follow-up amends the topic (concat + carry-over — below).
  **Concat scope (change `fix-followup-topic-chain`)**: the effective
  query concatenates only the thread's topic chain — the queries since
  the last break (≤ 3, "·"-joined, 750-char cap) — with the new query;
  earlier topics are never re-searched (e.g. a follow-up to query 4
  searches q4 + the follow-up, not q1–q3).
  A follow-up never changes the search type: the routed intent is pinned
  to the thread's origin intent (default topic search) even when the
  follow-up text alone decodes to another intent, and follow-up question
  chips ("Mögliche Vertiefungen") are generated ONLY for follow-up turns —
  an initial query carries none, and their generation degrades to empty
  instead of failing when the LLM returns malformed JSON (the sealed
  state token is always set, so the chain survives).
- **Slot-filling options** resolve under-specification: a clear intent
  with an unresolvable slot („wann war die letzte sitzung" → which
  Gremium?) answers an OPTIONS payload (`mode: "options"`, ≤ 12 bodies
  with their latest meeting date as example) instead of a guessed search;
  selecting one fills the slot (structured `option` request) and the
  scoped gremium query runs. Options fire only when the residual space is
  bounded — a named body ("… gemeinderatssitzung") routes directly.
- Wording: request = user input (fresh or follow-up, decided by intent
  routing); search = the database activity that follows routing.

### OParl endpoint: web2 migration (change `oparl-endpoint-web2`)

Karlsruhe moved the OParl endpoint to `https://web2.karlsruhe.de/ris/oparl`
(= defaults in `src/instanceConfig.py` / `config/instance.yaml`;
the web1-‘/ris-prefix’ rewrite rule is gone — web2 serves proper paths,
the rewrite mechanism stays for other instances). The STORED data was
migrated with `scripts/upgrade_oparl_urls.py` (structural, idempotent
rewrite of `oparlId` + data payloads across all OParl tables; 111,763
rows on the first run; re-running reports 0). Rollback: env override
`RISKI_OPARL__SYSTEM_URL=https://web1.karlsruhe.de/ris/oparl` + a config
`url_rewrites` entry.

### Wording: request vs search (change: fix-gremium-session-docs-thread)

- **Request** = a user input — fresh or follow-up. Requests go into intent
  routing; routing decides follow-up vs fresh topic (deictic markers +
  decision model), and a gremium-session request is head-of-chain.
- **Search** = the database activity (hybrid recall over the OParl tables).
  A request may trigger zero or one search; searches never precede intent
  routing in the pipeline UI flows.
- Chip articles: chips are backend-offered options — selecting one is
  transmitted as a structured `option` field (`{topic, example?}`, a
  deterministic follow-up), never as typed text.

### Site structure

The shell is a hash-routed single-page app with a **menu button** in the
navbar (dropdown with all pages, like klimaDashboard's header) instead of
a link row:

- `/` — home page with the search entry point
- `/work` — the search/exploration UI (summary, document list, network,
  timeline, map, detail panel)
- `/dokumentation` — German documentation: what riski is, the implemented
  RAG operations (OParl reverse-engineering, hybrid vector+fuzzy search,
  summaries/teasers, enrichments, query-guided result summary) and how to
  interact with it; ends with an outlook on knowledge extraction
- `/wissen` — future-work teaser (knowledge graph, stay tuned)
- `/datenschutz`, `/impressum` — placeholder legal pages

In production the API is expected under the same origin at `/api/...`
(the dev setup proxies `/api` to `localhost:8000` via vite; override with
`VITE_API_BASE`).

### How search works

Three recall signals are fused per entity type and then handed to the
rerank stage (see below — currently dropped in favour of the SystemOne
decision model):

1. **Lexical** — pg_trgm trigram similarity over the indexed `name`
   columns (Paper, File, AgendaItem, Meeting); each candidate carries its
   `lexical_sim` in the `match` provenance and a lexically-certain File
   survives the rerank cutoff (`search.lexical_rerank_override`).
2. **Name vectors** — pgvector cosine over `{item}_name_vecs` (embedded
   from raw names).
3. **Content vectors** — pgvector cosine over `contentEmbeddings` at chunk
   granularity (change: content-chunking): oversized documents (> 8.000
   bytes) are stored as heading-aware plaintext chunks (`File_chunks`) with
   one embedding per chunk; a file is recalled via its best-matching chunk,
   which is also the reranker's input (instead of the formerly clipped or
   LLM-summarized 8k text). Smaller documents keep a single vector
   (`chunk_index = 0`). Since change `unify-file-content-in-chunks`,
   `File_chunks` is the SINGLE text store — small documents carry their
   complete text as chunk 0, and the legacy `File.content`/`contentKind`
   columns are dropped (retrieval-equality verified pre/post migration,
   reports under `results/content-unification-*.json`). Rollback switch:
   `RISKI_CHUNK_RECALL=0` restricts the signal to single/head vectors.

Structured filters (`paperType`, year range, `AgendaItem.result`,
`Consultation.role`/`authoritative`, tags by scheme, district,
organization) are applied pre-fusion; results carry a match-type
provenance (`match`/`signals`: which signals found each entry, at what
distance, plus `lexical_sim` for lexical entries) and a facet listing for
filter dropdowns.

Fusion and gating are instance-configurable in the `search` section of
`config/instance.yaml` (change `fix-hybrid-search-ranking`; env
overrides `RISKI_SEARCH__*`):

- `fusion_mode: "scores"` (default) — per-signal normalized score blending
  with the calibrated anchors in `fusion_score_calibration`; `"rrf"` keeps
  the original rank-only reciprocal-rank fusion (kill switch).
- `fusion_weights` — lexical 1.5 > name-vectors 1.2 > content-vectors 1.0,
  so a direct name hit (e.g. "beteiligungsportal") outranks weak vector
  matches.
- `weighted_fusion: false` reverts to plain unweighted RRF.
- `per_signal` (default 100) — per-signal recall depth; the rerank gate
  runs over `rerank_max_candidates` (default 60) candidates *before* the
  final `top_k` cut, so deep content matches (e.g. minutes protocols with
  opaque names) can still surface.

Full explanation, formula and tuning guidance:
`docs/search-weights.md` (must be kept in sync with the code — sync rule
declared in both places). The reranker is currently dropped (`RERANK_URL`
unset → pass-through at 1.0) in favour of the SystemOne decision model for
query understanding; ordering therefore comes from fusion weights + the
lexical override, promoted by a **listwise chat rerank**: with no
cross-encoder configured, `search_stage` makes ONE `SUMMARY_MDL` call
(`rerank-listwise` prompts, `search.listwise_window` default 50,
keyword-centred snippets, strict-JSON verdict) that surfaces reluctant
matches — e.g. the Gemeinderat minutes "Protokoll GR 24.02.2026 TOP 3"
whose Beteiligungsplattform budget decision is only described in the
chunk body. `search.listwise_rerank: false` switches the stage off.

### Intent routing (`POST /ask`)

Natural-language questions are routed by a fast decision model (SystemOne
protocol, `src/pgIntentRouter.py`) against the intent definitions in
`config/intents.yaml` and answered by dedicated handlers:

- `ask_gremium_recent` — "was wurde im letzten Ortschaftsrat beschlossen":
  resolves the council (slot vocabularies from the DB), scopes to the most
  recently held meeting **that carries documents** (document-less OParl
  placeholder meetings are skipped with a note), interprets German month
  filters ("… im September" — missing year = current year; month frame
  extracted via an LLM call (`gremium-meeting-extract` prompts) with the
  regex fallback; empty months are stated explicitly instead of silently
  falling back), and answers meeting-centric: agenda topics + session
  documents ONLY — the session content is aggregated by direct DB queries
  (0.06 s; no graph is built at all), no timeline, no summary, no related
  documents and no follow-ups (a gremium session query is head-of-chain:
  the thread context is reset). The UI shows the topic list; each topic has
  a popup with the topic info (TOP, result, meeting date, gremium) and the
  document links — each file's stored download URL (the direct PDF link,
  never the OParL entry URL). The dangling chip sheet (chips + hint without card) is
  folded into the styled related-hints card. The thread/followup/chips state machinery is
  documented in `docs/request-thread.md` (state machine + sequence
  diagram).
- `ask_decision_date` — "wann wurde X beschlossen": scopes to
  decision-type documents and drops documents only linked to future
  meetings.
- `ask_location` — "informationen zum friedrichsplatz", "was passiert am
  friedrichsplatz", "friedrichsplatz": the query is matched against the
  street/district vocabulary via typo-tolerant trigram `word_similarity`
  (the full sentence is compared to each name — no tokenization; a
  location-suffix list only lowers the acceptance threshold). The matched
  location's geo association tables then become the retrieval path: all
  non-boilerplate-gated linked files and agenda items are candidates
  (deterministic recall, independent of embedding similarity), ranked by
  the same fusion/override mechanics as topic search (see above; reranked
  as usual when a reranker is configured). Broad locations are truncated
  newest-first (by attached meeting
  date) with the total hit count reported in the notes; narrowing is
  possible via the summary's exclude toggles or a more specific query.
  Unresolved locations fall back to unscoped topic search.

Unmatched queries answer as plain `search_topic` (hybrid search + summary);
an unreachable decision model degrades the same way. The decoder test
harness (`utils/test_intent_decoder_extended.py`) classifies example
utterances from the same config file.

### Running a second instance

The pipeline is instance-configurable (change `instance-agnostic-config`):
one config file + environment variables cover the OParl endpoint, data
directories, geo sources, city-specific matching rules and frontend
branding — no source edits needed for a second city. Resolution order per
value: **environment variable** (`RISKI_<SECTION>__<KEY>`, double
underscore nests, e.g. `RISKI_OPARL__SYSTEM_URL`, `RISKI_GEO__CITY`) →
**`config/instance.yaml`** (path override: `RISKI_INSTANCE_CONFIG`) →
**code defaults** (= today's Karlsruhe deployment; with no config file
everything behaves exactly as before). Database name/credentials resolve
via `DB_*`/`POSTGRES_URL` (env wins over `private.py`), model endpoints
via the `EMB_*`/`SUMMARY_*`/`CHAT_*`/`OCR_*` env vars.

```bash
# one-time: point at another OParl backend (verified public OParl 1.1
# target: Dresden — https://oparl.dresden.de/system, SOMACOS Session,
# single body "0001"; body IDs are zero-padded and MUST come from the
# system's bodies list, never be constructed)
export RISKI_INSTANCE_CONFIG=config/instances/dresden.yaml
export DB_NAME=riski_dresden                    # own database ...
# ... and own download folders via the config's paths.* section

# full bootstrap: schema, crawl+import, OCR, summaries/embeddings, geo
scripts/bootstrap_instance.sh          # --dry-run to print the plan first

# or serve an already-populated instance database
DB_NAME=riski_dresden uvicorn src.apiServer:app --port 8001
```

The second instance needs its **own database and own download folders** —
never share either with the Karlsruhe instance. The frontend reads
branding, legal links, map center and the default query from
`GET /instance` at startup (falls back to the Karlsruhe defaults when the
API is unreachable). City-specific matching rules in the config:
`rules.address_regex_city` (the geo-gate address-block heuristic),
`rules.venue_noise` (venue-boilerplate regexes),
`rules.haushalt_codes` (Karlsruhe `Haushalt THH <n>` document-type
codes — off for other backends), `rules.org_classification`
(organization name-regex rules), `geo.district_columns` (attribute names
of the districts GeoJSON), and `oparl.url_rewrites` (ordered regex
rewrites for fetched URLs; Karlsruhe's `/ris`-prefix fix is the default).

**Known limits:** LLM prompts stay German (per design). Creating the
second database works with the app role (CREATEDB), but the PostgreSQL
server's `pg_hba.conf` on this deployment only accepts the app role for
the one configured database name — adding a host rule for a new database
(or widening it to `host all <role> ...`, so future instances need no
server edits) is a one-time server-admin step the script checks for and
reports. Verified without that step: instance config resolution, live
body enumeration (Karlsruhe + Dresden), a real crawl into the configured
Dresden folders (no database involved), and full-suite Karlsruhe parity.

### Deployment-specific configuration (`config/`)

Two config files keep city-specific knowledge out of the code:

- **`config/lexical_stop_terms.txt`** — terms with no discriminative
  power (e.g. the city name). Stripped from both query and names for the
  lexical signal, and from the query before its name-vector embedding.
  The vector tables themselves stay decoupled: changing the list never
  requires re-embedding.
- **`config/meeting_web_url.txt`** — base URL of the public meeting
  calendar; the graph appends `termin-<meeting number>` (agenda items
  link to their `#dtop<top>` anchor). Missing file → no calendar links.

Both paths can be overridden in `private.py` / environment
(`LEXICAL_STOP_TERMS_FILE`, `MEETING_WEB_URL_FILE`).

### Map view for georeferenced queries

Queries that hit documents linked to streets or districts (e.g. "Rückbau
der Herrenalber Straße") get a **map view** at the bottom of the page.
The data is already there: `pgAddStreetRefs`/`pgAddDistrictRefs` link
agenda items to the Street/District tables, which carry GeoJSON
geometries (WGS84, no reprojection needed). The API exposes them as a
GeoJSON FeatureCollection under `GET /geo/{session_id}` — streets as
lines, districts as polygons, each popup naming the linked agenda items.
The frontend (`GeoMap.vue`, Leaflet — adapted from the klimaDashboard
project's `SimpleMap.vue`) loads the layer lazily, only when the search
result carries `geo_available: true`; the SummaryCard header then shows a
"Karte verfügbar — weiter unten" note.

The map shows only georeferences backed by real content. Address-block
mentions (letterheads, venue lines, contact blocks) are a known noise
source — street references extracted from them flooded the map with
streets that have nothing to do with the topic. Gating is two-layered: a
deterministic address-line heuristic (house number + PLZ Karlsruhe after
the name) classifies pure address mentions without an LLM, and the LLM
gate (`GeoGate`, `src/geoGate.py`) decides the rest — applied both at
write time (`pgAddFileGeoRefs`, `pgAddStreetRefs`, `pgAddDistrictRefs`)
and in the batch cleanup (`pgGeoGateCleanup`). A confident `boilerplate`
verdict hides the link from the map (`gate_status`
column on the four assoc tables; `NULL`/`unsure`/`content` stay visible — the
filter is deliberately permissive). The map scope is the summary pane's
**selected** documents (excluded/refused drop out live) — graph-side
auxiliary files and agenda-item links do not contribute once the summary
verdicts exist, so every popup label correlates with the document list.
Excluding or refusing a document via
the SummaryCard re-fetches `/geo`, so the map always reflects the enabled
document set. Re-run the cleanup after new imports:
`python src/pgGeoGateCleanup.py --dry-run` to review, then without the
flag to gate (see `docs/geo-gate-apply-2026-10-25.md` for the first full
run: 44,918 rows gated, 5,060 boilerplate verdicts across the four assoc
tables).

Point layers (POIs) are future work: e.g. road constructions from
transparenz.karlsruhe.de via the TBA geoserver WFS would add exactly the
"where is the Baustelle on my street" dimension.

### Summaries

The summary is a separate step (`pgResultSummarizer`), not part of the.
search: `/search` returns immediately, the frontend fetches `POST
/summarize` asynchronously and fills the SummaryCard when it arrives. The
stage-1 `/search` payload carries an additive `topical_summary` boolean
(change `rework-search-result-cards`): true when the query matches a kg
topic above the topical threshold (`topic_focus_for_query`), which enables
a topical summary. The frontend uses it to decide whether the related-hints
card (refinement chips + related documents, extracted from the SummaryCard)
is shown — it appears only WITHOUT topical focus. The `search_topic` result
view order is: summary → related hints card (conditional) → map → timeline
→ network graph; the top-10-files card and the unstyled related-documents
paragraph were dropped there (other intents locals).
The summarizer context is CHRONOLOGICAL (change
`summary-temporal-context`): documents present oldest first with their
date in the snippet header (`Datei N (TT.MM.JJJJ)`), file numbers
(`Datei N`) stay bound to the user's relevance-ordered list; both prompts
instruct temporal weighing (newer documents supersede older ones — the
summary reports the CURRENT valid state).

The summary is **query-guided** — it condenses ALL fetched documentThe summary is **query-guided** — it condenses ALL fetched document
teasers with respect to the question, states the question, and names the
key documents. Teasers (not full text) keep the LLM call fast.

Wide searches can fetch off-topic documents, so the summarizer first
evaluates each document against the question and summarizes only the
relevant ones. The per-document verdict (berücksichtigt /
nicht berücksichtigt) is rendered in the document list at the end of the
summary — the model's own refusal note is parsed for the machine-readable
verdict (map gating, pre-exclusion) but stripped from the displayed text,
since the list already carries it. A provenance footer states the
model, endpoint and token usage — plus inference time, energy and
emissions when the endpoint reports them (`remote.chat` passes the
`usage`/`impact` fields through). The footer is part of the stored
summary and therefore included in the PDF export.

**PII guard (change `summary-pii-guard`)**: summaries never render person
names. Architectural layers: (1) the document context entering the prompt
is scrubbed BEFORE generation — `Person`-vocabulary names become
consistent pseudonyms `[PERSON_n]` (the model cannot copy a name it never
sees); (2) the model output is verified with the same detector and
redacted deterministically (`[PERSON_n]` / `(Name entfernt)`, no repair
LLM); (3) the prompts are positive-rule only. Ingest-level scrubbing of
the stored documents (incl. third-party names via NER) is a planned
follow-up change.

**PII-masked text mirrors (change `mask-pii-text`)**: storage-level
protection in front of the guard. The mirrors `File_chunks.text_pii` and
`File.teaser_pii` are written AT WRITE TIME by the pipeline (`pgChunks`
stores the masked chunk mirror with every INSERT, `pgTeasers` the masked
teaser mirror with every write) and maintained on every update run by the
trailing `pii_masks` phase (unconditional catch-up + `--force` rebuild) —
verbatim mirrors of `text`/`teaser` in which every word-boundary occurrence
of a `Person` name is replaced by a same-length run of "X" (chunk offsets
`char_start`/`char_end` stay valid; generic address forms like
"Herr"/"Frau" are not masked). The result summarizer reads the mirrors
instead of the raw columns when `pii.use_pii_text` is enabled (default
`true`; config file or env kill switch `RISKI_PII__USE_PII_TEXT=false` —
maintenance continues regardless, so re-enabling is instantly safe), with
per-row fallback to the raw column when a mirror is not yet backfilled.
The scrub/redact layers above stay active as defense-in-depth. Run
`python -m src.update.pgPiiMask --force` after Person imports changed
names (length checks cannot detect those).

The refusal verdict is machine-parseable (`result["summary_refused"]`):
refused documents are listed by their `Datei <Nummer>` identifier from
the prompt's numbered document list, and the map view gates on it —
georeferences from refused documents are excluded (the frontend refetches
`/geo` when the verdict arrives). The refusal strictness is a prompt
lever (`_SYSTEM_PROMPT` in `src/pgResultSummarizer.py`): if refusals feel
too aggressive — e.g. topically related documents dropped as redundant —
tighten the instruction to refuse only clearly unrelated documents; if
noise leaks through, sharpen it in the other direction.

#### Refine and per-file control

The summary is built from the fast **teaser layer**; a **"Verfeinern"**
button in the summary pane re-runs the summarizer with each included
file's **query-matched chunk** — the piece of the document the search
phase found (chunk index carried in the file's match metadata; change:
fix-result-summarizer), with content/teaser fallback for files without a
chunk signal. The prompt header names the layer, and the previous summary
stays visible while the refined one is generated. The document list
(checkbox, name as download link, berücksichtigt/nicht berücksichtigt)
renders once — directly under the summary text and in the PDF export —
driven by the structured per-file metadata: excluding a file removes it from the summary's document set and
re-runs the summarizer over the remaining files (always the content
layer, since it follows a user action). Files the model refused start
excluded. Both features call `POST /summarize {refine, exclude}`;
exclusions persist in the session until the next search.

Teasers themselves are chunk-aware: for chunked documents all chunks are
pre-summarized and reduced into the ONE document-wide teaser (≤ 120% of a
chunk), so the teaser covers the whole document instead of only the head
stored in `File.content` (change: fix-result-summarizer).

### Performance instrumentation

`src/timing.py` provides `@timed` / `timed_block` (stdlib-only) used
across the search pipeline, including per-signal hybrid timings.
Instrumentation is **off by default** (production servers stay quiet);
enable with `RISKI_TIMING=1` — output goes to the `riski.timing` logger.
Verbose pipeline diagnostics (hybrid recall, reranking details, timeline
construction) log at DEBUG level under `riski.timeline` and are likewise
hidden by default; raise the level to see them, e.g.:

```bash
RISKI_TIMING=1 uvicorn src.apiServer:app --port 8000 --log-level debug
```

For production, keep defaults and consider `--no-access-log --workers N`.

### Request-flow debug trace (API)

Separate from timing, the whole API request flow can be traced
end-to-end (change: api-debug-logging): every incoming query, the intent
route decision with its reasons, recall stages, kg enrichment and the
response sent to the frontend — one JSON line per event in
`log/api_debug.log`, correlated by a per-request id:

```bash
RISKI_API_TRACE=1 uvicorn src.apiServer:app --port 11384
grep '"event": "api_query"' log/api_debug.log   # find a request id
grep '"req": "<id>"' log/api_debug.log          # reconstruct that request
```

Off by default (no file, no overhead, no behavior change). Entry format,
event catalogue and operations notes: see `API.md`
(§ "Debug trace").

## Tests

```bash
python -m pytest src/tests -m unit          # fast, mocked, no network
python -m pytest src/tests                  # full suite incl. live DB integration
python -m pytest src/tests -m integration   # only live-DB / live-endpoint tests
```

**(suite policy, change `fix-stale-test-fixtures`):** the baseline is GREEN in
unit runs (741 passed) with exactly ONE known failure in full runs — the
`test_unit_oparlUpdate::first_run` audit-log flake (tracked by the
audit-log change). Live-corpus data must be asserted corpus-relative
(from payload `total_files` etc.) — frozen absolute counts actively fail
when Karlsruhe's imports grow, and stale-fixture failures are treated
like product regressions. See
`openspec/archive/2026-11-25-fix-stale-test-fixtures` for the policy
capability spec.

Integration tests run against the real `riski_agentic` database but only touch
`test_*`-prefixed tables, and skip automatically when credentials or live LLM
endpoints are unavailable.

## Further reading

- `docs/` — database DDL, pg reports, street-name data, visualisation notes
- `docs/20261023-hermes/` — cross-repo analysis of related Karlsruhe-RIS projects
- `openspec/specs/` — capability specs describing the intended behaviour of each module (`search-api`, `network-view`, `result-summarizer`, `semantic-search`, `data-enrichment`, …)
- `openspec/changes/archive/` — implemented change histories (incl. the 2026-10-23 search/network work)
- `config/` — deployment-specific settings (lexical stop terms, meeting calendar base URL)
- `utils/` — auxiliary tooling (video trailer generation, knowledge-graph experiments, street geometry helpers)

## Incremental update — implementation status

Implemented and verified as of 2026-10-24 (archived change
`openspec/changes/archive/2026-10-24-incremental-oparl-sync/`; the DB is
current through 2026-10-14 via the documented data update workflow). The
timestamp cursor lives in the database (`oparlUpdateRuns` table — sole
source of truth, see the archived change `track-oparl-update-runs`).

| Planned | Status in the current code |
|---|---|
| Timestamp cursor tracking | ✅ The `oparlUpdateRuns` table stores each run's baseline and end state in the database (DB is the sole source; `last_run.txt` was removed entirely). |
| `?modified_since=`/`?created_since=` queries | ✅ Every collection (all 9 Karlsruhe types incl. files/memberships/organizations/locations) is requested with `modified_since` first (captures modified-after-creation entities); `created_since` is the fallback. NOTE: the parameters must use the underscore spelling from the OParl 1.1 spec — the API **silently ignores** the camelCase variant (`modifiedSince`), which an earlier version of this crawler used. Page size `limit=1000` cuts pagination requests ~100×. |
| Endpoint-capability detection and fallback | ✅ When an endpoint provably ignores a filter (older resources returned) or rejects it (HTTP error), the crawler falls back — first to the other parameter, then to a full fetch with a warning. Fallback usage is visible in the run row (`oparlUpdateRuns.full_fetches`). |
| Cover *modified* records, not only created ones | ✅ Via `modified_since`-first (see above). |
| One-command synchronisation | ✅ `src/riskiUpdate.py` orchestrates snapshot → sync → enrich → report (criticality classes, stage ledger, report — see "Data update workflow"); `src/syncIncremental.py` runs the incremental crawl and then `pgGen`'s import against the crawl output. The run row is finalised (and the baseline advanced) only after a successful import; on failure the baseline is reset to the pre-crawl window. |
| Idempotent upsert (`ON CONFLICT DO UPDATE`) | ✅ `pgGen.insert_all` upserts on `oparlId`, updating only when the incoming `modified` timestamp is newer. |
| Graceful shutdown / cursor persistence | ✅ `SIGINT` is caught; the run is recorded with `success=false` and the items collected so far are persisted. |
| Unit tests (timestamps, shutdown) + mocked integration tests | ✅ `src/tests/test_unit_oparlUpdate.py`, `src/tests/test_unit_oparlRunLog.py`, `src/tests/test_unit_syncIncremental.py`, `src/tests/test_integration_oparlRunLog.py`, `src/tests/test_integration_syncIncremental.py` (rollback-only DB writes). |
| README documentation | ✅ This section + the data update workflow above. |

**Verified against the live API** (2026-10-24): a real `syncIncremental`
run recorded the baseline advance (2026-02-19 → 2026-10-24) with the
import in the same run, and operator reruns complete in minutes (crawl
seconds-to-minutes + ~3.5 min parallel import). Two live-API findings from
the verification shaped the implementation: the underscore parameter
spelling and the per-page filter validation (see the workflow section).

## Potential improvements

Ideas that apply to this repo, distilled from `docs/20261023-hermes/riski-improvement-report.md`
(which also covers the related syndication/viewer/desinformationssystem projects):

**Recently implemented** (2026-10-23, see `openspec/changes/archive/`):
canonical tag model with provenance (`pgTagMgr` + `pgCategorise`, papertype
backfill at 100% coverage), hybrid multi-signal search with faceted
filters and match-type provenance, name vectors for all entity tables,
the network graph view with OParl association edges, the FastAPI search
API, and query-guided async summaries.

**Recently implemented** (2026-10-24): `modified_since`-first incremental
crawling for all collections with capability fallback and run-row
visibility (`oparlUpdateRuns.full_fetches`), one-command synchronisation
(`syncIncremental`), batch PDF OCR (`pgOcr`, Mistral backend, first-12-pages
cap for large documents), targeted incremental embeddings
(`pgAddSummaries --embed-missing`), the missing
`contentEmbeddings.oparlKey` unique constraint (self-healed at startup),
and a data update that brought the DB from 2026-05-21 to 2026-10-14
(archived changes: `2026-10-24-incremental-oparl-sync`,
`2026-10-24-summary-refine-file-control`).

**Recently implemented** (2026-10-24, later the same day): the summary
pane's **"Verfeinern"** refinement — re-runs the query-guided summarizer
with full document content (no document selection, complete overview with
Datei-N references, 900-word budget), a single interactive document list
with per-file include/exclude toggles (exclusion set is authoritative
server-side), download URLs on every file, and the model's refusal note
parsed but no longer displayed.

**Recently implemented** (2026-10-27): intent-routed question answering
(`POST /ask`) extended with the `ask_location` intent — typo-tolerant
location resolution via trigram word similarity over the street/district
vocabulary, retrieval through the geo association tables (deterministic
recall of all gated-linked documents), newest-first truncation with a hit
count for broad locations, and ambiguity notes for similar place names
(change `add-location-intent`).

**Recently implemented** (2026-10-30/31): query-matched-chunk refinement —
the summary's "Verfeinern" reads the piece of each chunked document the
search actually matched (instead of the stored head chunk) and teasers are
generated map-reduce over all chunks, one true teaser per document
(`fix-result-summarizer`); the network graph stops at Organisation nodes
(no more organisation hubs) with a documents/full scope toggle, defaulting
to the top_k documents' neighbourhood (`disable-organisation-expansion`);
and query sanitation (letters/umlauts, digits, punctuation, 250 chars —
HTTP 400 otherwise) plus a snapshot-served landing view for the default
query (`sanitize-queries-and-initial-response`).

**Recently implemented** (2026-11-01): post-chunking embedding upsert fix —
`pgAddSummaries` still upserted embeddings with `ON CONFLICT (oparlKey)`
after the uniqueness migrated to `(oparlKey, chunk_index)` (constraint
mismatch, aborted the run); the small-document path now targets
`(oparlKey, chunk_index)` with `chunk_index=0`, the `Embedding` model
carries the matching constraint, and both embedding paths run in
savepoints so a failed embedding no longer aborts the whole transaction;
`pgTeasers` rolls back after a failed teaser `UPDATE` for the same reason.

**Recently implemented** (2026-11-01, teasers-cli-parity): `pgTeasers` now
uses the shared infrastructure like every other backfill script — the
database connection resolves via `src.db` (the `-u`/`-p` credential flags
are gone) and LLM calls go through `src.remote` with the configured
**summary model** (`SUMMARY_URL`/`SUMMARY_MDL`, legacy `LLM_URL`/`LLM_MDL`
honoured) instead of the script-local `RISKI_LLM_*` envs; `--model`
overrides the model for one run. Retry/backoff/429 handling is inherited
from the shared client, teaser content behavior (map-reduce over chunks,
word budget, 120% ceiling, filters) is unchanged.

**Still open:**

- **Location clarification dialog** — broad location answers currently
  truncate to the newest documents with a hit-count note; an interaction
  loop (present the count, ask for period/topic, re-search the linked set)
  would give directed search over the full hit set.
- **LLM tag backfill for remaining items** — name-regex misses escalate
  to the teaser-based LLM pass; `python src/pgCategorise.py all`
  continues it (idempotent/resumable). File coverage is at ~99.8%,
  AgendaItem at ~28% (the remaining backlog).
- **Submitter/faction facet** — OParl `originator*`/`submitter` fields are
  unpopulated in this corpus (verified by spike); would need rule-based
  derivation like the desinformationssystem project's `submitter.py`.
- **Semantic-similarity edges** — pairwise cosine over `contentEmbeddings`
  within an answer set, rendered as a "mesh" layer in the network view.
- **`/ask` endpoint** — contextual follow-up questions with LLM query
  rewrite against the session context (session store already in place).
- **graphGL 3D renderer** — time as third axis / color, behind a toggle.
- **Full text in Postgres** — raw text lives on disk only; a bounded
  `fulltext` column + tsvector would enable FTS beyond name trigrams.
- **Name-vector backfill** — `pgBackfillNameVecs` covers ~97–98% per table.
