# Proposal

## Why

Person names are stored in plaintext in the `riski_agentic` database (`"Person".name/givenname/familyname` plus the raw OParl record in `"Person".data`), readable by both DB roles. The sibling project `../rismdl` solved exactly this with its `person-privacy` capability (openspec change `2026-11-22-person-pseudonymization`): RSA-OAEP-SHA256-encrypted names in a dedicated table plus a deny-by-default RLS gate. Porting it brings riski to the same GDPR-conformant pseudonymization level, keeps both projects consistent, and unblocks the deferred `File.content` drop (todo item: gated on "the rismdl-migration boundary being clear"). The port must keep the whole pipeline working: import, update phases, and PII masking legitimately need access to the — otherwise encrypted and access-controlled — person names, so the design has to provide credential + key access for exactly those procedures.

## What Changes

- **New `person-privacy` capability** (faithful port of rismdl):
  - New table `"Person_meta"` (1:1 to `"Person"` via `person_sid` UNIQUE FK) holding the display name encrypted: `name_encrypted BYTEA NOT NULL` (RSA-OAEP-SHA256, base64 bytes in column), `algo VARCHAR(64) DEFAULT 'RSA-OAEP-SHA256'`, `key_id VARCHAR(64)` (16-hex SHA-256 fingerprint of the public key; rotation-traceable), `access INTEGER NOT NULL DEFAULT 1`, plus `sid`/`uid`/`timestamp`.
  - Key custody: `PERSON_NAME_PUBLIC_KEY` / `PERSON_NAME_PUBLIC_KEY_FILE` (PEM path, `file://` path, or inline PEM) for encrypt-only ingest; `PERSON_NAME_PRIVATE_KEY` / `PERSON_NAME_PRIVATE_KEY_FILE` for the reveal path. The deployment re-uses the EXISTING pair at `~/.ris-keys/` (`person_names_public.pem` / `person_names_private.pem`, created for rismdl) — both projects share one key id, outside the repo, private key mode 0600.
  - PostgreSQL row-level security on `"Person_meta"`: `ENABLE` + `FORCE ROW LEVEL SECURITY`, deny-by-default policy `personal_data_gate` comparing a numeric session setting `app.access_level` against threshold `900`; unset/empty credential ⇒ row invisible (fail-closed). `REVOKE ALL ON "Person_meta" FROM wiski`. Maintenance tooling presents credential `999`.
- **Database migration of existing data** (`scripts/person_privacy_migrate.py`, one-off): snapshot first, then encrypt-then-redact-then-drop — backfill `"Person_meta"` from existing `"Person".name`, redact name keys from `"Person".data` JSONB, drop the legacy plaintext columns `name`, `givenname`, `familyname` (migration-before-column-drop). Refuses to run without a public key unless `--force` (names dropped without encryption, irreversible).
- **Encrypted-at-ingest import** (`src/pgGen.py`): person upserts write `name`-free `"Person"` rows, redact name keys from the stored JSONB payload, and encrypt the display name into `"Person_meta"` via the public key. **BREAKING**: after cutover, importing without `PERSON_NAME_PUBLIC_KEY` configured fails loudly instead of silently storing names.
- **Script access to gated/decrypted data** (the pipelines' legitimate need): the DB access layer (`src/db/__init__.py`) gains an access-level credential option (`set_config('app.access_level', <level>, false)` on every fresh connection of an engine), used by import, the update pipeline, and PII masking (credential 999 = `PERSONAL_ACCESS_THRESHOLD`-passing maintenance credential).
- **Masking + guard vocabulary switch**: `pgPiiMask.load_vocabulary()`, `scripts/pii_givenvocab_mask.py` and the result-summarizer PII guard switch from plaintext `Person` columns to decrypted `"Person_meta"` names (private key + credential). Decrypt happens only in memory; names are never written back in plaintext anywhere.
- **Single disclosure path**: `scripts/person_reveal.py` (port of rismdl `reveal_users.py`) — the only code path that outputs plaintext names, credential- and key-gated.
- **RLS gate verification**: `scripts/person_rls_gate_verify.py` (slimmed port of rismdl `verify_rls_gate.py`) proving deny-by-default behavior on live data.
- **Docs**: new `docs/dataprotection.md` (attacker model, key runbook, rotation, SQL-console trap); README data-model/setup sections; `docs/riski_ddl.sql` snapshot refresh.

## Capabilities

### New Capabilities

- `person-privacy`: encrypted storage of person display names (`"Person_meta"`), key id custody/rotation traceability, name-free person tables, deny-by-default RLS gate with the `app.access_level` credential, encrypted-at-ingest import, migration of existing plaintext names, and the single gated disclosure path (mirrors rismdl's `person-privacy` spec).

### Modified Capabilities

- `oparl-import`: person import must write name-free rows — the stored JSONB payload is redacted of name keys and the display name is encrypted into `"Person_meta"` (changes the "JSONB payload preserved" guarantee for person records and adds the ingest-side encryption contract).
- `pii-text-masking`: the masking vocabulary is derived from decrypted `"Person_meta"` names instead of plaintext `Person` columns (vocabulary-source requirement; masking output behavior unchanged).
- `result-summarizer`: the PII guard's name detector sources its vocabulary from decrypted `"Person_meta"` names (guard behavior unchanged, vocabulary source changes).
- `database-access-layer`: engines can be created with an `app.access_level` session credential applied on every fresh pooled connection (access-controlled rows are queryable only for credentialed maintenance connections).

## Impact

- **Code (new)**: `src/privacy.py` (RSA-OAEP-SHA256 helpers: `encrypt_name`, `decrypt_name`, `key_id`, key loading; `cryptography` — already in `requirements.txt`), `src/db/rls.py` (policy provisioning, thresholds, credential helpers), `scripts/person_privacy_migrate.py`, `scripts/person_reveal.py`, `scripts/person_rls_gate_verify.py`.
- **Code (modified)**: `src/pgGen.py` (person ingest hook: redact + encrypt; loud failure without key), `src/db/__init__.py` (`access_level` on engine/context-manager), `src/update/pgPiiMask.py`, `scripts/pii_givenvocab_mask.py` (vocabulary via decrypt), `src/search/pgResultSummarizer.py` (guard vocabulary source).
- **Schema**: additive `"Person_meta"` table; destructive `ALTER TABLE "Person" DROP COLUMN name/givenname/familyname` only after successful backfill; RLS objects on `"Person_meta"`; RO-role `REVOKE`. DDL snapshot `docs/riski_ddl.sql` regenerated.
- **Ops/deployment**: no new key ceremony — the existing `~/.ris-keys/` pair (shared with rismdl, same `key_id`) is referenced via `PERSON_NAME_*` env for cron/update runs and the API server, and the migration runs once; note rotation is a cross-project concern (both projects share the pair).
- **Trust model**: private-key holders = update pipeline + API server (in-memory decrypt for masking/guard) + reveal script; import is encrypt-only (public key). Names never logged; masks/pseudonyms unchanged.
- **Unblocks**: todo item "drop `File.content`" (rismdl-migration boundary clear after this change).
- **Out of scope**, registered as follow-ups: `File.name`/filename title PII (design reference change `pii-filetitle-mirrors`), author names inside `kg_statements.fields_json`, `Location` address fields.
