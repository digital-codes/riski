# pii-text-masking Specification

## Purpose

Provides storage-level PII masking of document text: masked mirrors of
`File_chunks.text` and `File.teaser` in which person names are replaced by
length-preserving runs of "X", maintained at write time by the text
producers and idempotently backfilled on every update, and consumed by the
result summarizer when the `use_pii_text` configuration flag is enabled.

## Requirements

### Requirement: Masked text mirror for file chunks
The system SHALL maintain a column `text_pii` on `File_chunks` containing the
content of `text` where every literal occurrence of a `Person` name is replaced
by a run of "X" characters of the same length, so that each chunk's
`char_start`/`char_end` offsets remain valid against `text_pii`. The raw `text`
column SHALL remain unmodified. Every pipeline write of chunk text (chunk
store, fix-small rewrite) SHALL write the mirror alongside it.

#### Scenario: Written at chunk-store time
- **WHEN** the chunking pipeline stores or rewrites chunks
- **THEN** each stored row carries `text_pii` masked from its `text` in the
  same write

#### Scenario: Names replaced without shifting offsets
- **WHEN** a chunk's `text` contains a person name of length N
- **THEN** the corresponding position in `text_pii` holds N "X" characters and
  `LENGTH(text_pii) = LENGTH(text)`

#### Scenario: Raw text untouched
- **WHEN** the masked mirror is (re)built for a chunk
- **THEN** the chunk's `text` column is byte-identical to its previous value

### Requirement: Masked teaser mirror
The system SHALL maintain a column `teaser_pii` on `File` containing the
content of `teaser` masked with the same rules as the chunk mirror (person
names replaced by same-length runs of "X"). The raw `teaser` column SHALL
remain unmodified. Every pipeline write of a teaser SHALL write the mirror
alongside it.

#### Scenario: Written at teaser-store time
- **WHEN** the teaser pipeline stores a generated teaser
- **THEN** the same write stores `teaser_pii` masked from the stored teaser

#### Scenario: Teaser mirrored with same length
- **WHEN** a file has a non-empty `teaser` and the mirror is built
- **THEN** `teaser_pii` has the same length as `teaser` with every person-name
  occurrence replaced by "X" characters

#### Scenario: No teaser present
- **WHEN** a file's `teaser` is NULL or empty
- **THEN** `teaser_pii` stays NULL and the backfill does not fail

### Requirement: Person name vocabulary from all name fields
The masking vocabulary SHALL be derived ONLY from the decrypted display names of
the `"Person_meta"` table (capability `person-privacy`), obtained over a
credentialed connection with the reveal key; after migration no plaintext
`Person` name columns exist. Individual name parts SHALL be derived by
tokenizing the decrypted display name, and used only when unambiguous
(title-cased, at least 4 characters). The columns `affix`, `formofaddress` and
`gender` SHALL never be read (non-identifying columns). Full display names
SHALL always be matched. Matching SHALL respect word boundaries (no replacement
inside other words). When the vocabulary cannot be loaded (table unreadable or
reveal key not configured) the mirrors SHALL be built as verbatim copies of the
source text (fail open, no names to mask) and the backfill SHALL NOT crash —
and this degradation SHALL be reported loudly, because it removes the masking
control.

#### Scenario: Name part inside another word is preserved
- **WHEN** the vocabulary contains a name that appears only as a substring of a
  longer word in the text
- **THEN** that occurrence is not replaced in the masked mirror

#### Scenario: Vocabulary unavailable
- **WHEN** `Person_meta` is unreadable or the reveal key is not configured
- **THEN** the mirrors are built as verbatim copies of the source text (fail
  open, no names to mask), the backfill does not crash, and the degraded state
  is reported loudly

#### Scenario: Decrypted vocabulary feeds masking
- **WHEN** the vocabulary is built on a database where person names exist only
  as ciphertext in `Person_meta`
- **THEN** the vocabulary contains the display names decrypted in memory (never
  written back in plaintext) and the mirrors mask those names as before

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

### Requirement: use_pii_text configuration flag (consumption switch)
The system SHALL expose the boolean instance-configuration setting
`pii.use_pii_text` (default `true`; env override `RISKI_PII__USE_PII_TEXT`,
environment > config file > code default). The flag SHALL gate only the
summarizer's consumption of the mirrors — never their maintenance. When
`false`, the summarizer SHALL read raw columns; mirrors stay maintained, so
re-enabling serves current masks immediately.

#### Scenario: Flag defaults to on
- **WHEN** neither the config file nor the environment sets `use_pii_text`
- **THEN** the summarizer reads the masked mirrors, falling back to raw
  `teaser`/`text` columns only where a mirror is `NULL`

#### Scenario: Environment override disables masking
- **WHEN** `RISKI_PII__USE_PII_TEXT=false` is set and the config file says
  `true`
- **THEN** the summarizer reads raw columns while the update run still
  maintains the mirrors
