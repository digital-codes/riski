# Design — kg store PostgreSQL cutover

## Context

Today every kg stage holds a `sqlite3` connection (`KgStore(path)`) to
`results/kg_statements.sqlite` (schema in `src/kg/kgStore.py: pairs,
pair_documents, file_meta, tags, file_tags, qualifiers, doc_qualifiers,
statements, crosschecks, pair_links` + additive `pre_stage` /
`pair_documents.verify_note`). The chain (`scripts/kgUpdateVerify.py`,
wrapped as `src/riskiUpdate.py::_phase_grounding`) runs
identify → chains → protocols → abstimmung → statements → tags →
authors → tune → **migrate**, and the trailing `kgMigrate --apply`
publishes the SQLite rows into the already-provisioned `kg_*` tables of
`riski_agentic` (`kg_pairs`, `kg_pair_documents`, `kg_pair_links`,
`kg_statements`, `kg_crosschecks`, `kg_file_meta`,
`kg_groundings`, `kg_ingestion_runs`; DDL in
`src/kg/kgMigrate.py::ensure_ddl`). Tag rows flow store →
`kgMigrate` → `pgTagMgr.TagManager` validate → `tag_assignments`
(`file-tags` scheme; mirrors retired to `tag_retired`).

Key semantics that must survive the cutover:

- **Resume ledger**: `pairs.status` drives every stage
  (`store.pairs_by_status('identified')` + `set_pair_status(pair,
  'statements')` in kgStatements); kgTune resets failed pairs back to
  `identified` for re-extraction.
- **Pair/document keys**: SQLite keys are OParl strings
  (`pair_key = "<paper_oparlId>|<meeting_oparlId>"`, `doc_key =
  File.oparlKey`); the pg layer keys on `pair_id`/`file_sid` surrogates
  with oparl columns retained.
- **Upsert-only writes** everywhere (WAL/busy_timeout 300 s today; the
  chain runs concurrent-free stages, and kgCrossCheck may run alongside
  extraction).
- **Statement rows are pair-level today**: `doc_key` is NULL for
  request/response/grounding/link/author rows; the importer already
  collapses on `(pair_id, stage, COALESCE(doc_sid,0))`. The existing
  import SHEDS the doc dimension — under direct write keep the row
  shape identical (doc_sid kept NULL; the column/unique index already
  supports doc-level rows).
- Reporting readers (`kgStats`, `kgExport`, `kgModelSelect`,
  `kgFlagFailures`, kgStatus doc) read the store via `store.conn`
  raw SQL — they become pg reads over the same API.

## Goals / Non-Goals

**Goals:**
- One store: kg stages read/write the `kg_*` layer in `riski_agentic`
  directly; SQLite leaves the active path entirely.
