# document-ingest-gate Specification

## Purpose

Own the database-backed ingest authority for documents: per-file checksum (ported rismdl sha256 contract), derived "fully ingested" completeness, meeting-date classification from the link graph, the skip rules derived from that classification, and the manual artifact-cleanup stage that reclaims the download folders once the DB is the authority.

## Requirements

### Requirement: File checksum and ingest date columns
Every downloaded document SHALL have a `sha256` checksum and checksum-algorithm marker (rismdl `sha256_file` contract) stored on the File record together with an ingest timestamp; existing files SHALL be backfilled once from the download folder before any artifact cleanup runs, and files whose PDF is missing SHALL be counted, not fatal.

#### Scenario: Backfill before cleanup
- **WHEN** the hash backfill runs in dry-run and then applies
- **THEN** every File with a download-folder PDF carries a checksum, missing-PDF files are reported separately, and cleanup refuses to run until the backfill applied

### Requirement: Meeting-date classification from the link graph
Each File SHALL be classified by its meeting date resolved database-side as the earliest `Meeting.start_date` reachable through the document link paths (direct File↔Meeting, agenda-item auxiliary file, agenda-item consultation, paper auxiliary file → consultation → meeting, meeting auxiliary file, protocol paths); a file with no resolvable date SHALL be classified like a future file (conservative, because non-OParl ingest channels carry no update feed), never as past.

#### Scenario: Past-meeting file
- **WHEN** a paper auxiliary file links via consultation to a meeting whose `start_date` lies before the update run
- **THEN** the file classifies as `past`

#### Scenario: Unresolvable file stays conservative
- **WHEN** a manually imported file matches no link path at all
- **THEN** it classifies like a future file and is never skipped by the past rule

### Requirement: Derived fully-ingested completeness
A file SHALL count as fully ingested when the derived completeness check holds (at least one OCR chunk, non-empty teaser, at least one unified-store tag assignment, and protocol classification filled when the file is a protocol); the check SHALL be derived per run (no materialized flag) so the definition stays changeable, and the per-stage ledger remains the retry mechanism.

#### Scenario: Straggler stays an OCR candidate
- **WHEN** a past-class file has no OCR chunks (never fully ingested) and its markdown cache is absent
- **THEN** it remains an OCR candidate and is not skipped by the gate

### Requirement: Gate skip matrix
The download/processing decision SHALL follow the classification matrix and SHALL NOT require API modification timestamps (they do not reliably exist in all deployments): past + fully ingested with known checksum → skip download and processing; past + fully ingested with unknown checksum (non-OParl ingest) → skip download, unknown hash blocks cleanup only; past + not fully ingested → process; future or unlinked + fully ingested → download for checksum, skip processing when the checksum equals the stored one (discard the downloaded copy), process on hash change; future/unlinked + not fully ingested → process as new. Where a deployment provides API `modified` timestamps, they SHALL refine the past-skip (no download when not modified after ingest) as an accelerator, never as a precondition. A rolling re-hash verification SHALL statistically bound the silent-replacement risk for skipped past files. A legacy mode SHALL revert all decisions to the folder-existence behavior.

#### Scenario: Unchanged future file is checksum-skipped
- **WHEN** a future-meeting file downloads with a checksum equal to the stored one
- **THEN** processing is skipped, the downloaded copy is discarded, and the run counters record the checksum skip

#### Scenario: Changed future file reprocesses
- **WHEN** the checksum differs from the stored one
- **THEN** the file reprocesses and both checksum and ingest timestamp update

#### Scenario: Past file skipped without relying on timestamps
- **WHEN** a past-meeting file is fully ingested with a known checksum and the deployment's API payloads carry no usable `modified` field
- **THEN** the file is still skipped; its integrity is covered by the rolling re-hash verification instead of the timestamp comparison

#### Scenario: Rolling verification detects silent replacement
- **WHEN** the rolling re-hash step re-downloads its bounded sample of skipped past files and a checksum differs
- **THEN** the file reprocesses and the drift is recorded in the run counters

#### Scenario: Legacy mode replays folder semantics
- **WHEN** the gate kill switch is set
- **THEN** the crawl and OCR stages use folder existence exactly as before the change

### Requirement: Terminal missing sources
A document whose source URL returns 404 (or yields an empty/invalid PDF) for a file already known in the database SHALL be marked terminally missing (deleted mirror flag) with a run-report counter, so vanished sources are not re-fetched endlessly; reappearing publications are re-detected by the API change windows.

#### Scenario: Vanished PDF marked once
- **WHEN** the crawl hits a 404 for a known file
- **THEN** the row is marked missing, counted in the run report, and subsequent runs do not re-attempt it while it stays vanished

### Requirement: Blob validation with terminal invalid state
Downloaded documents SHALL be validated at download time (PDF magic-byte sniff plus minimum size, reusing the existing `pdf_status` classification at OCR time as fallback), and the verdict SHALL be stored as a checksum-bound ledger entry (`done` | `empty` | `invalid`, reason naming the checksum). A terminal verdict SHALL exclude the file from re-downloading and re-OCR while its checksum stands — for past-classified files this means non-PDF files mislabelled as PDFs are excluded from future reprocessing — and any checksum change SHALL invalidate the verdict and retry the file once; a forced re-validation remains available.

#### Scenario: Mislabelled non-PDF excluded from reprocessing
- **WHEN** a past-meeting source labelled `.pdf` downloads with content that fails the PDF magic-byte check
- **THEN** the blob verdict is stored `invalid` (checksum-bound), the file never re-enters the OCR queue while the checksum stands, and the run counters report it

#### Scenario: Checksum change retries the blob
- **WHEN** a later download of the same file yields a different checksum
- **THEN** the old blob verdict no longer applies and the file is validated and processed once again

#### Scenario: OCR stays the fallback classifier
- **WHEN** a file reaches OCR without a blob verdict (pre-gate history)
- **THEN** the existing `pdf_status` classification records the same ledger verdict, so history converges without a separate backfill

### Requirement: Manual dry-run-first cleanup
Artifact cleanup SHALL be a manual command (dry-run default, explicit `--apply`, keep-window flag) that deletes download-folder artifacts only for files that are (past-class ∧ fully ingested ∧ checksum known), reporting per-class census and reclaimable bytes; the nightly pipeline SHALL NOT delete artifacts, and cleanup refuses to run before the hash backfill has been applied.

#### Scenario: Cleanup census
- **WHEN** the cleanup runs in dry-run over the reconciled database
- **THEN** it reports deletable file counts and reclaimable bytes per folder without deleting anything
