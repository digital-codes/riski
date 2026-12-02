# kgMigrateKnit — SQLite → PostgreSQL kg migration

> **2026-12-02 update (adopt-rismdl-tag-schema):** tag/qualifier data no
> longer targets `File_tags_assoc` scheme `kg-topic` — imports write the
> unified `tag_assignments` store (registry `file-tags` scheme,
> `TagManager` `store_only=True`); the legacy tag tables are retired to
> schema `tag_retired` (see `docs/tag_vocabulary.md`). The kg pair/
> statement layers below are unchanged.

`src/kg/kgMigrate.py` moves the kg prototype store
(`results/kg_statements.sqlite`) into `riski_agentic` as the typed
`kg_*` layer. Change: `kg-postgres-integration`.

## Commands

```bash
# dry run (default): planned counts + sid-resolution miss classes, no writes
python -m src.kg.kgMigrate

# apply: DDL (idempotent) + imports + verification + cursor bookkeeping
python -m src.kg.kgMigrate --apply

# partial phases
python -m src.kg.kgMigrate --apply --skip-tags    # statements pass only
python -m src.kg.kgMigrate --apply --skip-statements
```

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
* **Tag path via TagManager** — `pgTagMgr._VALID_SOURCES` now includes
  `sysone` / `llm-kg`; associations carry scheme `kg-topic` with
  per-row confidence and `*_tags_assoc.updated` freshness timestamps;
  the partial unique index on `(oparl_key, tag_id, scheme)` makes the
  upserts possible (review finding 2).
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
/home/agent/bin/python3.14 scripts/kgUpdateVerify.py --snapshot-only
/home/agent/bin/python3.14 scripts/kgUpdateVerify.py            # full
/home/agent/bin/python3.14 scripts/kgUpdateVerify.py --dry-run
/home/agent/bin/python3.14 scripts/kgUpdateVerify.py --skip-statements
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
