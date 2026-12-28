# Spec Delta — pii-text-masking

## MODIFIED Requirements

### Requirement: Idempotent backfill on every update
The system SHALL maintain the masked mirrors as part of every update run.
The trailing backfill phase SHALL rebuild mirrors for stale, changed, or
unmasked rows by re-deriving them from the raw columns through the erasure
pipeline of the `pii-person-erasure` capability, instead of pure vocabulary
matching. Producers keep writing vocabulary mirrors in the same transaction;
maintenance runs unconditionally, never gated by `use_pii_text`; reruns with
the decisions cache SHALL NOT change mirror text; interrupted runs resume;
the raw `text`/`teaser` columns SHALL never be written; the force mode SHALL
rebuild all mirrors unchanged.

#### Scenario: Backfill upgrades a vocabulary-only mirror
- **WHEN** a file's chunks carry write-time vocabulary mirrors but contain
  person names the vocabulary pass cannot see (e.g. a bare given name)
- **THEN** the next update's backfill pass masks or erases them per the
  erasure pipeline without touching `text` itself

#### Scenario: Columns exist after every update
- **WHEN** an update run completes (on a fresh database or an existing one)
- **THEN** both mirror columns exist and all mirrors are current, regardless
  of the `use_pii_text` setting

#### Scenario: Re-run after schema change
- **WHEN** the backfill runs on a database where the columns do not exist yet
- **THEN** both columns are created and mirrors are built; a second run
  performs no changes without `force`

#### Scenario: Re-chunked file picked up again
- **WHEN** a file's chunks were regenerated (fresh rows with `text_pii IS NULL`)
- **THEN** the next backfill run rebuilds the mirrors for exactly those rows
