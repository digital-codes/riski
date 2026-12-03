# Design

## Context

See proposal for motivation and census. Current gates are filesystem-only: the crawl skips a PDF if `oparlUpdate.py:628` finds the filename in `ko_pdf`, OCR candidates are "PDF without `.md`" (`pgOcr.find_missing`), and the enrichment phases are idempotent by artifact absence. 53,678 files exist in the DB; `File.content` is unused (content lives in `File_chunks`, 52,175 files), `Meeting.date` is nearly empty while `start_date` is reliable (2,787/2,795). `oparlUpdate.should_save` already compares OParl `modified` timestamps at the JSON level, but the PDF layer never sees them. rismdl's `sha256_file` + `checksum_algorithm` (ris_ingest/generic.py:22–29) is the reconciliation contract to port.

## Goals / Non-Goals

**Goals:**
- DB is the ingest authority: per-file checksum, completeness, meeting-date class.
- Folders become a working cache; historical content reclaimable via explicit cleanup.
- Late corrections still caught (OParl `modified`, not blind past-immutability).

**Non-Goals:**
- No rewrite of the enrichment stages themselves (their idempotency flags stay).
- No rismdl schema migration, no writes into `ris`.
- No automatic large-scale folder deletion in the nightly run (cleanup is manual, dry-run default).

## Decisions

**D1 — Classification DB-side via a gate view, not crawl-payload parsing.** The crawl payload only knows immediate links (meeting auxiliary files, agenda items); paper→consultation→meeting and multi-path reachability need the imported graph. A SQL view (`file_ingest_state`) unions every link path per File, takes `MIN(meeting.start_date)`, and exposes `mdate_class` (past/future/unlinked). Unlinked is treated as **future-equivalent** (conservative: checksum gate applies), because non-OParl ingest mechanisms (manual imports) have no update channel. Alternative — resolving dates crawl-side from payloads — rejected twice over: it duplicates the relation graph in fragile string code and misses the paper path entirely.

**D2 — Checksum-first skip; `modified` is only an opportunistic accelerator.** Modification timestamps do not reliably exist across OParl deployments, so the gate must not *require* them: a past-classified, fully ingested file with a known checksum is skipped outright (no download, no timestamp comparison). Where a deployment's payloads do carry `modified` (Karlsruhe does), the comparison vs `ingested_at` runs as a cheap extra skip-refinement — never as a precondition. The residual risk of a silently replaced past file (server swaps bytes without bumping any timestamp) is bounded two ways: rolling re-hash verification (`pgIngestGate verify-past`, bounded fraction per run, so drift is detected statistically), and checksum comparison on every download that happens anyway (future files, changed items, stragglers). This replaces the earlier revision's reliance on `modified` as the correction catch.

**D3 — Checksum contract ported 1:1 from rismdl, column naming aligned.** `sha256_file` (chunked hashing) + `checksum`/`checksum_algorithm` mirror rismdl's Document ingest record (ris_ingest/generic.py:22–29) so the eventual rismdl data-model migration maps 1:1; `ingested_at` stays a riski-side runtime bookkeeping column. Additive DDL only; hash computed at PDF store time in the crawl and at import time in `pgGen` (when the PDF cache exists). One backfill pass hashes existing `ko_pdf` files (bounded runtime, resumable, dry-run default) — it must run **before** any cleanup deletes the folder evidence.

