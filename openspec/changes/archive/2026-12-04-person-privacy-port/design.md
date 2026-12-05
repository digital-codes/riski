# Design

## Context

See proposal.md — Why. Current-state facts that shape the approach:

- **Names live in plaintext** in `"Person".name/givenname/familyname` and the raw OParl record `"Person".data` (jsonb). Exactly three code consumers read those columns: `src/update/pgPiiMask.py:214` (masking vocabulary, maintenance phase `pii_masks`), `src/search/pgResultSummarizer.py:210` (API PII-guard vocabulary, RO engine), `scripts/pii_givenvocab_mask.py:30,46` (companion masker). Import is generic: `src/pgGen.py::build_base_row` maps every observed JSON key to a column and stores the full record in `data` — there is no person-specific code path to hook yet.
- **Roles**: RW owner `riski` (schema owner; all `src/` code via `get_engine()`) and RO `wiski` (search/API reads). Grant recipe: root `updateRiski_db.txt` incl. `ALTER DEFAULT PRIVILEGES ... GRANT SELECT ON TABLES TO wiski` — so any newly created table automatically becomes readable by `wiski` unless revoked.
- **No migration framework**: schema evolves via idempotent ensure-DDL functions + additive `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` (see `db-ingest-gate`, `nemotron-import` precedents). Snapshots exist: `src/db/db_snapshot.py` (`pg_dump -Fc`), restore recipe `docs/db-restore-recipe.md`.
- **Reference implementation** (ported, not re-invented): `../rismdl` — `ris_ingest/privacy.py` (RSA-OAEP-SHA256, `key_id()` = 16-hex SHA-256 of the public key DER; env vars `PERSON_NAME_{PUBLIC,PRIVATE}_KEY[_FILE]`; helpers return `None` instead of raising), `ris_model/bootstrap.py` (RLS policies `personal_data_gate`/`access_level_gate`, thresholds 900/999, `apply_rls()` idempotent provisioning), `scripts/pseudonymize_persons.py` (encrypt-then-drop migration), `scripts/reveal_users.py` (single disclosure path), `scripts/verify_rls_gate.py`; design rationale in `../rismdl/openspec/changes/archive/2026-11-22-person-pseudonymization/design.md`.
- **Pipeline reality**: several procedures legitimately need the gated/decrypted names — import writes them, `pii_masks` builds the masking vocabulary from them, the API PII guard matches them. The whole privacy chain is: raw text → masked mirrors (needs name vocabulary) → summarizer guard (needs name vocabulary). Losing the vocabulary silently would degrade two controls at once.

## Goals / Non-Goals

**Goals:**

- Store person display names only as ciphertext; make the DB unreadable-as-names without the private key even for a full database dump (encrypt-only ingest path).
- Deny-by-default RLS on the ciphertext table with a session credential; RO role gets no privileges at all.
- Keep every existing procedure working: import (encrypt), update pipeline (decrypt for masking), API guard (decrypt for pseudonymization), one-off migration, reveal.
- Keep rismdl compatibility where names/columns/env vars cross projects: `PERSON_NAME_*` env vars, `key_id` semantics, column names `name_encrypted/algo/key_id/access`, policy names `personal_data_gate`, thresholds 900/999.

**Non-Goals:**

