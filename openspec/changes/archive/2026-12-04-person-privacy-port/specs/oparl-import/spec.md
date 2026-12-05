# Spec Delta

## MODIFIED Requirements

### Requirement: Full schema generation
The schema generator SHALL crawl the OParl API starting from the system root, detect entity types and their relationships, create main tables plus many-to-many association tables (typed scalar columns derived from observed JSON, JSONB payload preserved), and import all discovered entities. Re-runs SHALL detect pre-existing tables and preserve existing data instead of dropping them, recording a preservation snapshot of what was found. For person records the PRIVACY boundary (capability `person-privacy`) modifies this contract: the stored JSONB payload SHALL be redacted of name-bearing keys, the name columns `name`, `givenname`, `familyname` SHALL be left without values, and the display name SHALL be encrypted into `"Person_meta"` with the configured public key — after the migration cutover an import of name-bearing person records without a configured public key SHALL fail loudly instead of silently storing or dropping plaintext names.

#### Scenario: Import into empty database
- **WHEN** the generator runs against a database without OParl tables and a reachable OParl endpoint
- **THEN** main and association tables for the OParl entity types exist and contain the imported entities with their `oparlKey`/`oparlId` and JSON payload

#### Scenario: Re-import preserves data
- **WHEN** the generator is run a second time on a database that already contains imported entities
- **THEN** existing rows are preserved (not dropped) and the run reports the preserved state

#### Scenario: Person import stores no plaintext names
- **WHEN** a person record with display name is imported and the public key is configured
- **THEN** the person row is name-free, the stored JSONB payload carries no name-bearing keys, and the encrypted name is present in `"Person_meta"` for that person

#### Scenario: Person import convergence on re-import
- **WHEN** the same person is re-imported with an updated display name
- **THEN** the existing `Person_meta` row is updated in place (same person reference, new ciphertext and `key_id`), not duplicated
