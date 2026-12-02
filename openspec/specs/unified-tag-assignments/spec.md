# unified-tag-assignments Specification

## Purpose

One rismdl-style tag+qualifier assignment store for all tagged item types: relation-style rows (Tag/Qualifier) over registry concept URIs with per-row provenance and confidence, write-time pair validation, an idempotent migration of the legacy `File_tags_assoc` schemes and kg qualifier data, and a compatibility view so existing consumers keep working during transition.

## Requirements

### Requirement: Relation-style assignment rows
Tag assignments for Paper, AgendaItem and File items SHALL be stored in one assignment table of relation-style rows. Each row SHALL carry the item endpoint as a `{item_table}_{sid}` uid plus the item's `oparlKey`, the row type (`Tag` or `Qualifier`), the tag's registry concept URI, the scheme URI, the provenance `source`, and a numeric `confidence` (default 1.0); `Tag` rows MAY carry one grounded qualifier concept URI. Allowed `source` values SHALL remain the current provenance set.

#### Scenario: Topic tag assignment stored rismdl-style
- **WHEN** a document carries the topic tag `Mobility` with confidence 0.87 from `sysone`
- **THEN** one `Tag` row exists with the item uid and oparlKey, concept URI `https://ris-ki.de/ris/file-tags#Mobility`, scheme URI `https://ris-ki.de/ris/file-tags`, source `sysone`, and confidence 0.87

#### Scenario: Item table coverage
- **WHEN** tags are written for items of different item tables
- **THEN** rows for all item tables live in the same assignment table, distinguishable by the uid prefix, with no per-item tag tables required

### Requirement: Tag-plus-qualifier semantics and pair validation
A `Tag` row SHALL carry at most one grounded qualifier via its qualifier concept URI. Writers SHALL validate the (tag concept, qualifier concept) pair against the registry broader links before persisting; an undefined pair SHALL be rejected (counted as rejected) exactly as today's qualifier gating does. Rejected qualifier attempts SHALL NOT silently downgrade to unqualified rows.

#### Scenario: Grounded qualifier stored
- **WHEN** a tagging result carries `Building Construction` with `Sanierung` above the qualifier confidence threshold
- **THEN** the `Tag` row stores the Sanierung qualifier concept URI and the qualifier confidence

#### Scenario: Illegal pair rejected
- **WHEN** a writer attempts `Building Construction` with `Ausbau`
- **THEN** the write is rejected with a pair-validation error and the rejection is counted in the run statistics, and no row is persisted for the rejected qualifier

### Requirement: Legacy migration mapping
An idempotent migration SHALL move legacy association data into the assignment store: existing `File_tags_assoc` rows become `Tag` rows with mapped scheme URIs, grounded kg qualifier values become the row's qualifier URI, and extra `doc_qualifiers` rows become `Qualifier` evidence rows rather than being dropped.

#### Scenario: kg-topic rows migrate
- **WHEN** the migration applies on a database with kg-topic `File_tags_assoc` rows
- **THEN** each row becomes a `Tag` row under the file-tags scheme URI with source and confidence preserved

#### Scenario: document-type rows migrate with scheme mapping
- **WHEN** the migration applies on a database with `document-type` association rows
- **THEN** rows whose tag maps to an rismdl doc-types concept keep both the paper-types concept URI and the recorded closeMatch, and unmapped tags land under the paper-types scheme URI

#### Scenario: Duplicate qualifiers preserved as evidence
- **WHEN** a legacy document has more than one `doc_qualifiers` row for the same tag
- **THEN** the first (strongest confidence) grounds the `Tag` row's qualifier URI and the remaining rows persist as `Qualifier`-type rows referencing the same item, so no evidence is lost

### Requirement: Migration execution contract
The migration SHALL dry-run by default with an explicit apply flag, upsert on a stable key, resolve item identifiers before writing (aborting apply-mode on unresolved items), and verify per-source row counts against the legacy tables.

#### Scenario: Re-run does not duplicate
- **WHEN** the migration runs twice with the apply flag
- **THEN** no duplicate rows appear and the count verification reports parity with the legacy tables

#### Scenario: Unresolved item aborts apply
- **WHEN** apply-mode encounters an association whose item identifier does not resolve
- **THEN** the migration aborts without reporting success, listing the unresolved items

### Requirement: Consumer compatibility during transition
A compatibility view SHALL expose the legacy association shape (`oparl_key`, tag string, qualifier string, scheme value, source, confidence) derived from the assignment store, so existing readers (facet queries, coverage reporting, topic routing) keep working without schema knowledge of the new store. The view SHALL resolve concept URIs back to the exact current tag/qualifier strings and legacy scheme values.

#### Scenario: Facet query unchanged
- **WHEN** an existing consumer queries tags for an item through the compatibility view
- **THEN** it receives the same tag strings, scheme values, sources and confidences as before the migration, including qualifier strings where grounded

#### Scenario: Coverage report by scheme
- **WHEN** the derivation coverage reporting runs after migration
- **THEN** the per-table/per-scheme breakdown is produced with the same scheme names as before (resolved through the view), plus new per-scheme-URI breakdowns