- No access-level gating of general content tables (rismdl's event/item/document `access` column + `access_level_gate`): riski content tables have no `access` column; that is a separate future decision.
- No rotation re-encryption script (rismdl model: rotation = archive old private key + re-ingest; `key_id` traceability).
- No PII work on `File.name`/`filename` titles, `kg_statements.fields_json` author payloads, or `Location` address fields (registered follow-ups).
- No Alembic/new migration framework; the change follows the ensure-DDL + one-off script precedent.

## Decisions

1. **Port rismdl's crypto scheme unchanged: RSA-OAEP-SHA256, application-side, asymmetric.**
   Table-level isolation + asymmetric crypto (encrypt-only ingest) beat the alternatives for the same reasons rismdl chose them: no column-level ACLs in PostgreSQL, pgcrypto not installed (and a DB-side symmetric key would weaken the encrypt-only property), Fernet rejected (symmetric — no ingest/reveal key separation). Keys ≥ 2048 bit, exponent 65537, MGF1/SHA-256; ciphertext stored as base64 bytes in BYTEA. New module `src/privacy.py` exposes the rismdl-named helpers (`ALGO`, `key_id()`, `encrypt_name()`, `decrypt_name()`, key loaders) — non-raising (`Optional`) semantics preserved. `cryptography` is already in `requirements.txt`.

   **Shared key pair**: the deployment re-uses the ALREADY-EXISTING pair at `~/.ris-keys/` (`person_names_public.pem` 2048-bit + `person_names_private.pem`, mode 0600 — provisioned for rismdl 2026-11-22). Consequences: identical `key_id` in both projects' `person_meta` tables, one reveal path/reveal key for both projects, and no new key ceremony. Rotation is therefore a CROSS-PROJECT concern (see Risks).

2. **House-style table `"Person_meta"` (adapted naming, rismdl column names).**
   riski uses quoted CamelCase tables and `sid` PKs; rismdl uses lowercase `rid/uid`. Port keeps *column* names cross-project-identical (`name_encrypted`, `algo`, `key_id`, `access`) but uses `person_sid BIGINT UNIQUE NOT NULL REFERENCES "Person"(sid) ON UPDATE CASCADE ON DELETE CASCADE` and riski bookkeeping columns (`sid` bigserial, `created`, `modified`). No `uid_counter` port (riski has no uid contract). Excluded alternative: encrypting in place in existing `"Person"` columns — rejected (same table = same ACL surface; `"Person".data` JSONB would still carry the name).

3. **RLS on `"Person_meta"` only; deny-by-default; RO role revoked.**
   `ENABLE` + `FORCE ROW LEVEL SECURITY`, policy `personal_data_gate` with the regex guard (`current_setting('app.access_level', true) ~ '^[0-9]+$'` before the `::int` cast — Postgres does not guarantee short-circuit; unset stays an unset string, so the cast must never run) against `PERSONAL_ACCESS_THRESHOLD = 900`. `REVOKE ALL ... FROM wiski` — **and keep re-revoking**: idempotent `apply_rls()` (in new `src/db/rls.py`) is re-run on every import (rismdl's `--init-db` self-healing pattern) because the `ALTER DEFAULT PRIVILEGES ... GRANT SELECT ... TO wiski` recipe would auto-grant `SELECT` to any future-recreated table. `999` is the maintenance credential constant. Not ported: `access_level_gate` content policies (Non-Goal).

4. **Credential stamping lives in the DB access layer, never in the DSN.**
   `get_engine(url=None, readonly=False, access_level=None)` and `db_connection(..., access_level=None)` gain the option; a python-side `sqlalchemy.event.listen(engine, "connect", ...)` hook issues `SELECT set_config('app.access_level', %s, false)` on every fresh pooled connection (rismdl's `make_session_factory` pattern — pool-recycling-proof). Rationale: issuance stays external, credentials never leak through logged URLs, and every script keeps going through `src/db/__init__.py` except the three raw-psycopg2 scripts (`pii_person_mask`, `pii_givenvocab_mask`, `pgProtocolClassify`) which add one explicit `set_config` call next to their existing `_open_conn()`.

5. **Trust matrix: private key on update pipeline + API server; import is encrypt-only.**
   | procedure | key needed | credential needed | plaintext handling |
   |---|---|---|---|
   | import (`pgGen`) | public | — (unaffected tables) | encrypts; never emits names |
   | migration | public | 999 | encrypts, then drops source |
   | `pii_masks` phase (+ `pii_givenvocab_mask`, `pgProtocolClassify` conn) | private | 999 | in-memory vocab only |
   | apiServer guard | private | 999 (separate credentialed engine) | in-memory cached vocab at startup |
   | `person_reveal.py` | private | 999 | the only path that INPUTS names to output |
   Rationale: riski's guard/masking chain cannot function without the names, so rismdl's stricter "no key on the app process" is unachievable here; accepted because the API process already holds all LLM/DB secrets (`src/private.py`) and decrypted values are in-memory-only (spec-enforced). Alternative considered — keyless API with precomputed matchable vocabulary — impossible: RSA encryption is randomized; a stored plaintext vocabulary would recreate the leak.

6. **Migration = dual-mode feature detection instead of a big-bang deploy.**
   Post-migration code paths detect mode by information_schema (has `"Person".name`?): legacy mode = old behavior (also keeps pre-deploy deploys inert); privacy mode = redact + encrypt + name-free. Consumers auto-switch the same way (`pgPiiMask.load_vocabulary`, `pii_givenvocab_mask`). Consequence: code lands safely before the one-off migration, and cutover is a single scripted step. rismdl used the same detection in `pseudonymize_persons.py` (column presence check).

7. **Import fails loudly without a key after cutover (differs from rismdl's silent drop).**
   rismdl logs DEBUG and drops the name. Rejected here: riski's masking vocabulary and guard vocabulary would silently empty, degrading two privacy controls without any visible failure. Privacy-mode pgGen raises a config error on the first name-bearing person without a key (import phase fails → sync baseline not advanced, per the existing sync failure semantics).

8. **Migration script port with riski additions**: `scripts/person_privacy_migrate.py` — refuse without public key unless `--force` (drop-without-encryption, irreversible); snapshot via `src/db/db_snapshot.create_snapshot()` before any destructive step; credentialed connection (FORCE RLS binds the owner); in-memory `decrypt` not needed (names read pre-drop in legacy mode); `"Person".data` redaction = `data - 'name' - 'givenName' - 'familyName' - 'givenname' - 'familyname'` (jsonb `-` operators, covers camelCase OParl + snake variants); `INSERT ... ON CONFLICT (person_sid) DO UPDATE` for convergence; then `ALTER TABLE "Person" DROP COLUMN IF EXISTS name/givenname/familyname`; idempotent re-run detection by column absence.

9. **New files**: `src/privacy.py`, `src/db/rls.py` (thresholds, policies, `apply_rls()`, credential helpers), `scripts/person_privacy_migrate.py`, `scripts/person_reveal.py`, `scripts/person_rls_gate_verify.py` (fixture-free live verdicts, exit 0/1). Docs: `docs/dataprotection.md` (attacker model, key runbook incl. openssl pair generation, rotation, FORCE-RLS SQL-console trap, trust matrix).

10. **Keep `affix`/`formofaddress`/`gender`.** The existing `pii-text-masking` spec declares them non-identifying and never-read; dropping them would expand migration scope without spec backing. The `data` JSONB keeps `gender` etc. for the same reason (only name keys are redacted).

## Risks / Trade-offs

- **[FORCE RLS turns `"Person_meta"` into an invisible table for every non-credentialed session, silently]** → all tooling routes through the `access_level` engine option; `docs/dataprotection.md` documents the SQL-console trap from rismdl; the gate-verification script makes misconfig loud; policy is self-healed on every import.
- **[Missing key degrades the privacy chain]** → loud import failure post-cutover (config error), loud warnings in masking and API guard paths; pre-migration legacy mode keeps names readable, so nothing degrades silently before cutover.
- **[`ALTER DEFAULT PRIVILEGES` re-grants `SELECT` to `wiski` on any future table creation]** → `apply_rls()` idempotent REVOKE re-run on each import; migration recipe `updateRiski_db.txt` updated to note the exception.
- **[Rotation must be coordinated across both projects (shared pair)]** → same `key_id` in both `person_meta` tables makes drift visible; rotation runbook (docs/dataprotection.md) mandates: generate new pair → update `PERSON_NAME_PUBLIC_KEY` in BOTH projects (`riski` + `rismdl` `.env`/env) → re-ingest/re-migrate → archive old private key while any row still references its `key_id`; per-row `key_id` traceability accommodates a transition period with mixed ids.
- **[Lost private key = names unrecoverable]** → same accepted model as rismdl (GDPR-friendly: deletion); runbook mandates archiving every private key still referenced by an existing `key_id` before rotation.
- **[Snapshot size/time for the pre-migration dump]** → existing snapshot phase tooling; migration runbook sizes the dump first; rollback = `docs/db-restore-recipe.md` procedure.
- **[Residual name copies outside scope (kg `fields_json`, `File.name`, filenames, `Membership.data`)]** → consciously deferred; recorded as residuals in `docs/dataprotection.md` and `docs/todo.md` follow-ups; `Membership.data` monitored during migration cutover (org-side records).
- **[RSA-2048 + per-name encryption cost]** → negligible at import scale (few hundred persons per run); BSI TR-02102-1 conformant.

## Migration Plan

1. **Verify keys (operator)**: the existing `~/.ris-keys/person_names_public.pem` / `person_names_private.pem` pair (rismdl, 2026-11-22, 2048 bit) is re-used — confirm private key mode 0600 and set `PERSON_NAME_PUBLIC_KEY=/home/agent/.ris-keys/person_names_public.pem` in the cron/update + API process environments (same loading paths as rismdl). **If no pair exists (fresh deployment) or a refresh is needed**, generate one — commands are documented in the `docs/dataprotection.md` runbook:
   ```bash
   openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 \
       -out ~/.ris-keys/person_names_private.pem
   openssl pkey -in ~/.ris-keys/person_names_private.pem -pubout \
       -out ~/.ris-keys/person_names_public.pem
   ```
   (rotation additionally archives the old private key while any `key_id` still references it, and updates BOTH projects that share the pair).
2. **Land code (inert)**: privacy module, RLS module, `get_engine(access_level=...)`, scripts; no behavior change until cutover (dual-mode detection, Decision 6).
3. **Additive provisioning**: create `"Person_meta"` (ensure-DDL), run `apply_rls()` (+ REVOKE for `wiski`), `docs/riski_ddl.sql` refresh afterwards.
4. **Cutover (one-off)**: `python -m scripts.person_privacy_migrate` → snapshot → encrypt-backfill all `"Person".name` values → JSONB redact → drop three columns; verify with `scripts/person_reveal.py` sample + `scripts/person_rls_gate_verify.py` + masking-vocabulary sanity run.
5. **Post-cutover**: `pgGen` (privacy mode: redact + encrypt, loud fail) and vocabulary consumers switch automatically by feature detection; update `updateRiski_db.txt` grant recipe; README data-model/setup sections; register `person-privacy` wiring in cron and apiServer env.
6. **Rollback**: restore the pre-migration snapshot (recipe) — code stays, legacy mode resumes; no plaintext was discarded before the snapshot.

## Open Questions

- None blocking. Deferred (non-spec): dropping `gender`/`affix`/`formofaddress` at a later date if the project decides to shrink to rismdl's minimal person model; scoping `access_level_gate` to content tables; kg-author / file-title PII follow-ups (registered in `docs/todo.md` during implementation).
