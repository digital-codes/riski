# ingestGate — db-backed document ingest gate

> change: `db-ingest-gate`. The database is the ingest authority; the
> download folders (`ko_pdf`, `ko_extracted`) are only a working cache.
> Kill switch: `RISKI_INGEST_GATE=legacy` reverts every consumer to the
> pre-gate folder-existence semantics.

## Why

Deciding "already done" by folder existence made the folders the only
ingest record: historical content (≈24 GB PDF + 14 GB extract) could not
be reclaimed, and removing it would have silently reprocessed everything.
The gate stores the evidence in the database instead.

## Components (`src/update/pgIngestGate.py`)

| command | purpose |
|---|---|
| `ensure` | create the additive `File` columns (`checksum`, `checksum_algorithm`, `ingested_at`) + the `file_ingest_state` view |
| `backfill-hashes [--apply]` | hash existing download-folder PDFs into `File` (resumable, batched; missing PDFs counted, not fatal) |
| `verify-past [--fraction F]` | rolling re-hash sample of skipped past files (env `RISKI_GATE_VERIFY_FRACTION`, default 0.01 in the module, crawl uses the env directly) — bounds the silent-replacement risk |
| `cleanup [--apply] [--keep-within-days N]` | per-class census (deletable files, reclaimable bytes); deletes `ko_pdf`/`ko_extracted` artifacts of past ∧ fully-ingested ∧ checksum-known files; refuses before hashes are backfilled |

The gate DDL is **not a migration**: the columns + view exist only after
`ensure` ran on a host's DB, and the crawl/OCR silently degrade to
pre-gate folder behavior while it is missing. The riskiUpdate startup
preflight therefore provisions the same idempotent DDL automatically
when the `sync`/`ocr` phases are selected (`ensure_gate_ddl`, verified
by a zero-row view probe; `RISKI_INGEST_GATE=legacy` skips it).
`ensure` remains the manual CLI (and the fallback named by the
preflight's problem message); `backfill-hashes` for a host holding
pre-gate PDFs stays a manual, reviewable step.

## Classification (`file_ingest_state` view)

Derived per run, never materialized:

- **meeting date** — earliest `Meeting.start_date` through every link
  path (direct File↔Meeting, agenda-item auxiliary file / consultation,
  paper auxiliary file → consultation, meeting auxiliary file, protocol
  paths); `mdate_class` = `past` / `future` / `unlinked`. Unlinked files
  classify like future files (conservative — non-OParl ingest channels
  carry no update feed).
- **fully ingested** — ≥1 OCR chunk ∧ non-empty teaser ∧ ≥1 unified-store
  tag ∧ protocol classification filled for protocols. Uses the chunk
  store only; the retired `File.content` column is never referenced.
- **blob verdict** — checksum-bound ledger entry (`stage='blob'`:
  `done`/`empty`/`invalid`, reason prefix = the checksum that produced
  it). A terminal verdict makes the file `ingest_done` (skip-done) while
  the checksum stands; any checksum change voids it automatically.
  Mislabelled non-PDFs (17 in the live store) therefore stop re-entering
  the OCR queue permanently.

## Skip matrix (the crawl's PDF branch)

| class | ingest state | decision |
|---|---|---|
| past | `ingest_done` + checksum known | skip download + processing; rolling verify may re-hash |
| past | not ingest_done | process (straggler backfill stays possible) |
| future/unlinked | `ingest_done` + checksum known | download → checksum equal = discard; changed = process |
| future/unlinked | not ingest_done | process as new |

Where a deployment's API payloads carry `modified` timestamps, a past
skip additionally refines to "not modified since `ingested_at`" — an
accelerator, never a precondition. Crawl counters
(`skipped_unchanged`, `rolling_verified`, `downloaded_for_checksum`,
`hash_equal_discarded`, `hash_changed`, `new_downloads`,
`terminal_missing`) land in the crawl output for auditability. Sources
that turn 404 mark the File row terminally missing (`deleted` mirror) so
vanished documents end the nightly re-fetch noise.

## Roles after cleanup

- `ko_pdf` — cache for the files still needing processing (future
  meetings, changes, stragglers) + the rolling-verify working set.
- `ko_extracted` (`MD`) — OCR cache consumed by `pgSummarize`; the OCR
  stage re-derives candidates from the gate, not the folder.
- The DB keeps: chunk text, teaser, tags, PII mirrors, protocol
  classification, checksums — everything downstream consumers need.
