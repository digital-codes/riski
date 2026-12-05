# Tasks

## 1. Crypto module port (`src/privacy.py`)

- [x] 1.1 Port rismdl `ris_ingest/privacy.py` → `src/privacy.py`: `ALGO = "RSA-OAEP-SHA256"`, OAEP(MGF1/SHA-256) padding, env key loaders `PERSON_NAME_PUBLIC_KEY(_FILE)` / `PERSON_NAME_PRIVATE_KEY(_FILE)` (PEM path, `file://` path, inline PEM; non-raising → `Optional`), `key_id()` (16-hex SHA-256 of DER SPKI), `encrypt_name()` returning `(base64-bytes, key_id)` or None, `decrypt_name()`. Verify: `pytest src/tests/test_privacy.py` (ported: roundtrip, wrong-key→None, no-key→None, public-key-cannot-decrypt, file-path load, `key_id` stability).
- [x] 1.2 Unit test: the existing rismdl provisioning fits the loading helpers — verify `key_id()` over `/home/agent/.ris-keys/person_names_public.pem` (`PERSON_NAME_PUBLIC_KEY`) resolves without error and returns a stable 16-hex id (skip gracefully when the path is absent). Verify: test passes locally with the shared pair present.

## 2. DB access layer credential option

- [x] 2.1 Extend `src/db/__init__.py`: `get_engine(url=None, readonly=False, access_level=None, ...)` and `db_connection(...)` gain `access_level`; a `sqlalchemy.event.listen(engine, "connect", ...)` hook issues `SELECT set_config('app.access_level', %s, false)` on every fresh pooled connection; credential never enters the URL. Verify: new unit test asserts `current_setting('app.access_level', true)` returns the requested value on a pooled/recycled connection and that engines without the option behave unchanged with identical URLs.
- [x] 2.2 Document the option in the module docstring (credentialed = maintenance only). Verify: docstring mentions `app.access_level`, 999 maintenance / 900 threshold and the set_config rollback semantics (session-local, non-transaction-persist).

## 3. RLS provisioning module (`src/db/rls.py`)

- [x] 3.1 Create `src/db/rls.py`: `PERSONAL_ACCESS_THRESHOLD = 900`, maintenance credential 999 constant, `PERSONAL_POLICY` (regex-guarded numeric compare, deny-by-default), `apply_rls(engine)` idempotent (ENABLE + FORCE RLS on `"Person_meta"`, `DROP POLICY IF EXISTS`/`CREATE POLICY personal_data_gate`, `REVOKE ALL ... FROM wiski`), ensure-DDL for additive `"Person_meta"` (`sid` bigserial PK, `created`/`modified`, `name_encrypted BYTEA NOT NULL`, `algo VARCHAR(64) DEFAULT 'RSA-OAEP-SHA256'`, `key_id VARCHAR(64)`, `access INTEGER NOT NULL DEFAULT 1`, `person_sid BIGINT UNIQUE NOT NULL REFERENCES "Person"(sid) ON UPDATE CASCADE ON DELETE CASCADE`), and `ensure_person_privacy()` combining both. Verify: pytest pg-integration test asserts `pg_policies` contains `personal_data_gate`, `relrowsecurity`/`relforcerowsecurity` on `"Person_meta"`, RO privilege check, and re-run is a no-op.
- [x] 3.2 Wire `ensure_person_privacy()` into `src/pgGen.py::main()` (schema path + import path, best-effort idempotent). Verify: a schema-only `pgGen` run on a fresh test DB creates the table + policy; a second run changes nothing.

## 4. Privacy-mode ingest (`pgGen` person hook)

- [x] 4.1 In `src/pgGen.py` add the person hook (feature-detect legacy mode vs privacy mode via information_schema presence of `"Person".name`): privacy mode redacts name keys from the stored JSONB (`name`, `givenName`, `familyName`, `givenname`, `familyname`), leaves legacy name columns unset, and upserts `"Person_meta"` (encrypt via `privacy.encrypt_name`; ON CONFLICT `person_sid` DO UPDATE ciphertext/`key_id`/`algo`/`modified`). Verify: unit test for the redaction key list + convergence-upsert against a test DB row.
- [x] 4.2 Loud failure: privacy mode without `PERSON_NAME_PUBLIC_KEY` raises a config error naming the env var; legacy mode unchanged (inert pre-cutover). Verify: unit/integration test both modes; sync failure semantics reviewed (baseline not advanced).

## 5. Vocabulary consumers switch