- Keep every stage's CLI, flags and console contract unchanged where
  possible (`--store` becomes functionally inert rather than removed,
  so deployment cron commands don't break).
- One-off data migration with verification gates; no data loss and no
  re-derivation of LLM work.
- The chain loses its migrate/backup phases; riskiUpdate's grounding
  phase contract stays intact.

**Non-Goals:**
- No schema redesign of the `kg_*` families (DDL stays as shipped by
  `ensure_ddl`; only additive pieces if a column proves missing).
- No rewrite of stage business logic (prompts, signal priorities,
  verification gates) — only the store plumbing.
- No API-server/search changes (`kgQueries` already reads pg).
- The archived SQLite file stays on disc as cold evidence; no deletion.

## Decisions

**D1 — API-parity rewrite of `KgStore`, not per-module SQL
porting.** `src/kg/kgStore.py` keeps its method surface
(`upsert_pair`, `pairs_by_status`, `upsert_document`, …, plus
`docs`/helpers) backed by the pg tables; `store.conn.execute(SQL,
params)` raw call sites get a thin `store.query(sql, params)` passthrough
(sqlalchemy `text()` under the hood) so the ~15 raw-SQL blocks in
stage modules need only dialect fixes, not rewrites. Rows become
dict-like (`._mapping`) with `sqlite3.Row` field access; modules keep
`row["field"]` syntax. Alternative (full per-module redesign of the
raw queries) rejected: same behavior with far higher regression risk
across 16 modules.

**D2 — Pair-key bridge in the store, not per-module.** Keep the
composite `pair_key` string (`paper_oparl|meeting_oparl`) as the API
key: `KgStore` resolves it to `pair_id` through a per-instance cache
(`SELECT pair_id FROM kg_pairs WHERE paper_oparl/meeting_oparl`),
writing pairs by upsert on the `(paper_sid, meeting_sid)` unique
constraint; sids resolve via `"Paper".."oparlId"` / `"Meeting"`
(RO reads through the same engine). `doc_key` → `file_sid` resolution
the same way (oparlKey join, cached). This is the semantic the
migrator already implements; it just moves under the store.

**D3 — Store lifecycle = one connection per process via
`src.db.get_engine()`.** `KgStore()` no-op-arg constructor binds to the
shared engine (RW default like `kgMigrate.main`); `args.store` /
`DEFAULT_STORE` string flags remain accepted but select nothing
(sqlite path ignored; optional `--store pg` alias documented). The
`close()`/context invocation sites keep working. `lock_timeout`
bounded writes replace the busy_timeout pragma. Backup API/rotation
and WAL pragmas retire with the file.

**D4 — Tag writes go straight to `TagManager`.** `kgTagSystemOne`
replaces `store.upsert_file_tag/upsert_doc_qualifier/...` with the
unified-store write path (reuse `kgMigrate.import_tags` internals as a
shared helper), so the staging tag tables disappear from the live path
and the `kg-tag-integration` contract holds unchanged. `kgTagSchema`
writes the tag vocabulary description list through the same helper.
The SQLite `qualifiers` FK gate stays as extraction-time sanity only.

**D5 — Grounding folds materialize `kg_groundings` in the stage.**
The statement stage emits its `stage='grounding'` bag row AND the
anchored `kg_groundings` record immediately (fold + registry
validation + anchor resolution extracted from `kgMigrate.import_grounding`
into a shared helper consumed by both). Removes the last
publish-after-the-fact dependency. kgTune's verdict resets and
crosschecks write in place. `kg_ingestion_runs` cursor: stages record
their own row row (stage name = module stage id, matching today's
migrator bookkeeping).

**D6 — One-off backfill = `kgMigrate --import-sqlite`.** Same tool
gains a `--import-sqlite` mode completing what the current importer
does not carry: (a) real `pairs.status`/`pre_stage` (today's delta
path hardcodes `'identified'`), (b) statement `doc_sid` where
resolvable (kept NULL where SQLite also had NULL — no fabrication),
(c) file_meta, verify_note (already carried), links, and (d) row-count
+ spot-value verification gates (extended to status distribution
checks). **Golden sample gate**: the dry run freezes ~10
statement-bearing pairs as a manifest (`results/kg_backfill_golden_sample.json`)
BEFORE any apply write — selection is deterministic (stable hash
ordering) and stratified: request+response statement pairs, a
grounding-stage pair, an author-stage pair, a chain/pre_stage pair, a
verify_note attachment, both a passed and a failed crosscheck, and one
pending (`identified`) pair; the apply recomputes the same selection
against the untouched source, migrates, and compares the landed pg
rows field-by-field (pairs, pair_documents incl. verify_note, all
statement stages incl. grounding bags, crosschecks, status/pre_stage)
with JSON payloads compared canonically — parsed-content equality, not
raw string bytes, because pg JSONB normalizes whitespace/order — plus
NULL-aware doc-key normalization. Any mismatch fails the gate before
"success" is claimed, and the manifest is kept in `results/` as the
cutover evidence.

**Deployment finding (2027-01-02, ka-ris host) — gate v2.** The first
deployment run failed the gates on a PRE-POPULATED kg layer: (1) the
SQLite ledger carries ISO timestamps while pg `session_date` is a
DATE (day precision) — the golden compare now truncates to the day
string; (2) historical pre-cutover rows (author rows, older
statements/crosschecks/pair documents) exist in the deployment kg
layer but are absent from the current SQLite source file (evidence-
trimming over the production rounds, e.g. the ka-ris store file is a
rotated backup lineage) — extras are now tolerated as *historical*
only when they are byte-identical to a **pre-run pg freeze**
(`pg_before` in the manifest, captured before any write); anything new
beyond source+before fails as regeneration; (3) the count gates were
equality-vs-affected-rows — now: a DEFICIT (landed source row missing)
fails, a SURPLUS is reported as `historical-surplus` evidence;
(4) first-wins tag semantics left staged confidences stale on
historical rows — `TagManager.add_tags(refresh=True)` re-publishes
source values on the SAME stable row (one row per key preserved);
`kgMigrate.import_tags` passes refresh for the backfill (the live
publisher keeps first-wins — its docs query only touches untagged
documents). Re-verified: dry-run golden selection over the dev DB
produces the SAME 10 pairs as the deployment host (deterministic
selection proven independently); the full dev `--apply` passes the
v2 gates with statuses exactly repaired (71 identified / 8,312
statements), historical surplus (pair_documents +55, pair_links +24,
statements +7,784, crosschecks +1,333) reported and retained, tag
gate 5 stale confidences refreshed, sqlite file hash unchanged
end-to-end. The SQLite contents remain the immutable source for the
cutover — **import, never regenerate**: rows upsert verbatim (a sampled
fields_json equality gate + status-distribution gate run with the
chain idle); the status/pre_stage ledger carries over so each stage's
resume contract hands it the pending work only (pairs marked extracted
cannot re-bill the endpoint, and kgIdentify's post-import set-diff
sees only genuinely new papers), and no stage run participates in or
precedes the migration — the chain stays idle until the gates pass.
After a verified apply the operator archives the SQLite file (no code
deletion needed; the migrator simply stops being used).
Rollback story: the pre-run pg snapshot taken by the chain + the
untouched SQLite file.

**D7 — Chain wiring.** `scripts/kgUpdateVerify.py`: drop the
`migrate` phase list entry and the kg-store backup block; keep
baseline-deltas per kg table (they remain the verify gate). SQLite
backup retention files under `results/` stay untouched (not deleted by
code). riskiUpdate `_phase_grounding` keeps invoking the script
unchanged.

**D8 — sqlite3 dependency boundary.** `import sqlite3` remains ONLY in
`kgStore` (retired read path used solely by the legacy backfill
reader) — enforced by the module docstring contract; the guard test
asserts no other src/kg module imports sqlite3.

## Risks / Trade-offs

- [16 modules touch the store; raw-SQL dialect differences (boolean,
  LIMIT, PRAGMA, `?`→`:name` params) hidden as bugs] → per-module
  touch-point checklist in tasks + parity probes (each module's
  `--limit`/dry flag against the live DB) + a store-adapter unit suite
  mirroring method-by-method the SQLite behaviors (incl. NULL doc_key
  normalization and `pre_stage`/verify_note paths).
- [Writes from many processes against shared tables (chain + occasional
  manual CLI)] → the chain stages remain sequential; upsert-only
  writes make interleaving benign; `lock_timeout` fails loudly instead
  of hanging (learned from the §21 preflight hang).
- [Status-ledger drift between SQLite and pg during the transition] →
  backfill runs while no stage is writing (chain/LLM work stopped),
  then verification gates compare status distributions before the
  cutover flips.
- [LLM cost re-billing if the ledger mis-syncs] → the import is the
  verbatim source-of-truth copy (sampled fields_json equality gate +
  status-distribution gate run with the chain idle); the statements
  stage skips rows whose (pair, stage) statements already exist, so
  no already-extracted pair can be re-billed through the run.
- [kgTune/escalation flows write derived verdicts that would live only
  in SQLite today] → same in-place upserts on pg (`kg_crosschecks`,
  status resets); tuning diagnostics read the same rows back.
- [Docs drift on which store is authoritative] → docs sweep task +
  crosscheck grep for `kg_statements.sqlite` mentions (README + kg/
  docs), and instance-config untouched (store path never was a config
  knob).

## Migration Plan

1. Ship the pg-backed store + module migrations (feature-neutral,
   effective only with the backfill applied because the resume ledger
   comes from pg) — unit/probe suites green.
2. Deployment: run `kgMigrate --import-sqlite` (dry-run: freeze the
   golden-sample manifest + review gaps → `--apply`: import + compare
   the frozen sample) with the chain idle; verify per-table counts +
   status distributions are equal to the SQLite source and every
   sampled pair lands byte-logically identical.
3. Re-run one full chain; expect: no migrate phase, kg table deltas
   nonzero on new pairs only, statements stage skipping everything
   already extracted.
4. Archive `results/kg_statements.sqlite` (footer note in kgStatus doc;
   file stays on disc).

Rollback: pre-cutover pg snapshot restore + revert commit; SQLite file
untouched throughout, so the old path remains one commit away.

## Open Questions

- Whether the runtime verifier (`TestPathLiteralGuard`) also wants a
  `kg_statements.sqlite` literal guard (results-dir default strings in
  `DEFAULT_STORE` constants) once retirements land — decided during
  implementation, minor.
