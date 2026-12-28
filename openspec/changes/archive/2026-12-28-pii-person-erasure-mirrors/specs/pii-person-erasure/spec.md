# Spec Delta — pii-person-erasure

## Purpose

The erasure pipeline that rebuilds and maintains the `*_pii` mirror columns
beyond simple vocabulary masking: multi-stage person-name recognition with
confidence-based sentence erasure, length-preserving output under every
policy, idempotent reruns via persisted review decisions, and an audit trail
that never contains personal data outside the run directory.

## ADDED Requirements

### Requirement: Row-scoped backfill runs (--sid)
The masking tools SHALL support row-scoped runs via `--sid <file_sid>`:
with `--file` they SHALL process only that `File` teaser row, with
`--chunk` they SHALL process all `File_chunks` rows of that file. Row
scoping SHALL compose with `--apply`, `--no-llm` and `--limit`, keeping
mirror-only writes and the length invariant. Row-scoped LLM review SHALL
bypass the persisted decisions cache entirely (forced fresh evaluation: no
cache read, no cache write). When no maskable row exists for the sid, the
run SHALL complete with a note and zero writes.

#### Scenario: Update-pipeline backfill for one new file
- **WHEN** the update pipeline ingests a new `File` row sid N with chunks
  and runs `pii_person_mask.py --file --sid N` and
  `pii_person_mask.py --chunk --sid N`
- **THEN** only sid N's teaser_row and that file's chunks are considered,
  mirrors are updated with freshly forced LLM decisions, and no other file
  is read or written

#### Scenario: Cache untouched by row-scoped run
- **WHEN** a row-scoped run executes during a full backfill pass (or at
  any other time)
- **THEN** the decisions cache file is neither read nor written by that
  run, so a concurrent full pass never loses cache entries and no stale
  review decision can suppress a fresh verdict

### Requirement: NER candidate stage with guard chain
The mirror rebuild SHALL discover name candidates with spaCy NER and accept
a candidate only after a guard chain rejects street-suffix compounds,
location stems, title/function stopwords, acronym shapes, junk/numeric
shapes and POS-invalid tokens. Roads and places named after persons SHALL
be kept as-is. Function words themselves SHALL never be masked, only names.

#### Scenario: Road named after a person kept
- **WHEN** text mentions "Hans-Sachs-Straße" or "Mentrupblase" in the mirror
- **THEN** the span is not extended or re-masked; street-derived damage from
  earlier passes is undone instead

### Requirement: Context-anchored masks
Name-shaped tokens directly preceded by person titles, roles or ownership
contexts ("Stadträtin", "Oberbürgermeister", "Kanzlerin", genitive forms)
SHALL be masked without waiting for an LLM verdict. Anchors SHALL NOT extend
to street/compound shapes.

#### Scenario: NER-only leak caught by context anchor
- **WHEN** a sentence contains "Antrag der Stadträtin <Givenname> <Surname>"
  and NER produces no person entity for the name span in the raw text
- **THEN** both name tokens are replaced by same-length "X" runs through
  context-anchored masks

### Requirement: LLM recall booster
An LLM stage (`Mistral` configured through the instance summary
credentials) SHALL review per-sentence windows for names NER missed, with
per-run caps and retry-with-backoff. Every LLM-returned masking span MUST
occur verbatim in the reviewed window and pass the guard chain; unverifiable
names SHALL be ignored.

#### Scenario: Genitive form masked
- **WHEN** a window contains the genitive "Mentrups"
- **THEN** the verbatim text match of that form is masked as an "X"-run of
  equal length

### Requirement: Low-confidence erasure policy
A sentence containing a name-shaped candidate that is neither masked by the
previous stages nor resolved by a recorded LLM decision SHALL be erased: in
the teaser mirror the sentence SHALL be dropped entirely, in the chunk mirror
it SHALL be replaced by blanks preserving total length. Erasure SHALL win over
masking on overlap. The pipeline SHALL prefer masking a non-name over missing
a person name.

#### Scenario: Unresolved teaser sentence dropped
- **WHEN** a teaser sentence contains an unresolved name-shaped candidate
  and no LLM decision exists for its window
- **THEN** the sentence disappears from `teaser_pii`, so
  `LENGTH(teaser_pii) < LENGTH(teaser)` and the raw column is unchanged