**D4 — Skip matrix (the gate's contract).** Per known file (DB row exists):
| class | fully ingested | checksum known? | decision |
|---|---|---|---|
| past | yes | yes | skip download + processing (rolling verify samples it) |
| past | yes | no (non-OParl ingest) | skip download; hash unknown blocks cleanup, not processing |
| past | no | any | process (straggler backfill stays possible) |
| future | yes | either | download → checksum: equal = skip, changed = process |
| future/unlinked | no | any | process as new |
Where the deployment provides API `modified` timestamps, the past-skip refines to "also not modified since `ingested_at`" (accelerator, never a requirement). Future/unknown downloads that checksum-equal an ingested file are discarded after hashing (not kept in the cache) so the folders trend toward the working set. Cleanup additionally requires `checksum IS NOT NULL` before removing artifacts.

**D5 — Va­nished sources become terminal.** 404/PDF-missing on a file whose DB row exists → `deleted=TRUE` mirror update (column already exists, currently unused by the gate) + run-report counter, ending the nightly 404 noise seen in the 2026-12-03 crawl log. Reappearing sources are re-detected naturally by the API windows.

**D6 — Cleanup is a manual, dry-run-first CLI (`pgIngestGate cleanup`).** Deletes `ko_pdf`/`ko_extracted` artifacts for files meeting (past ∧ fully ingested ∧ checksum known), with `--keep-within-days` window and `--apply` gate; the nightly pipeline is untouched. This answers the operator's "get rid of the historical content" without making deletion a phase that can silently run at 3am.

**D7 — `fully_ingested` derived from the chunk store and unified store only.** `File.content` was replaced by `File_chunks` and is retired (empty in the live DB; `pgAddSummaries` no longer writes it): the completeness check derives from OCR-chunk presence, teaser, ≥1 unified-store tag, and protocol classification filled for protocol-class files. The per-stage ledger remains the retry mechanism; the completeness flag is derived per run (no materialization). Complementary fix in the same stroke: the orchestration's stage candidates (`riskiUpdate.py:400` `files_with_content`) still query the retired `content` column — they move to chunk presence, which un-breaks per-stage ledger reconciliation (pre-existing silent no-op). Full removal of the `File.content` column is deliberately **not** this change (reader sweep is wider); registered as a follow-up in `docs/todo.md`, in line with the rismdl-migration discipline: new changes avoid building on features the generic data model does not carry, and riski-specific auxiliary state (completeness) stays derived rather than materialized.

**D8 — Blob validation with a terminal per-checksum invalid state.** Some sources are "PDFs" only by label: 0-byte responses, wrong content type, scanned-image shells OCR cannot read. Today `pgOcr.pdf_status()` (pdfinfo/`file` fallback + magic-bytes) classifies them at OCR time, but candidacy is folder-driven, so invalid blobs are re-fetched and re-OCR'd forever, and nothing compounds that knowledge into the gate. The revision: (1) validate **at download time** in the crawl — sniff `%PDF-` magic bytes + minimum size right after hashing; (2) store the verdict in the stage ledger as a `blob` stage (`done` | `empty` | `invalid`, reason carrying the checksum prefix so the verdict is bound to that exact blob version); (3) the gate treats a terminal blob state as *done for this checksum* — no re-download/re-OCR for a past-classified file while its checksum stands, which excludes non-PDF files mislabelled as PDFs from future reprocessing (the operator's ask); (4) any checksum change invalidates the blob verdict automatically and retries the file once. rismdl-discipline: no new File columns — the verdict rides in the existing ledger table; the OCR stage reuses `pdf_status()` unchanged, it just stops being re-invoked by the folder.

## Risks / Trade-offs

- [Late correction slips past `modified` (server rewrites file without bumping `modified`)] → accepted residual risk for PAST class only; mitigated by checksum comparisons whenever a download happens anyway and the manual re-verify CLI (`--verify-past --limit`).
- [Backfill hash pass over 24 GB] → chunked single pass ~minutes of IO; resumable; runs under the operator's control with disk sleep.
- [View cost on 53k files × 4-union LATERAL] → measured: single-digit seconds readonly; the nightly enrichment phases call it once per phase, not per file.
- [Folder deletion breaks offline repair/debug of past docs] → re-download + re-OCR is the repair path (documented in cleanup CLI output); `--keep-within-days` keeps a rolling cache.
- [Non-OParl ingests without checksums stay checksum-unknown] → treated as unlinked/future until first download comparison populates the hash; never silently skipped as "past".
- [Blob verdict wrongly terminal (transient server truncation coded as invalid)] → verdict is checksum-bound: any hash change retries; `--recheck-blob` forces a single re-validation; permanent misses surface in run counters so their share stays observable.

## Non-Goals (additions)

- No dependency on per-deployment API `modified` timestamps (D2) and no dependency on rismdl features that do not exist there (content, teaser, tags): rismdl carries checksums and the link graph — exactly the durable parts of this gate.
- Dropping `File.content` is a follow-up (registered in `docs/todo.md`), not part of this change.

## Migration Plan

1. DDL + backfill (`checksum` columns; hash over existing `ko_pdf`), code reads keep folder fallback until backfill completes.
2. Gate view + skip rules in crawl/OCR behind the flag (default ON after backfill; kill switch `RISKI_INGEST_GATE=legacy` reverts to folder behavior); stage-candidate queries swap to chunks.
3. Cleanup CLI verified on a dry-run census report; operator applies deletion.
4. Rollback: flag flip; nothing deleted before `--apply` runs; DDL columns are additive.

## Open Questions

- Whether the enrichment phases should consume the view's `mdate_class` directly (skip future-heavy phases for past files) or keep their per-artifact idempotency — decided during implementation; no spec impact (phases already skip completed work).
