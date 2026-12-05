# Spec Delta

## MODIFIED Requirements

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