- [x] 5.1 `src/update/pgPiiMask.py::load_vocabulary()` dual-mode: after column drop, build vocab from decrypted `"Person_meta"` display names over a credentialed engine (999) + private key; same tokenization rules; when unavailable → verbatim mirrors + LOUD warning log (new degraded-log line). Verify: unit test (decrypted vocab source, degraded path logs warning, never writes plaintext); integration backfill sanity on test DB.
- [x] 5.2 `scripts/pii_givenvocab_mask.py`: vocab from tokenized decrypted display names (given/family split) with credentialed raw-psycopg2 connection (`set_config` next to `_open_conn`). Verify: `--dry`/unit coverage on the new vocab builder; no plaintext persistence.
- [x] 5.3 `src/search/pgResultSummarizer.py::person_names()` (+ `find_pii_violations` call path): vocabulary from decrypted `"Person_meta"` on a dedicated credentialed engine + private key, loaded cached at guard startup; on unavailability log loudly and keep the guard disabled instead of crashing. Verify: unit tests for both availability states; `pytest src/tests -m unit` for the summarizer modules stays green.
- [x] 5.4 Raw-connection scripts audit: `scripts/pii_person_mask.py` + `src/update/pgProtocolClassify.py` add the `app.access_level = 999` set_config where they query gated rows (only needed if any gated table is touched — document the audit result in the module docstring). Verify: grep audit note + smoke `--sid` run against a protocol file row.

## 6. Migration + reveal + gate scripts

- [x] 6.1 Port + adapt `scripts/person_privacy_migrate.py` (rismdl `pseudonymize_persons.py`): refuse without public key unless `--force` (irreversible warning), snapshot via `src.db.db_snapshot.create_snapshot()` before destructive steps, credentialed connection, encrypt-backfill `"Person_meta"` (`ON CONFLICT (person_sid) DO UPDATE`), JSONB redact (`data - 'name' - 'givenName' - 'familyName' - 'givenname' - 'familyname'`), drop `name/givenname/familyname`, idempotent "nothing to migrate" re-run. Verify: integration test on a disposable DB copy with legacy columns (counts + column absence + re-run no-op).
- [x] 6.2 Port `scripts/person_reveal.py` (rismdl `reveal_users.py`): credentialed 999 + private key; `--url-prefix`/`--limit`; without key prints ids only; the only plaintext-output path. Verify: unit test both key states.
- [x] 6.3 Port slimmed `scripts/person_rls_gate_verify.py`: four verdicts (no credential → 0 rows; 899 → 0; RO role → denied/0; owner+900/999 → rows) over transaction-scoped fixtures, exit 0/1 with named failures. Verify: run on a provisioned test DB → exit 0; simulate broken policy → exit 1.

## 7. Live cutover (operator-assisted runbook)

- [x] 7.1 Pre-flight: confirm `PERSON_NAME_PUBLIC_KEY=/home/agent/.ris-keys/person_names_public.pem` set for update/cron + apiServer environments; `key_id` equals the id stored in rismdl's `person_meta` (shared-pair check); private key mode 0600. Verify: command transcript recorded in the change notes.
- [x] 7.2 Apply additive provisioning to live (`ensure_person_privacy()` incl. `apply_rls()` + `REVOKE ... FROM wiski`) BEFORE cutover. Verify: `person_rls_gate_verify.py` passes pre-cutover (empty-table verdicts through the RO/credential branches).
- [x] 7.3 Cutover: snapshot (`create_snapshot()`), then `python -m scripts.person_privacy_migrate`; log migrated counts; spot-check reveal sample + gate script + masking vocabulary sanity + one `pii_masks` phase run via `updateRiski`. Verify: `"Person"` has no name columns, mirrors masked, update smoke run ok.
- [x] 7.4 Update grant recipe root `updateRiski_db.txt` + `docs/db-restore-recipe.md` with the `Person_meta` exception (REVOKE for `wiski`, default-privileges caveat after table recreation). Verify: fresh-DB recipe dry-run mentions the exception.

## 8. Documentation sync + regression

- [x] 8.1 Write `docs/dataprotection.md`: attacker model, trust matrix (import/migration/masking/API/reveal), shared-pair + cross-project rotation runbook (update BOTH projects, archive old private key while any `key_id` references it) INCLUDING the fresh-deployment fallback pair-generation commands (`openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048` + `openssl pkey -pubout`), FORCE-RLS SQL-console trap with `set_config('unknown', ...)`. Verify: doc cross-ref from README "Further reading"; the openssl block executes as written without a key present beforehand.
- [x] 8.2 Crosscheck README + module docstrings: data-model section (name-free `"Person"`, `"Person_meta"` bullet), setup/credentials section env vars (`PERSON_NAME_*`, optional `RISKI_*` untouched), pipeline phase note (`pii_masks` vocabulary source). Verify: consistency grep for stale statements ("Person name columns", old grant recipe) is clean.
- [x] 8.3 Full regression: `pytest src/tests -m unit` green; update/extend affected integration tests; note pre-existing red `test_integration_updateReport` (todo §5, unrelated). Verify: suite command output.

## Workflow follow-up

- Register follow-ups in `docs/todo.md` during implementation BEFORE archive: kg author names in `kg_statements.fields_json` (unprotected residual), `File.name`/filename title PII (`pii-filetitle-mirrors` design reference), `Location` address fields, and the now-unblocked `File.content` drop (old todo §8).
- Documentation consistency crosscheck (grep old defaults/keys/env vars) before archiving per project discipline.
- Archive the change after the project's review requirements are satisfied.
