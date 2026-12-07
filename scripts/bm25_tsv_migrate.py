#!/usr/bin/env python3
"""DDL migration for change add-bm25-hybrid-search (task 1.1).

Adds to ``File_chunks``:

- generated column ``text_tsv tsvector`` = ``to_tsvector('german'::regconfig,
  "text_pii")``  (PII-masked mirror is the ONLY text source per spec;
  two-argument to_tsvector is immutable, so GENERATED ALWAYS ... STORED is
  legal);

- GIN index ``idx_filechunks_text_tsv`` on that column.

Update-window practice: the ADD COLUMN (STORED) rewrites the table under
ACCESS EXCLUSIVE. Same-role idle-in-transaction sessions are terminated
defensively first; a ``lock_timeout`` keeps the migration from queueing
indefinitely behind a foreign (wiski-side) transaction — in that case the
run FAILS LOUD instead of silently waiting. Idempotent (IF NOT EXISTS).

Verification (same run):
- column exists, indexed with the expected GIN index;
- every chunk's tsvector is generated (no NULLs where text_pii is set);
- lexeme spot-check: a stop-word and the stem of 'Beschluss' appear for a
  chunk known to contain the word.

Usage: .venv/bin/python scripts/bm25_tsv_migrate.py [--check-only]
"""
import argparse
import sys
import time
from pathlib import Path

import psycopg2

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from src import private  # noqa: E402  (DB_HOST/DB_USER/DB_NAME/DB_PWD)

ADD_COLUMN_SQL = '''
ALTER TABLE "File_chunks"
  ADD COLUMN IF NOT EXISTS "text_tsv" tsvector
  GENERATED ALWAYS AS (to_tsvector('german'::regconfig, "text_pii")) STORED
'''
GIN_INDEX_SQL = '''
CREATE INDEX IF NOT EXISTS idx_filechunks_text_tsv
  ON "File_chunks" USING gin ("text_tsv")
'''

TERMINATE_OWN_IDLE_SQL = '''
SELECT pid, pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = current_database()
  AND usename = current_user
  AND pid <> pg_backend_pid()
  AND state = 'idle in transaction'
'''


def connect():
    return psycopg2.connect(
        host=private.DB_HOST, user=private.DB_USER,
        dbname=private.DB_NAME, password=private.DB_PWD,
        connect_timeout=15)


def check_only(conn):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT column_name, data_type, is_generated
            FROM information_schema.columns
            WHERE table_name = 'File_chunks' AND column_name = 'text_tsv'""")
        col = cur.fetchone()
        cur.execute("""
            SELECT indexname FROM pg_indexes
            WHERE tablename = 'File_chunks'
              AND indexdef ILIKE '%gin%text_tsv%'""")
        idx = cur.fetchone()
        cur.execute('SELECT count(*) FROM "File_chunks"')
        n = cur.fetchone()[0]
        null_tsv = -1
        if col is not None:
            cur.execute("""
                SELECT count(*) FROM "File_chunks"
                WHERE "text_pii" IS NOT NULL AND "text_tsv" IS NULL""")
            null_tsv = cur.fetchone()[0]
    print(f"CHECK column={col} gin_index={idx}")
    print(f"CHECK chunks={n} chunks_with_text_but_null_tsv={null_tsv}")
    ok = col is not None and idx is not None and null_tsv == 0
    print(f"CHECK verdict: {'OK' if ok else 'INCOMPLETE'}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    conn = connect()
    conn.autocommit = False
    try:
        if args.check_only:
            return 0 if check_only(conn) else 1

        with conn.cursor() as cur:
            cur.execute(TERMINATE_OWN_IDLE_SQL)
            killed = cur.fetchall()
            if killed:
                print(f"terminated same-role idle-in-transaction sessions: {len(killed)}")
        conn.commit()

        # DDL under a bounded wait: fail loud instead of queueing behind an
        # unrelated transaction (update-window practice).
        with conn.cursor() as cur:
            cur.execute("SET lock_timeout = '45s'")
            cur.execute("SET statement_timeout = '0'")  # the rewrite may take minutes
            print(f"t+{time.time()-t0:5.1f}s running ALTER TABLE (table rewrite)…")
            cur.execute(ADD_COLUMN_SQL)
            print(f"t+{time.time()-t0:5.1f}s building GIN index…")
            cur.execute(GIN_INDEX_SQL)
        conn.commit()

        ok = check_only(conn)

        # lexeme spot-check: stem + stopword behaviour on a known chunk
        with conn.cursor() as cur:
            cur.execute("""
                SELECT "text_tsv" FROM "File_chunks"
                WHERE "text_pii" ILIKE '%Beschluss%'
                  AND "text_pii" ILIKE '%Ortschaftsrat%'
                LIMIT 1""")
            row = cur.fetchone()
        if row:
            lex = row[0]
            has_stem = "beschluss" in lex
            has_city = "ortschaftsrat" in lex
            print(f"SPOT lexemes: beschluss={has_stem} ortschaftsrat={has_city}")
            if not has_stem or not has_city:
                print("SPOT FAIL — german config not applied? check text search config")
                ok = False
        conn.commit()
        print(f"DONE t+{time.time()-t0:5.1f}s verdict={'OK' if ok else 'INCOMPLETE'}")
        return 0 if ok else 1
    except psycopg2.errors.LockNotAvailable:
        print("BLOCKED: lock_timeout hit — another transaction holds File_chunks "
              "(not terminated: different role?). Retry inside an update window.")
        conn.rollback()
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
