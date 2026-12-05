# person-privacy Specification

## Purpose

Stores person display names encrypted (RSA-OAEP-SHA256) in a dedicated
`"Person_meta"` table instead of plaintext columns, gates that table behind a
deny-by-default PostgreSQL row-level security policy keyed on an
`app.access_level` session credential, encrypts names at ingest, migrates
existing plaintext names (encrypt-then-drop), and defines the single gated
disclosure path — mirroring the sibling project's `person-privacy` capability
(rismdl change `2026-11-22-person-pseudonymization`).

## Requirements

### Requirement: Encrypted person name storage
The system SHALL store person display names ONLY as ciphertext in the
`"Person_meta"` table — one row per person via a unique FK into `"Person"`,
column `name_encrypted` (BYTEA, base64 bytes of RSA-OAEP-SHA256 ciphertext
over the UTF-8 name) with algorithm and key-fingerprint metadata recorded per
row. No pipeline-managed table SHALL retain a plaintext person name column;
the non-identifying columns `affix`, `formofaddress`, `gender` remain as
declared by `pii-text-masking`.

#### Scenario: Schema columns per row
- **WHEN** `"Person_meta"` is provisioned
- **THEN** it carries `name_encrypted BYTEA NOT NULL`, `algo VARCHAR(64)
  DEFAULT 'RSA-OAEP-SHA256'`, `key_id VARCHAR(64)`, `access INTEGER NOT NULL
  DEFAULT 1`, `person_sid` (unique FK, ON UPDATE/DELETE CASCADE) and
  `sid`/`created`/`modified` bookkeeping

#### Scenario: Ciphertext roundtrip
- **WHEN** a display name is encrypted into `Person_meta` and later decrypted
  with the matching private key on a credentialed connection
- **THEN** the original UTF-8 name is recovered, and the row carries
  `algo = 'RSA-OAEP-SHA256'` and the correct 16-hex `key_id`

#### Scenario: No plaintext name column after migration
- **WHEN** `information_schema.columns` is queried for `"Person"`
- **THEN** the columns `name`, `givenname`, `familyname` do not exist and no
  name value is present in `Person_meta` as anything but ciphertext


### Requirement: Key custody and rotation traceability
Public and private keys SHALL be supplied via the environment variables
`PERSON_NAME_PUBLIC_KEY` (- `_FILE` alias) and `PERSON_NAME_PRIVATE_KEY`
(`_FILE` alias). Keys SHALL live outside the repository; the private key SHALL
be mode 0600 and no key material SHALL ever be stored in the database. The
deployment MAY share one key pair with the sibling project. Every
`Person_meta` row SHALL record the encrypting key's `key_id` (16-hex
SHA-256 fingerprint) so rotation stays traceable.

#### Scenario: Key id recorded per row
- **WHEN** a name is encrypted with a configured public key and stored
- **THEN** the stored row's `key_id` equals the SHA-256 fingerprint of that
  public key's DER encoding (first 16 hex characters)

#### Scenario: Rotation leaves traceable mixed key ids
- **WHEN** the key pair is rotated (new pair, re-encryption/re-ingest, old
  private key archived)
- **THEN** untouched rows keep their old `key_id` and touched rows carry the
  new one, so every row remains attributable to the key that encrypted it

#### Scenario: Wrong or missing key never crashes the pipeline
- **WHEN** decryption is attempted with the wrong key, a corrupt value, or no
  private key is configured
- **THEN** decryption helpers return "not available" instead of raising; only
  the migration script converts a missing public key into a hard refusal


### Requirement: Deny-by-default access gate on Person_meta
The system SHALL enable and FORCE row-level security on `"Person_meta"` with a
policy (`personal_data_gate`) making rows visible ONLY when the numeric
session setting `app.access_level` is `>= 900`
(`PERSONAL_ACCESS_THRESHOLD`); unset, empty or non-numeric credentials fail
closed to zero rows. The RO role SHALL hold no privileges on `"Person_meta"`
at all. The credential SHALL be a session setting, never part of the DSN;
the owner is subject to it (FORCE RLS).

#### Scenario: Unset credential sees nothing
- **WHEN** a session queries `"Person_meta"` without presenting
  `app.access_level`
- **THEN** zero rows are returned and no error is raised (fail-closed)

#### Scenario: Credential below threshold sees nothing
- **WHEN** a session presents `app.access_level = 899` and queries
  `"Person_meta"`
- **THEN** zero rows are returned

#### Scenario: Owner with maintenance credential reads ciphertext
- **WHEN** the owner role presents `app.access_level = 900` or higher
- **THEN** `Person_meta` rows (ciphertext) are readable; the private key is
  still required to obtain plaintext

#### Scenario: Read-only role has no privileges
- **WHEN** the RO role attempts any access to `"Person_meta"`, with or without
  a credential
