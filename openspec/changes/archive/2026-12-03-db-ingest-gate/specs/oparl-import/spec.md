# Spec Delta

## ADDED Requirements

### Requirement: Database-backed download gate
The crawler's file download layer SHALL consult the database ingest gate instead of trusting download-folder existence alone, and SHALL NOT require API modification timestamps (they are not reliably present across deployments): known, fully ingested, past-classified files with a known checksum are not re-downloaded (rolling verification re-hashes a bounded sample), future/unknown files download for checksum comparison, and new files download as before; where the deployment provides `modified` timestamps they refine the past-skip, never gate it. The download decision counters (skipped unchanged, downloaded for checksum, hash changed, rolling-verified) SHALL be reported per run. Folder existence remains a cache speed-up for new/changed files, never the skip authority.

#### Scenario: Known past file not re-downloaded
- **WHEN** the crawl reaches the PDF download of a past-meeting file that is fully ingested with a known checksum
- **THEN** the PDF is not downloaded and the run counters record the skip

#### Scenario: Timestamp accelerator where available
- **WHEN** the deployment's payloads carry `modified` and a fully ingested past file reports a newer timestamp than its stored ingest date
- **THEN** the file downloads, checksums, and reprocesses on hash change

#### Scenario: Deployment without timestamps still gates correctly
- **WHEN** the API pays no modification timestamps for a collection
- **THEN** the skip decision falls back to classification + checksum + rolling verification, and the run still completes with correct counters
