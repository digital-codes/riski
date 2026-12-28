# Data protection — person-privacy (capability: person-privacy)

Status: implemented via `openspec/changes/person-privacy-port/` (port of the
sibling project's `../rismdl` change `2026-11-22-person-pseudonymization`).

THIS PROJECT's program-level foundation for GDPR-conformant handling of
person information: person display names are stored ONLY as
RSA-OAEP-SHA256 ciphertext in a dedicated `"Person_meta"` table behind a
deny-by-default row-level-security gate. The masked text mirrors
(`File_chunks.text_pii`, `File.teaser_pii` — see `docs/ai-transparency.md`)
continue to operate as the document-text control; this capability protects
the structured person identity itself.

## Attacker model

| attacker / leak path | protection |
|---|---|
| full database dump exfiltrated (e.g. stolen backup, RO credentials leaked) | names are ciphertext; without the private key nothing name-bearing is recoverable (`docs/riski_ddl.sql` has no name columns after cutover) |
| read-only role (`wiski`) compromised | `REVOKE ALL` on `"Person_meta"` — the role cannot even see ciphertext; RLS is defense in depth |
| application/LLM payload echo (summaries) | unchanged: masked mirrors + pre/post-generation pseudonym guard (capability `result-summarizer`) |
| queryable plaintext columns | none exist post-cutover (`"Person".name/givenname/familyname` dropped; `data` JSONB name keys redacted at ingest and migration) |
| private key file stolen | the private key alone reveals ciphertexts — treat `~/.ris-keys/person_names_private.pem` (mode 0600) like the highest-value secret of the deployment |

Not covered (documented residuals, registered as follow-ups): `File.name`/
filename title strings — **DROPPED by decision 2026-12-28** (verbatim
public OParl metadata the city publishes itself; exposure unit clearly
referenced via oparlKey + download URL; no model-generated names — change
`pii-filetitle-mirrors` archived unimplemented:
`openspec/changes/archive/2026-12-28-pii-filetitle-mirrors/`); kg
statement/grounding fields (`action_actor`/`actor`/`topic`/`impact`) carry
person names as verbatim quotes of publicly printed authorship lines,
LLM-extracted and provenance-anchored; `Location` address fields
(street/house number).

### Exposure audit — person-name occurrences outside the boundary

Quantifies exactly where the decrypted display-name vocabulary appears in
stores that feed public/LLM surfaces; re-run before every data-protection
review. Reproduce with:

```bash
PERSON_NAME_PRIVATE_KEY=~/.ris-keys/person_names_private.pem \
    python scripts/audit_pii_surfaces.py
```

The JSON artifact (`tmp/pii_redact/audit_kg_fields.json`, PII-internal,
local-only — never git/public) carries the matched name strings; stdout
prints totals only.

**Baseline 2026-12-28** (vocabulary: 720 decrypted display names, incl.
organizational entries like `CDU-Fraktion`):

| store | rows scanned | rows with hits | total matches | distinct names |
|---|---|---|---|---|
| `kg_statements.fields_json` | 23,843 | 1,002 | 1,590 | 218 |
| `kg_groundings.facts_json` | 8,341 | 498 | 791 | 218 |

Classification of the matches (sample inspection, same day): kg
statement/grounding fields quote the publicly printed authorship lines of
the source documents (e.g. "Stadträtin Rita Fromm (FDP)" as
`action_actor`/`actor` values) plus organizational labels; each field is
provenance-anchored via `source_refs` and served attached to its pair
documents. Title columns (`File.name`/`AgendaItem.name`/...) are verbatim
OParl metadata (see the dropped-change decision above); the masked text
surfaces consume no person names by construction.

## Trust matrix — who needs which key/credential

The whole masking chain is: raw text → masked mirrors (needs the name
vocabulary) → summarizer guard (needs the name vocabulary). Procedures
therefore need access to the ACCESS-CONTROLLED and UNENCRYPTED (decrypted)
names legitimately:

| procedure | key needed | session credential | plaintext handling |
|---|---|---|---|
| import (`src/pgGen.py`, privacy mode) | `PERSON_NAME_PUBLIC_KEY` | 999 (credentialed maintenance engine — required: FORCE RLS blocks owner writes without it) | encrypts names into `"Person_meta"`; **fails loudly** without a key post-cutover |
| migration (`scripts/person_privacy_migrate.py`) | public | 999 (auto via credentialed engine) | encrypts, then drops the source columns |
| update pipeline `pii_masks` phase (`src/update/pgPiiMask.py`) | `PERSON_NAME_PRIVATE_KEY` | 999 (connection-stamped by `src.db.rls.person_display_names`) | in-memory vocabulary only |
| write-time mirror producers (`pgChunks`/`pgTeasers` via `safe_vocabulary`) | private (via the same loader) | 999 (same conn stamp) | in-memory only |
| **public website API** (serving process, `wiski` RO) | **none — by design** | none | **mirrors-only guard mode**: the RO role cannot reach `"Person_meta"` (deny-by-default gate) and `"Person"` carries no name columns; prompts are built from the public-readable masked mirrors (`File.text_pii` / `File.teaser_pii`), which contain no names. Pre/post-generation person-name matching is disabled on such processes (INFO in the log — supported configuration, not an error) |
| **internal / bookkeeping API** (process with keys) | `PERSON_NAME_PRIVATE_KEY` (+ public for later imports) | 999 (credentialed engine, automatic) | full guard: in-memory cached vocabulary for context scrubbing + output redaction |
| `scripts/pii_givenvocab_mask.py` | private | 999 (`set_config` next to `_open_conn`) | in-memory only |
| `scripts/person_reveal.py` | PRIVATE (optional) | `--access-level` (default 999) | **the only path that outputs plaintext names** |

### Distinguishing the use cases (public website vs bookkeeping)

There are exactly two authoritative switches, and the DB enforces the
boundary regardless of how the API is deployed:

1. **Per process — the environment.** A public-website API process needs
   NO keys (`mirrors-only guard mode`; the default in
   `riski-api.supervisor.conf`). An internal/bookkeeping process that
   wants in-memory person-name matching adds
   `PERSON_NAME_PRIVATE_KEY` (+ `PERSON_NAME_PUBLIC_KEY` for later
   imports) — key presence is the guarded-mode switch.
2. **Per connection — the credential.** Anything that must read
   access-controlled rows (today: `"Person_meta"`; future bookkeeping
   data can reuse the mechanism) creates its engine with
   `access_level=999` (`src.db.get_engine` / `db_connection`) — per call,
   never process-global, never part of the DSN.

The database is the enforcement layer either way: a level-0 / `wiski`
session cannot access person names (the ciphertext table is privilege- and
RLS-denied), so public serving is safe with zero key material on the
host. What the public path loses is only the OUTPUT-side name matcher
(it cannot detect hallucinated names it never saw); the hallucination
residual for keyless processes is documented in `docs/ai-transparency.md`
(`§6 Risikoregister` — add-on entry during this change).

The trust boundary: the update pipeline and the API server process count as
reveal-trusted (they decrypt in memory). rismdl is stricter (no private key
on the app process) — impossible here because the masking/guard chain
legitimately needs the names; the compensating control is the
in-memory-only rule (no table write, no log, no report ever receives a
decrypted name) plus the fact that the API process already holds all DB/LLM
secrets (`src/private.py`).

## Keys

### The shared pair (current deployment)

Both projects (riski and `../rismdl`) share ONE key pair — identical
`key_id` values, one reveal path:

- public (non-secret): `~/.ris-keys/person_names_public.pem`
- private (secret, mode 0600): `~/.ris-keys/person_names_private.pem`

Environment contract (paths, `file://` paths and inline PEM all accepted;
`_FILE` aliases work):

```
PERSON_NAME_PUBLIC_KEY=/home/agent/.ris-keys/person_names_public.pem      # ingest (import)
PERSON_NAME_PRIVATE_KEY=/home/agent/.ris-keys/person_names_private.pem    # reveal/masking/guard
```

Cron (update pipeline), the API server and the one-off migration need these
variables in their environments; mask scripts decrypt, import encrypts.

### Generating a pair — when none exists or one must be refreshed

```bash
mkdir -p ~/.ris-keys && chmod 700 ~/.ris-keys
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 \
    -out ~/.ris-keys/person_names_private.pem
openssl pkey -in ~/.ris-keys/person_names_private.pem -pubout \
    -out ~/.ris-keys/person_names_public.pem
chmod 600 ~/.ris-keys/person_names_private.pem
```

(RSA ≥ 2048, exponent 65537 — BSI TR-02102-1 conformant. The name-crypto
helpers refuse anything smaller/other via `cryptography`'s loaders.)

### Rotation (cross-project concern!)

The pair is shared by riski AND rismdl — a rotation must update BOTH:

1. generate the new pair (commands above) into fresh files,
2. archive the OLD private key (still referenced by existing `key_id`
   values) — **never delete it while any row still uses its `key_id`**,
3. switch `PERSON_NAME_PUBLIC_KEY`/`PERSON_NAME_PRIVATE_KEY` in BOTH
   projects' environments,
4. re-import / re-encrypt: touched persons get rows with the new `key_id`
   (untouched rows keep the old one — per-row traceability by design);
   a migration script re-run against a post-cutover DB reports nothing to
   migrate, rotation re-encryption happens through re-ingest,
5. until the old key is fully archived, decryption attempts against
   old-`key_id` rows fail softly (`db.rls` logs "not decryptable" counts —
   that is the signal to double-check step 2).

## Operating runbook

### Provisioning the gate

```bash
.venv/bin/python -c "from src.db.rls import ensure_person_privacy, get_logger; ensure_person_privacy()"
.venv/bin/python -m scripts.person_rls_gate_verify    # exit 0 = gate intact
```

`ensure_person_privacy` is IDEMPOTENT and re-runs on every import
(`src/pgGen.py`): it re-heals the `REVOKE ALL ... FROM wiski` because the
standard grant recipe (root `updateRiski_db.txt`:
`ALTER DEFAULT PRIVILEGES ... GRANT SELECT ON TABLES TO wiski`) would
auto-grant SELECT on every newly created table.

### The SQL-console trap (FORCE RLS)

`FORCE ROW LEVEL SECURITY` subjects the OWNER to the policy too. In psql a
session without the credential SILENTLY reads `"Person_meta"` as zero rows —
this is the documented fail-closed behavior, not a bug:

```sql
SELECT set_config('app.access_level', '999', false);   -- text literal!
SELECT count(*) FROM "Person_meta";                    -- now rows are visible
```

The credential must be a TEXT literal: `set_config(unknown, integer,
boolean)` fails with "function does not exist". Unset/empty/non-numeric →
zero rows (the policy regex-guards before the `::int` cast because
PostgreSQL does not guarantee short-circuit evaluation). Maintenance
credentials: `999` (all tooling). Threshold: `900`
(`PERSONAL_ACCESS_THRESHOLD`).

### Migration (one-off, ordered encrypt-then-drop)

```bash
# preview
.venv/bin/python -m scripts.person_privacy_migrate --dry-run
# run (takes a pg_dump snapshot into RISKI_SNAPSHOT_DIR first)
.venv/bin/python -m scripts.person_privacy_migrate
# verify
.venv/bin/python -m scripts.person_rls_gate_verify
.venv/bin/python -m scripts.person_reveal --limit 5 \
    --private-key-file ~/.ris-keys/person_names_private.pem
```

`--force` (NO public key set) drops the names WITHOUT encryption —
irreversible ("anonymisation as deletion", SDS application class 1).
Rollback: restore the pre-migration snapshot (recipe:
`docs/db-restore-recipe.md`) — code stays, legacy mode resumes.

### Compatibility notes

- Ciphertexts are cross-project decryptable: the wire format
  (base64 bytes of RSA-OAEP-SHA256 ciphertext, algorithm label
  `RSA-OAEP-SHA256`, 16-hex `key_id`) matches rismdl's `person_meta`
  exactly; only the table/identifier naming is house-style
  (`"Person_meta"`, `person_sid` instead of `person_meta`, `person_id`).
- `docs/ai-transparency.md` remains the doc for the document-text PII
  control (masked mirrors); this file covers the structured identity.
