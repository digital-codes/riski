# Database restore recipe (machine moves / replicas)

Verified against `pg_dump` 18.6 dumps of `riski_agentic` (custom format,
`-Fc`). Written after the 2026-12-02 machine move where a manual
prep + restore left one ignored `pg_restore` error
(`relation "idx_file_chunks_text_trgm" already exists`).

## Which dump to restore

| Snapshot | Time | State |
|---|---|---|
| `riski_agentic_2026-12-02_1520-pre-tagmigration.dump` | 15:20 | before legacy tag migration |
| `riski_agentic_2026-12-02.dump` | 21:59 | pre-kgmirror-retirement: `kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` and `File_tags_assoc` still in `public`, no `kg_groundings` |
| `riski_agentic_2026-12-02_2325-pre-kgmirror-retire.dump` | 23:18 | rollback anchor for `kg-tuning-import`, mirrors still in `public` |
| `riski_agentic_2026-12-02_2330-post-kgmirror-retire.dump` | 23:38 | **current state** — mirrors in `tag_retired`, `kg_groundings` in `public` |

For a 1:1 replica of this machine, restore the **post-retirement**
snapshot. Older dumps also work functionally (all riski readers fall
back public-first), but the mirror tables reappear in `public` and the
census numbers in `docs/tag_vocabulary.md` will not match the doc.

Rollback anchors live in `/mnt_ai/data/riski/snapshots/`.

## Clean restore (all-or-nothing)

All extensions the app needs ship in the dump TOC (`vector`,
`pg_trgm`, `fuzzystrmatch` — verified 2026-12-02). Do **not**
pre-create them; do **not** pre-create the `public` schema — the dump
recreates both. The `-1` flag wraps the whole restore in one
transaction: any conflict aborts everything instead of half-restoring.

```bash
# 1. fresh database, owned by the app role
sudo -u postgres dropdb --if-exists riski2
sudo -u postgres createdb -O riski riski2

# 2. single-transaction restore (all-or-nothing)
sudo -u postgres pg_restore -1 -d riski2 \
  /opt/llama/data/riski/riski_agentic_2026-12-02_2330-post-kgmirror-retire.dump

# 3. grants (adjust names to the target machine)
sudo -u postgres psql -d riski2 -c \
  "GRANT CONNECT ON DATABASE riski2 TO wiski; GRANT ALL ON SCHEMA public TO riski;"

# 3b. person-privacy exception (change: person-privacy-port) — the RLS
# gate survives the dump, but the default privileges recipe re-grants
# SELECT to wiski on restored tables; "Person_meta" must stay revoked:
sudo -u postgres psql -d riski2 -c \
  'REVOKE ALL ON public."Person_meta" FROM wiski;'
# (after any future "Person_meta" recreation the import self-heals via
# src.db.rls.apply_rls; check with scripts/person_rls_gate_verify)

# 4. planner statistics
sudo -u postgres psql -d riski2 -c "ANALYZE;"
```

Point the application at the target database (default resolution is
`<user>:<pwd>@<host>/riski_agentic` from `src.db`; override via env vars
or the instance config — `riski2` needs matching configuration).

## Verify after restore

```sql
-- retired mirrors out of public, preserved in tag_retired
SELECT table_name FROM information_schema.tables
 WHERE table_schema IN ('public','tag_retired')
   AND table_name IN ('kg_tags','kg_qualifiers','kg_doc_qualifiers','kg_groundings');
-- current state expects: public -> kg_groundings; tag_retired -> the three mirrors

-- row preservation (23 / 9 / 2455)
SELECT 'kg_tags', count(*) FROM tag_retired.kg_tags
UNION ALL SELECT 'kg_qualifiers', count(*) FROM tag_retired.kg_qualifiers
UNION ALL SELECT 'kg_doc_qualifiers', count(*) FROM tag_retired.kg_doc_qualifiers;

-- app spot checks
SELECT count(*) FROM kg_pairs;               -- 8301
SELECT count(*) FROM tag_assignments WHERE reltype = 'Tag';  -- 125155
SELECT count(*) FROM kg_ingestion_runs WHERE stage = 'migrate' AND last_status = 'ok';

ANALYZE;
```

## Diagnosing a failed / interrupted restore

`pg_restore` (without `-1`) applies statement-by-statement and
continues on errors, then reports `errors ignored on restore: N` —

- `N = 0`: clean.
- `N = 1` with `relation ... already exists` on one index: a prior
  restore attempt or an app auto-DDL run
  (`CREATE INDEX IF NOT EXISTS` in `src/pgGen.py` / `src/search/apiServer.py`)
  had already created it. The restore is otherwise complete — inspect
  the colliding object with `\d public.<index_name>` and compare its
  definition; drop and re-create it from the dump if it diverges.
- `N` large or data-related errors: do not trust the result; drop the
  database and redo with `-1`.

Decisive TOC checks against the dump itself (run before restore):

```bash
pg_restore -l <dump> | grep -i <object-name>   # every object exactly once
pg_restore -f - <dump> | grep -c <object-name> # statement count
```

## Known one-off notes (2026-12-02 machine move)

- `create schema public authorization riski;` ran twice in the paste →
  second attempt's `schema "public" already exists` is self-inflicted
  and harmless; the clean recipe needs neither step.
- `GRANT CONNECT ON DATABASE riski_agentic ...` inside a `riski2`
  session targets a *different* database name (copy residue from the
  original machine's script) — harmless, but grants belong to the
  actual target database.
- psql 19 client against PG 18.7 server is fine (server version is
  what matters for the dump).
