# protocol-classification Specification

## Purpose

Identifies protocol documents (Niederschriften, Wort-/Sitzungsprotokolle)
among the ingested `File` rows so that the result summarizer can treat them
result-only instead of paraphrasing personal statements. It maintains a
tri-state classification plus an extracted voting-result record on three
dedicated `File` columns; raw text columns are never touched. Implemented in
`src/update/pgProtocolClassify.py` (backfill + budgeted extraction) with a
row-scoped write-time hook in `pgChunks.store_chunks` for newly ingested
files.

## Requirements

### Requirement: Tri-state protocol flag on File

The system SHALL maintain `File.isProtocoll` as a tri-state boolean:
`true` = known protocol, `false` = known NOT a protocol, `NULL` = unknown.
Only name-family rules SHALL set `false`; absence of evidence always
yields `NULL`. Companion columns `File.protocolResult` (text) and
`File.protocolResultScope` (`SingleResult` / `MultiResult` / `Unklar` /
`NULL`) record the extracted outcome. No raw text column SHALL ever be
written by the classification.

#### Scenario: Link-captured meeting protocol is true

- **WHEN** a file is target of `Meeting__resultsProtocol__File` or
  `Meeting__verbatimProtocol__File`
- **THEN** `isProtocoll = true`

#### Scenario: Motion family is known false

- **WHEN** `File.name` matches a known non-protocol family
  (Antrag, Anfrage, Stellungnahme, Einladung, Tagesordnung, compound
  Beschlussvorlage spellings included, `ohne Beschluss` names)
  **AND** the name carries no protocol marker
  (Protokoll / Niederschrift / Sitzung / Ausschuss / Gremium /
  Wortprotokoll)
- **THEN** `isProtocoll = false` even if body text mentions Beschluss,
  unless another rule set `true`

#### Scenario: Per-TOP excerpt with motion-subject name is NOT false

- **WHEN** a name like "Protokoll TOP 38: Anfrage GRÜNE: …" carries both
  a protocol marker and a motion-family word (the motion being the TOP's
  subject)
- **THEN** the family-false rule does not fire; the file is classified
  by its path/link evidence or content keywords (measured: the naive
  family rule would misfire on 2,008 of the 9,821 orphan set, the
  marker-guarded rule on only 138)

#### Scenario: Unknown stays NULL

- **WHEN** no detection rule fires for a file
- **THEN** `isProtocoll = NULL` and the summarizer treats the file as
  non-protocol (fail-open)

### Requirement: Detection from all available paths

The classifier SHALL recognize protocols from any available relation:
the meeting-protocol link tables, `AgendaItem__auxiliaryFile__File`,
`Paper__auxiliaryFile__File`, the paper→consultation chain of decided
agenda items, and `File.name` keywords. Per-TOP protocol excerpts
attached as paper auxiliary files SHALL be classified the same way as
meeting-level Niederschriften.

#### Scenario: Per-TOP protocol excerpt is classified

- **WHEN** a file named "Protokoll GR 24.02.2026 TOP 3" is linked only
  through `Paper__auxiliaryFile__File` to a consultation of an decided
  agenda item
- **THEN** `isProtocoll = true` and the same file is NOT required to
  appear in the meeting-protocol tables

### Requirement: Content-keyword fallback

For files unresolved by the paths, the classifier SHALL apply content
keywords case-insensitively within the document START and END regions
(first and last two chunks of `File_chunks.text`): `Niederschrift`,
`Protokoll`, `Beschluss`, `Beschlüsse` (both U/Ü spellings). A close
keyword upgrades `NULL` to `true` unless the file name indicates a known
non-protocol family. Chunk-less files stay `NULL`.

#### Scenario: Keyword near the beginning

- **WHEN** the first chunk of a NULL-classified file contains
  "Niederschrift"
- **THEN** `isProtocoll = true`

#### Scenario: Body-only mention does not classify

- **WHEN** "Beschluss" occurs only in mid-document chunks of a file with
  a non-descript name and no link path
- **THEN** the file stays `NULL`

### Requirement: Result extraction with multiplicity detection

For each `isProtocoll = true` file the system SHALL determine
`protocolResult` and `protocolResultScope`. A single reachable agenda
item with non-null `AgendaItem.result` (both paper link directions) →
that result verbatim, `SingleResult`. Multiple detected decision blocks
→ `MultiResult` with `protocolResult` NULL. Ambiguous counts →
`Unklar`. LLM extraction fills `protocolResult` only for single-topic
files and SHALL be validated verbatim against the masked document text
before storage.

#### Scenario: Single-topic file with structured result

- **WHEN** a protocol file's paper chain reaches exactly one agenda item
  whose `result` is "Zugestimmt zu geändertem Beschlusstext"
- **THEN** `protocolResult = "Zugestimmt zu geändertem Beschlusstext"`
  and `protocolResultScope = SingleResult`

#### Scenario: Multi-topic protocol

- **WHEN** a session-protocol file contains decision blocks for several
  agenda items (distinct Beschluss/Abstimmung sections)
- **THEN** `protocolResultScope = MultiResult` and `protocolResult` stays
  NULL

### Requirement: Update-hook integration

Newly ingested files SHALL be classified and result-extracted by the
update orchestration as a stage after the PII masking phase, mirroring
the row-scoped `pii_mask_*` hook semantics: scope may be narrowed to the
newly ingested files, the stage SHALL treat garbled/HTML text rows
best-effort without exceptions, and it SHALL be idempotent on reruns
(reclassification overwrites stale values).

#### Scenario: New ingestion classified on next run

- **WHEN** the update run ingests a new protocol file and its chunks
- **THEN** the classification stage sets `isProtocoll` /
  `protocolResult` / `protocolResultScope` for that file during the same
  run, without touching its text mirrors

#### Scenario: Rerun is idempotent

- **WHEN** the classification stage runs twice over the same unchanged
  files
- **THEN** the second run produces column values identical to the first