- **THEN** the access is denied by privilege, independent of RLS policy


### Requirement: Maintenance credential on every fresh connection
Processes that legitimately work with gated rows (import, update pipeline, PII
masking, maintenance scripts) SHALL present the maintenance credential
(`app.access_level = 999`) on EVERY fresh pooled connection of their engine via
a connect-time hook, so credential stamping survives connection recycling and
pool reuse; connections created without the credential request SHALL keep the
existing unset behavior.

#### Scenario: Credential survives connection recycling
- **WHEN** a credentialed engine's connection is recycled and a new pooled
  connection is opened
- **THEN** the new connection carries `current_setting('app.access_level') =
  '999'` without caller action

#### Scenario: Default connections unchanged
- **WHEN** modules create engines without requesting an access-level credential
- **THEN** connections carry no credential (deny-by-default semantics apply)


### Requirement: Encrypted-at-ingest import with mandatory key
Person import SHALL write name-free `"Person"` rows: name-bearing keys SHALL
be redacted from the stored JSONB payload, the (legacy) name columns SHALL not
receive values, and the display name SHALL be encrypted into `"Person_meta"`
with the configured public key (idempotent convergence). After the migration
cutover, an import encountering name-bearing person records without a
configured public key SHALL fail loudly instead of silently storing or
dropping plaintext names.

#### Scenario: Person imported with key configured
- **WHEN** an OParl person record is imported with `PERSON_NAME_PUBLIC_KEY`
  set
- **THEN** `"Person"` carries no name value, the JSONB payload contains no
  name-bearing keys, and `Person_meta` holds the encrypted display name

#### Scenario: Import without key fails loudly
- **WHEN** the import runs after cutover without a public key configured and
  person records carry names
- **THEN** the import reports a configuration error and the affected records
  are not persisted with plaintext names


### Requirement: Migration of existing plaintext names (encrypt-then-drop)
A one-off migration script SHALL migrate existing plaintext names. It SHALL
refuse to run without a public key unless `--force` is given (forced mode
drops names without encryption — irreversible — and warns). The ordered flow
SHALL be: snapshot first, encrypt-backfill `"Person_meta"`, redact
name-bearing keys from the stored JSONB payloads, then drop the legacy
plaintext columns. Re-runs SHALL be safe: once the columns are dropped the
script reports nothing to migrate and exits successfully.

#### Scenario: Refusal without key
- **WHEN** the migration runs without `PERSON_NAME_PUBLIC_KEY` and without
  `--force`
- **THEN** it exits with an error explaining the irreversible alternative and
  changes nothing

#### Scenario: Ordered encrypt-then-drop
- **WHEN** the migration completes on a legacy database (credentialed run —
  FORCE RLS binds the owner)
- **THEN** every prior plaintext name is present as ciphertext in
  `Person_meta` before the `"Person"` name columns are dropped, and the JSONB
  payload no longer carries name keys

#### Scenario: Idempotent re-run
- **WHEN** the migration is invoked again after a successful run
- **THEN** it detects the dropped columns, reports nothing to migrate, and
  exits successfully without side effects


### Requirement: Single disclosure path
Exactly one script SHALL produce plaintext person names from the database
(`scripts/person_reveal.py`): it requires both the private key and a
credentialed connection, and supports filters and limits. Without a private
key it SHALL print only non-name identifiers (uid, oparlId, url). All other
decryption (masking/vocabulary, pseudonym guard) SHALL remain in-memory only —
decrypted names are never written back into any table, log, or report.

#### Scenario: Reveal with key and credential
- **WHEN** the reveal script runs with the private key and
  `app.access_level = 999`
- **THEN** it outputs persons with their decrypted display names (filtered as
  requested)

#### Scenario: Reveal without key
- **WHEN** the reveal script runs without the private key
- **THEN** it lists only identifiers and never plaintext names

#### Scenario: In-memory rule for pipeline decryption
- **WHEN** the masking vocabulary or the summarizer guard decrypts names
- **THEN** the decrypted values exist only in process memory (no table write,
  no log emission, no report content)


### Requirement: Gate verification script
A verification script SHALL prove the gate behavior on demand: it checks that
(a) a session without credential, (b) a session below threshold, and (c) the
RO role see zero `"Person_meta"` rows, and that (d) the owner with a passing
credential sees rows; it SHALL exit non-zero when any verdict fails.

#### Scenario: Gate intact
- **WHEN** the verification script runs on a correctly provisioned database
- **THEN** all four verdicts pass and the exit code is 0

#### Scenario: Gate broken detected
- **WHEN** the verification script runs on a database where a closure property
  is violated (e.g. a missing policy or an unintended grant)
- **THEN** the failing verdict is named and the exit code is non-zero

