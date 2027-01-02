# kgMigrateKnit — SQLite → PostgreSQL kg migration (legacy backfill tool)

> **Change kg-store-postgres-cutover (2027-01):** the kg stage
> pipeline writes the `kg_*` layer of `riski_agentic` DIRECTLY — there
> is no staging store and no migration phase inside the update chain
> (`scripts/kgUpdateVerify.py` phases end after the authors/tune
> stages; the former SQLite store-backup step is retired too — the kg
> layer is covered by the run's PostgreSQL snapshot). `kgMigrate`
> survives as the LEGACY BACKFILL tool that imports the retired
> `results/kg_statements.sqlite` verbatim and is then archived with
> the file itself. The pre-cutover sections below document the
> historical continuous-import behavior.

> **2026-12-02 update (kg-tuning-import):** the tag phase is an
> explicit, verified import into the unified `tag_assignments` store —
> `verify_tag_counts` covers the stable-key set (pair-invalid rejects
> and unresolved documents are counted separately, a coverage deficit
> fails the run). The `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers`
> mirrors are retired to schema `tag_retired` — the migrator creates
> and writes none of them (evidence:
> `docs/tag_vocabulary.md`, "kg tag mirror retirement"). A grounding
> phase materializes the validated per-pair grounding facts as
> `kg_groundings` records (rismdl-side population of its own
> `Grounding` table is deferred to the generic-datamodel migration).
> The kg pair/statement layers below are unchanged.

`src/kg/kgMigrate.py` moves the kg prototype store
(`results/kg_statements.sqlite`) into `riski_agentic` as the typed
`kg_*` layer. Changes: `kg-postgres-integration`, `kg-tuning-import`,
`kg-store-postgres-cutover` (backfill role).

## Cutover backfill runbook (`--import-sqlite`)

The retired SQLite store is the source of truth for this run — import,
never regenerate. Preconditions:

1. **Idle chain**: no kg stage is running (`kgUpdateVerify` processes
   are quiet) — the layers must be frozen during the import so the
   resume ledger (`pairs.status`) reads consistently.
2. **PostgreSQL pre-run snapshot**: take a fresh pg_dump first (the
   regular update run does; for a manual run:
   `python -m src.db.db_snapshot` — rollback point).
3. Steps:

```bash
# 1) freeze + plan (NO pg writes): deterministically selects ~10
#    statement-bearing pairs (stratified) into the golden manifest and
#    prints the planned table counts + resolution class listing
python -m src.kg.kgMigrate --import-sqlite

# 2) review the manifest (evidence: results/g_backfill_golden_sample.json)
less results/kg_backfill_golden_sample.json

# 3) apply: verbatim import + gates (counts scoped to source keys —
#    deficit fails, historical surplus reported; status distribution
#    equality; golden field comparison with the pre-run pg freeze)
python -m src.kg.kgMigrate --import-sqlite --apply
```

4. Acceptance: the run prints
   `cutover gate ok: statuses={...} historical-surplus={...}` with the
   per-status distribution matching the SQLite source and
   `golden_problems: []` sampled pairs carried over field-identically
   (fields_json compared canonically; pg JSONB normalizes key
   order/whitespace; pg `session_date` compared at day precision;
   historical pre-cutover rows on the sampled pairs reported as
   retained evidence). Then run one
   full `python scripts/kgUpdateVerify.py` — the kg phases write pg
   directly, no migrate phase appears in the log, and the statements
   stage resumes without re-billing extracted pairs.
5. Archival: record the file digest AT ITS ARCHIVED STATE (the
   pre-backfill md5 was never separately captured — the frozen golden
   manifest is the recorded pre-state evidence, and the manifest-identity
   check re-proves the file unchanged since its freeze):
   ```bash
   md5sum results/kg_statements.sqlite \
       > results/kg_statements.sqlite.retired-<date>.md5
   mv results/kg_statements.sqlite \
      results/kg_statements.sqlite.retired-<date>
   ```
   (never delete; the manifest + gate JSON stay on `results/` as
   migration evidence; see `docs/kg-sqlite-migration.md` §6 for the
   hash-anchor procedure and §3 for the evidence-bearing freeze).

> Full reference: **`docs/kg-sqlite-migration.md`** (why, fidelity
> inventory per table, gate mechanics, verification evidence and
> rollback — the one-time migration is documented there in one place).

## Commands (legacy continuous import)
## Commands

```bash
# dry run (default): planned counts + sid-resolution miss classes,
# tag phase profile (distinct keys / unresolved docs / pair-invalid),
# grounding anchor classes — no writes
python -m src.kg.kgMigrate

# apply: DDL (idempotent) + imports + verification gates + cursor
python -m src.kg.kgMigrate --apply

# partial phases
python -m src.kg.kgMigrate --apply --skip-tags       # statements pass only
python -m src.kg.kgMigrate --apply --skip-grounding  # no kg_groundings import
python -m src.kg.kgMigrate --apply --skip-statements
```

### Inspecting the kg JSONB payloads (read-only)

`scripts/kgJsonbSearch.py` greps the raw JSONB payload columns
(`kg_groundings.facts_json`, `kg_statements.fields_json`) the way one
would write `SELECT * FROM kg_groundings WHERE facts_json ILIKE '%<term>%'`
— a query that fails outright on JSONB. It matches
case-insensitively anywhere in the serialized payload (keys and values
alike, `payload::text ILIKE`), AND-combines multiple terms, connects via
the readonly role and issues SELECTs only.

```bash
# both tables, readable blocks (default, display capped at 50)
.venv/bin/python scripts/kgJsonbSearch.py nemotron

# one table, exact totals only, machine-readable JSON Lines
.venv/bin/python scripts/kgJsonbSearch.py --table statements Saarbrücken
.venv/bin/python scripts/kgJsonbSearch.py --count nemotron
.venv/bin/python scripts/kgJsonbSearch.py --raw Saarbrücken | jq .payload
```

For narrative topic reports grounded in the same kg layers plus the
communal newsletter corpus, see `docs/kgTopicStories.md`
(`scripts/kgTopicStory.py`).

## Semantics

* **Idempotent by construction** — every import is an upsert on a
  stable key; repeat runs merge deltas (critical while the SQLite bulk
  keeps appending — the migrator skips the live-writer race by
  verifying against a BASELINE snapshot and reporting the post-baseline
  residue as "picked up next apply").
* **Sid resolution** — declarative `LEFT JOIN "Paper"/"Meeting"/"File"`
  on oparlId/oparlKey inside the migrator; misses are listed by class
  (paper_unresolved / *_deleted / doc_key misses) before any write.
* **Outcome merge priority** — `kg_signal_priority()` (priority: db-
  partial < vector < regex < protocol < db-column): stronger evidence
  upgrades a pair's outcome, weaker evidence never downgrades it.
* **Statements as JSONB** — strict parse, malformed rows reported (not
  silently coerced); freshness via `kg_statements.updated_at` /
  `kg_pairs.updated_at` + `pipeline_version`.
* **Tag phase (gated import)** — staged `file_tags` rows publish into
  the unified store via `TagManager(store_only=True, scheme="file-tags")`
  with write-time registry pair validation (sources `sysone`/`llm-kg`);
  unresolved documents are skipped and counted, first-wins keeps the
  stable `(item, concept, scheme)` key, and `verify_tag_counts`
  measures stable-key coverage after the phase (deficit → run fails).
  The former kg_* tag mirrors are retired (`tag_retired`). Only
  `kg_file_meta` (pair/file metadata) remains a direct mirror.
* **Grounding phase** — `stage='grounding'` facts re-validate against
  the 15-key grounding-keys vocabulary (invented keys drop with a log
  entry; empty bags are not imported, counted as failures) and upsert
  one `kg_groundings` record per pair, anchored at the pair's response
  document (fallback: first attached document; pair-only key when the
  anchor cannot resolve). Gate: `verify_grounding_counts` (prepared vs
  imported + failures). Provenance (change: nemotron-import):
  `facts.provenance` carries `model` + `provider` next to the stage,
  method, confidence, `updated_at` entries. Both backfill waves ran in
  2026-12-03 (`--grounding-only`: 8,269 + 45 emitted; the first wave is
  `model/provider = backfill` for pre-nemotron pairs, the second wave
  inherited `nvidia/NVIDIA-Nemotron-3-Super-120B-A12B`/`deepinfra` from
  the statements' `extraction_meta`) — published total 8,314.
* **Retirement** — `deleted=true` sources and sid-resolution misses
  mark pairs `status='retired'`; evidence rows are never deleted.

## Cursor

`kg_ingestion_runs` (stage, last_synced_at, last_status, last_count):
the single source of truth for what has been ingested; mirrors
`oparlUpdateRuns`. Current state after first apply:
`('migrate', 'ok', 8301)`.


## Field-level failure flags (2026-11-20)

`kgFlagFailures.py` writes per-field failure flags into
`kg_statements.fields_json` (`_flags` marker + `_flagged` note block,
suspect values blanked). The migrator's statement upserts refresh
`fields_json`, so flagged statements sync to the `kg_*` layer on the
next apply. Convention: `_flags` keys reference the FIELD keys
(request/response statements); consumers filter
`fields_json ? '_flags'` (JSONB path) instead of parsing reasons.

## Update-workflow verification (task 4.1, 2026-11-20)

`scripts/kgUpdateVerify.py` proves the kg phase chain inside the
riskiUpdate phase pattern (snapshot → phases → baseline delta → JSON
report) without merging the pending `unified-update-pipeline`
orchestrator. Run:

```bash
.venv/bin/python scripts/kgUpdateVerify.py --snapshot-only
.venv/bin/python scripts/kgUpdateVerify.py            # full
.venv/bin/python scripts/kgUpdateVerify.py --dry-run
.venv/bin/python scripts/kgUpdateVerify.py --skip-statements
```

Verified live 2026-11-20: snapshot 963 MB (TOC-verified), 9/9 phases ok
(ident/chains/protocols/abstimmung/statements/tags/authors/tune/
migrate), delta 0 on the converged store (correct — nothing new to
ingest), report at `results/kg_update_verify_<date>.json`. When
`unified-update-pipeline` lands, each phase function ports 1:1 into its
registry (best-effort class; `migrate` cursor-gated).

## Store keys swapped web1 → web2 (2026-12-02)

The `oparl-endpoint-web2` change (2026-11-25) migrated the OParl tables
(`Paper.oparlId` / `Meeting.oparlId`) from
`https://web1.karlsruhe.de/…` to `https://web2.karlsruhe.de/…`, but the
kg stores kept the old host — so pair keys (`paper|meeting` URL
composites) stopped resolving: the dry-run reported `0/8301` pairs
resolved (`paper_unresolved`/`meeting_unresolved` = 8301 each).

Fix applied 2026-12-02 (host-only substitution, content kept): every
`https://web1.karlsruhe.de` occurrence replaced with
`https://web2.karlsruhe.de` in

* SQLite store `results/kg_statements.sqlite` — `pairs.pair_key` /
  `paper_key` / `meeting_key`, `pair_documents.pair_key` / `doc_id`,
  `file_meta.pair_key`, `statements.pair_key` + `fields_json` (incl.
  `modifies` pair references), `crosschecks.pair_key`,
  `pair_links.prev/next_pair_key` (backup:
  `results/kg_statements.sqlite.bak-web1-2026-12-02`);
* PostgreSQL `kg_pairs.paper_oparl` / `meeting_oparl` and
  `kg_statements.fields_json` (jsonb, re-parsed after replace).

KG row counts unchanged. Post-fix dry-run: `8301/8301` resolved, all
miss classes 0, zero planned writes. No `src/kg` code carried web1 —
keys always came from the DBs/config (`system_url`); legacy host
rewrites stay handled by the `url_rewrites` mechanism
(`config/instance.yaml`, change `oparl-endpoint-web2`). Also fixed the
dry-run miss reporter which crashed when listing sample keys
(`kgMigrate.py` — logs `first: <sample>` now).
