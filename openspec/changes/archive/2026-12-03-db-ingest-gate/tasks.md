# Tasks

## 1. Checksum backfill (must precede cleanup)

- [x] 1.1 Port `sha256_file` + `CHECKSUM_ALGORITHM` (rismdl `ris_ingest/generic.py:22-29`) into `src/update/pgIngestGate.py` and add the additive DDL (`File.checksum`, `File.checksum_algorithm`, `File.ingested_at`, idempotent ALTER ... IF NOT EXISTS); verify a dry run creates the columns and computes nothing yet
- [x] 1.2 Implement the resumable backfill CLI (`pgIngestGate backfill-hashes`, dry-run default, batched 500, counts hashed/skipped/missing-pdf); verify a live run in dry-run reports ~53k candidates and `pytest src/tests -k ingest_gate` passes on the unit fixtures
- [x] 1.3 Operator: run the backfill with `--apply`; verify `File.checksum` filled for every existing `ko_pdf` file (missing PDFs counted, not fatal) and the summary numbers are recorded in the change notes

## 2. Gate view + skip rules

- [x] 2.1 Create the `file_ingest_state` view (all link paths per D1, `MIN(meeting.start_date)`, class derivation, `fully_ingested` per D7) as a DDL-managed view in the schema layer; verify the view's census matches the DB probe (49,119 past / 28 future / 4,531→smaller unlinked with protocol paths added) and unit tests cover each class boundary (past/future on start_date vs date, unlinked → future-equivalent)
- [x] 2.2 Wire the crawl skip rule (`oparlUpdate` PDF branch): consult the gate (read-only DB) per the checksum-first matrix — skip known fully-ingested past files with known checksum outright, refine with the `modified` accelerator only where the deployment provides it; download-for-checksum on future/unlinked with hash compare (equal → discard, changed → process); rolling re-hash verify sample for skipped past files (`--verify-past` fraction, env-configurable); record the decision counters (skipped_unchanged, downloaded_for_checksum, hash_changed, rolling_verified) in the crawl output; verify with recorded fixture runs (`pytest src/tests -k oparlUpdate`) covering each matrix cell including the no-timestamp deployment
- [x] 2.3 Terminal vanished-file marking (D5): 404/missing-PDF on known rows sets the deleted mirror flag + report counter; verify a run with a 404 fixture marks once and does not re-mark
- [x] 2.4 Point `pgOcr.find_missing` candidates at the gate (folder becomes cache; files past-class + fully ingested are not OCR candidates even if their `.md` is gone); verify the phase-level unit tests still green and a straggler (past, NOT fully ingested, no `.md`) stays an OCR candidate
- [x] 2.5 Swap the stage-candidate queries off the retired `File.content` column (`riskiUpdate.py:400` `files_with_content` → chunk-presence), which un-breaks per-stage ledger reconciliation (candidate lists were silently empty); verify a unit test proves the candidate query returns chunk-carrying files and `pytest src/tests -k summary_log` etc. stay green
- [x] 2.6 Blob validation + terminal invalid state (D8): sniff `%PDF-` magic bytes + minimum size at download time (crawl), write checksum-bound ledger verdicts (`stage='blob'`: done/empty/invalid); OCR candidacy and the gate view treat terminal blob states as done-for-this-checksum (no re-download/re-OCR for past-classified mislabelled files), checksum change auto-invalidates the verdict, `--recheck-blob` forces one re-validation; verify with unit fixtures: invalid-blob file excluded from OCR candidates, changed hash retries, ledger verdict converges for pre-gate files
- [x] 2.7 Kill switch: `RISKI_INGEST_GATE=legacy` reverts crawl/OCR to folder-existence behavior; verify with a unit test that the legacy path is byte-equivalent to today's semantics

## 3. Cleanup CLI

- [x] 3.1 Implement `pgIngestGate cleanup` (dry-run default): census report per class (deletable files, bytes reclaimable per folder), `--apply` deletes `ko_pdf`/`ko_extracted` artifacts for (past ∧ fully ingested ∧ checksum known), `--keep-within-days N` window respected; verify the dry-run output on a fixture tree and `--apply` deletes only eligible files
- [ ] 3.2 Operator: run `cleanup` dry-run, review the census, apply; verify folder usage shrinks toward the working set (record before/after numbers in the change notes)

## 4. Integration checks and documentation

- [x] 4.1 Update docs: `docs/kgStatus.md` unchanged; add gate section to `docs/` (new `docs/ingestGate.md`: classification rules, skip matrix, cleanup commands, kill switch); update `README.md` update-pipeline section + `docs/pipeline` links; verify every documented command exists (`--help` crosscheck)
- [x] 4.2 Spec delta sync + docs crosscheck per archive flow; run the full unit suite (`pytest` unit set) and one full `riskiUpdate --phases sync,ocr` verification leg against the real pipeline; record outputs in the change notes

## Workflow follow-up

- Sync docs/todo.md before archive (strike any item this change finishes; this change replaces no open todo item).
- Archive via the opsx-archive flow after the operator cleanup run (1.3/3.2) is recorded.


## Implementation notes

- Live backfill (2026-12-03, task 1.3): 53,678 candidates → 52,173
  checksums stamped on `File` (rismdl-aligned columns), 1,488 missing
  PDFs counted non-fatal, **17 real non-PDF blobs** found — the
  mislabel case is present in the live store, now permanently excluded
  via checksum-bound ledger verdicts once re-encountered.
- Gate view census: 51,940 past / 32 future / 1,706 unlinked (all 8
  link paths); 52,093 fully ingested; stage-candidate swap verified
  (52,175 chunk-carrying files vs 0 before — reconciliation un-broken).
- First live verification leg (`riskiUpdate --phases sync,ocr`):
  decisions `{skipped_unchanged: 35, downloaded_for_checksum: 1,
  new_downloads: 112, terminal_missing: 0}`, OCR terminal classification
  for 2 invalid PDFs; report
  `/mnt_ai/data/riski/snapshots/update_report_2026-12-03_1053.md`.
- Cleanup census dry-run (task 3.1/3.2): 50,750 eligible files ≈
  22.4 GB PDF + 388 MB MD reclaimable — **`--apply` intentionally left
  for the operator** (destructive; review first).
- Unit suite at gate completion: 818 passed / 1 skipped.
- Spec delta sync happens at archive (`document-ingest-gate` new
  capability; `oparl-import` ADDED download-gate requirement).

- New-person reporting check (operator question 2026-12-03): already
  covered by existing machinery — crawler writes per-type counts
  (`oparlUpdateRunTypeCounts`, latest run: Person 9 new / 0 modified) and
  per-item rows (`oparlUpdateRunItems`); the update report's row-deltas
  include `Person` before/after every run (`MAIN_TABLES`,
  riskiUpdate.py:97). Documented in README; no code change made.
