# Spec Delta

## MODIFIED Requirements

### Requirement: Tag management over an item table
The tag manager SHALL manage tags for any item table through the unified rismdl-style
assignment store (relation-style `Tag`/`Qualifier` rows over registry concept URIs).
It SHALL construct only for existing item tables (raising otherwise) and support adding
tags to items (creating unknown tag concepts in the paper-types scheme), listing an
item's tags, all-tag and any-tag item searches, and catalog add/remove; invalid inputs
SHALL be rejected. Assignment rows SHALL carry a scheme URI facet, `source`, and
`confidence` (legacy rows default scheme-less, 1.0); queries SHALL support scheme
filtering.

#### Scenario: Add tags creates tag rows and associations
- **WHEN** tags are added to an existing item, including tags not yet present
- **THEN** new tag concept rows are created in the local scheme and assignment rows link the item to all given tags

#### Scenario: Query by all tags
- **WHEN** items are searched requiring all of a set of tags
- **THEN** only items associated with every tag in the set are returned

#### Scenario: Query by any tag
- **WHEN** items are searched requiring any of a set of tags
- **THEN** every item associated with at least one tag in the set is returned

#### Scenario: Item tags lookup
- **WHEN** the tags of a specific item are requested
- **THEN** the exact set of tags associated with that item is returned

#### Scenario: Missing item table rejected
- **WHEN** the manager is constructed for a table that does not exist
- **THEN** construction raises an error

#### Scenario: Add tags with scheme and provenance
- **WHEN** tags are added with the paper-types scheme, source `papertype`,
  and confidence 1.0
- **THEN** the assignment rows store scheme URI, source, and confidence, and
  the item is listed under that scheme

#### Scenario: Query by scheme
- **WHEN** items are searched for a tag restricted to the paper-types scheme
- **THEN** associations of the same tag name under other schemes are ignored

#### Scenario: Legacy associations remain valid
- **WHEN** pre-existing association rows without scheme/source are queried
- **THEN** they are returned with defaults and no data is lost

## ADDED Requirements

### Requirement: Optional external counterpart references on documents
The document model SHALL provide optional fields for the name and URL of external related information (e.g. a spreadsheet in the city's open data portal that is the counterpart of a document). The fields SHALL remain empty until a dedicated population source exists, populated values SHALL be preserved unchanged by all enrichment passes, and the intended use SHALL be documented.

#### Scenario: Fields empty by default
- **WHEN** a document row is created or migrated through the normal pipelines
- **THEN** the external counterpart fields are NULL and no pipeline populates them

#### Scenario: Populated value preserved
- **WHEN** an external counterpart name and URL are set on a document (manually or by a future population step) and any enrichment pass re-runs
- **THEN** the values remain unchanged
