# tag-vocabulary Specification

## Purpose

riski maintains its own SKOS-style vocabulary registry in the rismdl pattern: local schemes (the 23 topic tags, their qualifiers, German paper types), references to rismdl's shared schemes and the registered external ontologies, and a sync/drift mechanism against the vocabulary tables of the shared `ris` database (same credentials), so tag and qualifier knowledge is formalized as external + local schemas and concepts instead of scattered literals.

## Requirements

### Requirement: Local scheme and concept registry
The system SHALL maintain a local registry module defining schemes, concepts, ontology registrations and concept mappings as data, importable without any database. It SHALL follow the rismdl pattern (base URI `https://ris-ki.de/ris`, concept URIs `{scheme_uri}#{name}`) and define the local schemes `file-tags`, `tag-qualifiers` and `paper-types`.

#### Scenario: Registry imports without a database
- **WHEN** the registry module is imported in a fresh environment with no database connection
- **THEN** all schemes, concepts, ontology registrations and mappings are readable, and concept URIs resolve to `{scheme_uri}#{name}`

#### Scenario: Local schemes carry the current tag knowledge
- **WHEN** the three local schemes are inspected
- **THEN** `file-tags` defines the 23 ris-ki topic tags as concepts, `tag-qualifiers` one concept per legal qualifier value, and `paper-types` the German document-type and structural values not covered by rismdl's six doc-types concepts (e.g. TOP, Bekanntgaben, Vorlagen)

#### Scenario: Papertypes map into doc-types via closeMatch
- **WHEN** the paper-types concepts for mapped papertypes are inspected
- **THEN** every distinct `Paper.paperType` value resolves (e.g. `Haushalt` with a closeMatch to `doc-types#Information` and budgetary-planning in its definition; `Offenlage` with a closeMatch to `doc-types#Result` as publication of results from non-public meetings), while structural tags without a defensible counterpart remain closeMatch-free

#### Scenario: Tag strings preserved verbatim
- **WHEN** the file-tags scheme concepts are inspected
- **THEN** each prefLabel equals the current tag string byte for byte (including `Building Construction`, `Work/Labour`, `city development`, `smart city`), and the German definition matches the current vocabulary entry

#### Scenario: Qualifier pairs encoded as broader links
- **WHEN** the tag-qualifiers concepts are inspected
- **THEN** every qualifier concept's broader link points at its parent tag concept, reproducing exactly the 9 current legal (tag, qualifier) pairs and no others

### Requirement: External scheme and ontology references
The registry SHALL reference rismdl's shared schemes (doc-types, rel-types, grounding-keys, access-levels, organization-classes) and the five registered external ontologies (Schema.org, SKOS, DCAT, DC Terms, ORG) as external entries resolvable by URI, without modifying them.

#### Scenario: External ontologies registered verbatim
- **WHEN** the registry's ontology registrations are compared against rismdl's
- **THEN** the set of URIs, titles and namespaces matches rismdl's registry exactly, and no local scheme shadows them

#### Scenario: Registry imports without a database
- **WHEN** the registry module is imported in a fresh environment with no database connection
- **THEN** all schemes, concepts, ontology registrations and mappings are readable, and concept URIs resolve to `{scheme_uri}#{name}`

#### Scenario: Tag strings preserved verbatim
- **WHEN** the file-tags scheme concepts are inspected
- **THEN** each prefLabel equals the current tag string byte for byte (including `Building Construction`, `Work/Labour`, `city development`, `smart city`), and the German definition matches the current vocabulary entry

#### Scenario: Qualifier pairs encoded as broader links
- **WHEN** the tag-qualifiers concepts are inspected
- **THEN** every qualifier concept's broader link points at its parent tag concept, reproducing exactly the 9 current legal (tag, qualifier) pairs and no others

### Requirement: Vocabulary lookup and qualifier validation helper
The registry SHALL provide lookup and validation helpers: resolving a tag string to its concept URI (prefLabel lookup), resolving a qualifier string relative to a tag, and validating a (tag, qualifier) pair against the broader links. Validation SHALL reject any (tag, qualifier) pair that is not defined by a broader link, mirroring the strictness of rismdl's grounding-facts validation.

#### Scenario: Undefined pair rejected
- **WHEN** pair validation is called with a tag and a qualifier that has no broader link to that tag (e.g. `Ausbau` with `Building Construction`)
- **THEN** validation fails with an error naming the rejected pair

#### Scenario: Defined pair accepted
- **WHEN** pair validation is called with `Building Construction` and `Sanierung`
- **THEN** validation succeeds and returns the qualifier concept URI

### Requirement: Vocabulary sync to the shared ris database
A sync command SHALL write the local schemes, concepts and ontology registrations to the shared `ris` database vocabulary tables using additive idempotent upserts, never deleting rows and never writing `schema_mappings`. Rows already managed by rismdl SHALL be compared against the local registry and reported, not rewritten. Sync SHALL be optional at runtime: all riski tag behaviour SHALL function from the local registry and local database alone when the shared `ris` database is unreachable.

#### Scenario: Push adds only riski-owned rows
- **WHEN** the sync push runs against a `ris` database already seeded by rismdl
- **THEN** only the local schemes (file-tags, tag-qualifiers, paper-types), their concepts and the ontology registrations are inserted or updated, rismdl's existing vocabulary rows are unchanged, and no `schema_mappings` row is created or deleted

#### Scenario: Re-run is idempotent
- **WHEN** the sync push runs twice in a row
- **THEN** the second run changes no rows (byte-identical content) and reports the same counts

#### Scenario: Shared database unavailable
- **WHEN** the sync push runs while the shared `ris` database is unreachable
- **THEN** the command fails with a clear error and no local tag behaviour is affected; subsequent local operations remain fully functional

### Requirement: Drift and parity check
A check command SHALL compare the local registry against the shared `ris` database vocabulary tables and report drift (missing rows, differing definitions, unexpected schema_mappings deletions), exiting non-zero when drift is detected. It SHALL optionally compare against a rismdl registry export for repo-level parity.

#### Scenario: Clean state passes
- **WHEN** the check runs right after a successful sync push with an unchanged registry
- **THEN** no drift is reported and the command exits 0

#### Scenario: Drift detected
- **WHEN** a shared `ris` database vocabulary row that belongs to a local scheme is deleted or altered externally and the check runs
- **THEN** the drift is listed with table and URI, and the command exits non-zero