#### Scenario: Unresolved chunk sentence blank-filled
- **WHEN** a chunk sentence contains an unresolved name-shaped candidate
- **THEN** the sentence in `text_pii` is replaced by filler of equal length,
  keeping `LENGTH(text_pii) = LENGTH(text)` and `char_start`/`char_end` valid

### Requirement: Persistent LLM decisions cache
Every LLM window decision SHALL be persisted (digest-keyed, versioned) and
reloaded on the next run, including `--no-llm` runs. A rerun over unchanged
rows SHALL produce an unchanged mirror text. Without an existing cache,
`--no-llm` runs MUST NOT be considered idempotent: unresolved sentences
follow the erasure policy above.

#### Scenario: Rerun is a no-op
- **WHEN** the erasure pass runs twice in a row over the same rows with the
  persisted decisions cache present
- **THEN** no row changes on the second run (dry-run reports zero changes)

#### Scenario: Cache survives batch failures
- **WHEN** an LLM call fails after retries (rate limits, timeouts)
- **THEN** previously fetched decisions remain persisted, the row falls back
  to per-row repair (prior masks and prior blanks preserved), and the error
  is counted in run statistics

### Requirement: Damage self-healing and re-derivation
Each rebuild SHALL start from the raw column, never from the mirror. Mirror
spans that are neither blank-fillers nor valid masks SHALL be restored to the
raw text where that restores a street/institution/acronym shape produced by
earlier masking passes; prior blank-fill regions SHALL be reproduced.

#### Scenario: Damaged street name restored
- **WHEN** the previous mirror contains "XXXX-XXXXXXXXX-Straße" while the
  raw text contains "Hans-Sachs-Straße"
- **THEN** the rebuild replaces it with the correct street name and does
  not re-mask it

#### Scenario: Prior blanks reproduced
- **WHEN** a chunk row already contains blank-filled regions from an earlier
  run
- **THEN** the rebuild reproduces the same blank spans so the result is
  stable

### Requirement: Given-name vocabulary final pass
After the NER/LLM stages, all remaining occurrences of `Person.givenname`
tokens (word-boundary matches, at least 3 characters) SHALL be masked with
same-length "X" runs, except when part of a street/compound shape or
otherwise shape-rejected. The pass SHALL be deterministic and independent of
NER/LLM outcomes.

#### Scenario: Bare given name masked
- **WHEN** a mirror row contains "Bettina" (a `Person.givenname` value) in a
  non-street position
- **THEN** the pass replaces it with 7 "X" characters

#### Scenario: Street compound with a person's given name kept
- **WHEN** the text contains "Bettinastraße"
- **THEN** the token is not masked

### Requirement: Robustness for garbled and HTML input
Malformed content (HTML, CDATA, binary-looking fragments, mixed encodings)
SHALL not abort rows: tags, comments, entities and similar structures SHALL
be neutralized one-to-one before matching; rows that still fail NER or
assembly SHALL keep their previous masks and blanks via a repair fallback and
increment an error counter instead of crashing the batch.

#### Scenario: HTML-heavy row processed
- **WHEN** a chunk's raw text contains inline HTML tags and entities
- **THEN** the rebuild completes with neutralized spans masked where they
  hold person-shaped content, length parity preserved, no exception

#### Scenario: Fallback preserves prior masks
- **WHEN** a row raises during NER analysis
- **THEN** the mirror keeps its existing mask/blank spans unchanged
  (re-derived by diff), the row is excluded from the change CSV unless masks
  change, and the run continues

### Requirement: Audit trail without personal data
Each pass SHALL write a change CSV containing table names and key columns
only (`File` → `sid`; `File_chunks` → `file_sid, chunk_index`); rows without
changes SHALL NOT appear. Detailed per-span review CSVs and run logs SHALL
live under the run directory and are considered internal; the raw text
columns SHALL never be written. Detail CSVs and logs MAY contain sample
content and MUST NOT be published or committed.

#### Scenario: Change CSV content
- **WHEN** a pass completes
- **THEN** the CSV has one row per modified mirror row with table and keys,
  and contains no source text; unchanged rows are absent

#### Scenario: Length parity verified after the pass
- **WHEN** verification runs after a chunks pass
- **THEN** zero rows have `LENGTH(text_pii) <> LENGTH(text)` (except
  intentional teaser shortenings from dropped sentences) and the raw columns
  are byte-identical to their pre-run values
