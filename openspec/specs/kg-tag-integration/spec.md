# kg-tag-integration Specification

## Purpose

risi topics (the 23-tag ris-ki set) and their grounded qualifiers integrate
into the provenance-stamped tag tables riski already maintains, so
search/facet consumers read them through the standard tag paths while the
vocabulary itself evolves as data (new tags/qualifiers = inserts, with an
optional re-classification pass) — no schema growth for later additions.

## Requirements

### Requirement: Provenance-stamped topic tags in existing tag tables
kg topic assignments SHALL be written to the unified assignment store as `Tag` rows under the registry's file-tags scheme URI with per-row `source` (extraction method, e.g. `sysone`) and numeric `confidence`, keyed on the existing `oparl_key` string identifier and readable by existing consumers through the compatibility view; the legacy `File_tags`/`File_tags_assoc` tables SHALL become frozen read-only after the migration, and associations of other schemes SHALL remain untouched.

#### Scenario: Topic tag visible to existing consumers
- **WHEN** the kg tag migration runs on a document that carries system-e tags
- **THEN** the document's `oparl_key` shows in the compatibility view rows carrying the file-tags scheme with the confidence value, joinable via the same view existing consumers use

#### Scenario: Existing schemes unaffected
- **WHEN** kg tags are written for documents that also carry `document-type` scheme tags
- **THEN** no `document-type` association row is modified or removed

### Requirement: Vocabulary evolution stays data-only
New tags and qualifiers SHALL enter as dataclass entries in the local registry (definitions and broader links) and land as concept rows on the next vocabulary sync plus assignment rows on the next tagging run; the vocabulary file used by the extractor SHALL be derived from the registry rather than edited; later vocabulary changes SHALL NOT require database DDL, and an optional re-classification pass SHALL remove kg-scheme assignment rows before the extractor re-tags the affected documents.

#### Scenario: New tag without DDL
- **WHEN** a new tag is added to the local registry and the sync plus tagging run
- **THEN** the tag appears as a file-tags concept and subsequent documents can carry it as scheme rows, while existing rows stay untouched

#### Scenario: Re-classification after vocabulary change
- **WHEN** the vocabulary changes and an explicit re-classification pass is invoked
- **THEN** assignment rows under the file-tags scheme for the affected documents are removed first and re-created by the extractor, so discontinued tags do not linger
