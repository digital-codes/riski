# Proposal

## Why

The update pipeline decides "already done" by the existence of files in the download folders (`ko_pdf` 24 GB, `ko_extracted` 14 GB): the folders are the only ingest record, so historical content cannot be reclaimed and any folder cleanup would silently reprocess everything. The database must become the ingest authority: a per-file checksum + completeness + meeting-date gate decides whether a crawled file needs downloading/processing, and a cleanup stage may then reclaim the historical folders. Evidence (2026-12-03 census): 53,678 files, 49,119 past-meeting / 28 future / 4,531 unlinked; 52,175 already carry OCR chunks; rismdl's ported `sha256_file` gives the checksum contract (ris_ingest/generic.py:26). The idea originated with the operator (2026-12-03) and is revised per design.md (the main revision: past files are not blindly trusted immutable — the crawler's free OParl `modified` comparison catches late corrections).

## What Changes

- Import the rismdl checksum mechanism: `sha256` per File (rismdl-aligned additive columns `checksum`, `checksum_algorithm`, plus `ingested_at` runtime bookkeeping), backfill for existing PDFs before cleanup.
- Define DB "fully ingested" (OCR chunks + teaser + tags + PII mirrors + protocol classification where applicable) as a reusable completeness check — derived from the chunk store and unified store only, never the retired `File.content` column (empty since chunk unification; last reader queries move to chunks as part of this change). The folder-existence checks in the crawl (`os.path.exists` in `oparlUpdate.py:628`, `pgOcr.find_missing`) become DB-consulting (folder checks only as the reprocessing cache they are).
- Meeting-date classification: resolve each File's meeting date via the link graph (File↔Meeting, agenda-item auxiliary file / consultation, paper auxiliary file → consultation → meeting; `Meeting.start_date`, not the mostly-empty `date` column), computed DB-side as a view — not crawl-side payload parsing, and not a new dependency column.
- Skip rules (checksum-first, see design D2): past-meeting files fully ingested with a known checksum → skip download/processing outright; future/unknown-date files → download for checksum, process only on hash change or missing ingest; API `modified` timestamps are used only as an opportunistic accelerator where a deployment provides them (they do not reliably exist across deployments). Rolling re-hash verification bounds the silent-drift risk for past files. Vanished files (404) → terminal marker instead of endless re-fetch noise.
- Blob validation early in the flow: magic-byte/size sniff at download time with a checksum-bound terminal verdict (`empty`/`invalid`) in the ledger — mislabelled non-PDFs (e.g. HTML error pages with a `.pdf` name) stop re-entering the OCR queue, for past-classified files permanently until their checksum changes.
- Cleanup stage (manual CLI, dry-run default): delete `ko_pdf`/`ko_extracted` artifacts of fully-ingested past files (keep-window flag, kill switch), reclaiming ~35 GB.

## Capabilities

### New Capabilities

- `document-ingest-gate`: DB-backed ingest authority — checksum + completeness + meeting-date classification + skip rules + artifact cleanup.

### Modified Capabilities

- `oparl-import`: the crawl's file-existence checks consult the DB gate (download only new/changed/checksum-unknown files; 404s become terminal) instead of trusting folder state.

## Impact

- `src/update/oparlUpdate.py` (PDF skip rule + terminal 404 marking), `src/update/pgOcr.py` (candidates from DB view, folder as cache), additive DDL + backfill in `src/pgGen.py`/migrator pattern, new `src/update/pgIngestGate.py` (completeness view, classification, cleanup CLI), `src/update/pgGen.py` (store checksum at import).
- Nightly pipeline unchanged in order; costs drop (fewer downloads, no reprocessing); folders shrink to a working cache.
