#!/usr/bin/env python3
"""One-off migration: encrypt existing plaintext person names into
``"Person_meta"`` (capability person-privacy; port of rismdl's
``scripts/pseudonymize_persons.py``, adapted to the riski data model).

Ordered encrypt-then-drop (migration-before-column-drop):

  0. refuse to run without ``PERSON_NAME_PUBLIC_KEY`` unless ``--force``
     (forced mode drops the names WITHOUT encryption — irreversible;
     SDS application class 1, anonymisation as deletion),
  1. snapshot the database first (``src.db.db_snapshot.create_snapshot``)
     unless ``--no-snapshot`` (disposable scratch databases only),
  2. read the display names (``name``, falling back to the composition
     ``givenname familyname``) on a CREDENTIALED engine (FORCE RLS binds
     the owner too),
  3. encrypt them into ``"Person_meta"`` via
     ``ON CONFLICT ("person_sid") DO UPDATE`` (plaintext exists strictly
     in memory during the run),
  4. redact the name-bearing keys from the stored ``"Person".data`` jsonb,
  5. drop the legacy plaintext columns ``name``/``givenname``/``familyname``.

Idempotent: once the columns are dropped, re-runs report "nothing to
migrate" and exit 0. All steps run inside one credential-stamped engine
so pool recycling cannot silently drop the grant.

Usage:
    .venv/bin/python -m scripts.person_privacy_migrate [--force]
        [--schema public] [--no-snapshot] [--dry-run] [--limit N]
"""

import argparse
import os
import sys

# Dual-mode import support (same pattern as src/update/pgPiiMask.py)
try:
    import _bootstrap  # noqa: F401  (script mode: repo root on sys.path)
except ImportError:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from src import privacy  # noqa: E402
from src.db import get_engine, get_logger  # noqa: E402
from src.db.rls import (  # noqa: E402
    MAINTENANCE_ACCESS_LEVEL,
    ensure_person_privacy,
)

log = get_logger("person_privacy_migrate")

#: legacy plaintext columns removed by this migration
LEGACY_COLUMNS = ("name", "givenname", "familyname")


def _q(schema: str, table: str) -> str:
    return f'"{table}"' if schema in ("public", "") else f'{schema}."{table}"'


def _legacy_columns_present(conn, schema: str) -> set[str]:
    rows = conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = :s AND table_name = 'Person'"),
        {"s": schema}).scalars().all()
    return {c for c in rows if c in LEGACY_COLUMNS}


def _snapshot(engine_unused, args) -> str | None:
    if args.no_snapshot or args.dry_run:
        return None
    from src.db import DB_NAME
    from src.db.db_snapshot import create_snapshot
    # config-anchored snapshot dir (todo 25/26 single-source): the
    # instance.yaml `update.snapshot_dir` (env RISKI_SNAPSHOT_DIR wins)
    # — NOT the hardcoded Karlsruhe default, which never existed on
    # second deployment hosts
    from src.instanceConfig import setting as _pp_setting
    snapshot_dir = _pp_setting("update", "snapshot_dir",
                               env="RISKI_SNAPSHOT_DIR")
    if snapshot_dir:
        path = create_snapshot(target_dir=snapshot_dir)
    else:
        path = create_snapshot()
    return str(path)


def _redact_sql(schema: str) -> str:
    keys = " ".join(f"- '{k}'" for k in privacy.PERSON_NAME_JSON_KEYS)
    return (f'UPDATE {_q(schema, "Person")} SET '
            f'data = data {keys} '
            f"WHERE data ? 'name' OR data ? 'givenName' OR data ? 'familyName' "
            f"OR data ? 'givenname' OR data ? 'familyname'")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="person_privacy_migrate",
        description="Migrate plaintext person names into encrypted "
                    '"Person_meta" (encrypt-then-drop).')
    parser.add_argument("--force", action="store_true",
                        help="proceed without a configured public key "
                             "(names are dropped WITHOUT encryption, "
                             "irreversible)")
    parser.add_argument("--schema", default="public",
                        help='schema of the OParl tables (default "public"; '
                             "a scratch schema is used by tests)")
    parser.add_argument("--no-snapshot", action="store_true",
                        help="skip the pre-migration database snapshot "
                             "(disposable databases only)")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would be migrated without "
                             "writing anything (no snapshot taken)")
    parser.add_argument("--limit", type=int, default=None,
                        help="migrate at most N persons (testing)")
    args = parser.parse_args(argv)

    # from src.db.rls import MAINTENANCE_ACCESS_LEVEL already at module top
    engine = get_engine(access_level=MAINTENANCE_ACCESS_LEVEL)
    env = dict(os.environ)
    with engine.connect() as conn:
        present = _legacy_columns_present(conn, args.schema)
    if not present:
        print('"Person" plaintext name columns already dropped: '
              "nothing to migrate")
        return 0
    still_there = tuple(c for c in LEGACY_COLUMNS if c in present)

    # the ciphertext table must exist before the first encrypted insert
    ensure_person_privacy(engine, args.schema)

    if not privacy.public_key_available(env):
        if not args.force:
            print(
                "No PERSON_NAME_PUBLIC_KEY configured. Refusing: without a "
                "key the names cannot be encrypted and would be lost. Set "
                "the key (PEM public key file path, file:// path or inline "
                "PEM — the shared pair lives at "
                "~/.ris-keys/person_names_public.pem) or pass --force to "
                "deliberately drop the names WITHOUT encryption "
                "(irreversible, anonymisation as deletion).",
                file=sys.stderr)
            return 2
        print("WARNING: --force: names will be dropped WITHOUT encryption "
              "(irreversible).", file=sys.stderr)

    snapshot_path = _snapshot(engine, args)
    if snapshot_path:
        print(f"pre-migration snapshot: {snapshot_path}")
    if args.dry_run:
        with engine.connect() as conn:
            n = conn.execute(text(
                f'SELECT count(*) FROM {_q(args.schema, "Person")} '
                f'WHERE name IS NOT NULL '
                f"OR COALESCE(givenname, '') <> '' "
                f"OR COALESCE(familyname, '') <> ''")).scalar()
        print(f"DRY RUN: {n} person row(s) would be encrypted into "
              f'"Person_meta", JSONB redacted, columns {still_there} dropped')
        return 0

    migrated = skipped = 0
    with engine.begin() as conn:
        rows = conn.execute(text(
            f'SELECT sid, name, givenname, familyname '
            f'FROM {_q(args.schema, "Person")} '
            f'WHERE name IS NOT NULL OR givenname IS NOT NULL '
            f'OR familyname IS NOT NULL' +
            (f" LIMIT {int(args.limit)}" if args.limit else ""))).all()
        total = len(rows)
        print(f"migrating {total} person name(s) into Person_meta "
              f"(personal gate: credential {MAINTENANCE_ACCESS_LEVEL})")
        for sid, name, given, fam in rows:
            display = (name or "").strip() or \
                " ".join(p for p in ((given or "").strip(),
                                     (fam or "").strip()) if p)
            if not display:
                skipped += 1
                continue
            result = None if args.force else privacy.encrypt_name(display, env)
            if result is None:
                # only reachable if the key vanished mid-run (the refusals
                # above guard --force and no-key states)
                skipped += 1
                continue
            encrypted, kid = result
            conn.execute(text(
                f'INSERT INTO {_q(args.schema, "Person_meta")} '
                f'("person_sid", name_encrypted, algo, key_id, access, '
                f'modified) VALUES (:pid, :enc, :algo, :kid, 1, now()) '
                f'ON CONFLICT ("person_sid") DO UPDATE SET '
                f'name_encrypted = EXCLUDED.name_encrypted, '
                f'algo = EXCLUDED.algo, key_id = EXCLUDED.key_id, '
                f'modified = now()'),
                {"pid": sid, "enc": encrypted, "algo": privacy.ALGO,
                 "kid": kid})
            migrated += 1
            if migrated % 200 == 0:
                print(f"  ... {migrated}/{total}")
        # redact name keys from the stored raw records
        redacted = conn.execute(text(_redact_sql(args.schema)))
        print(f"redacted name keys from {redacted.rowcount} Person.data "
              f"record(s)")
        for col in LEGACY_COLUMNS:   # ordered drop (all three migrated)
            conn.execute(text(
                f'ALTER TABLE {_q(args.schema, "Person")} '
                f'DROP COLUMN IF EXISTS "{col}"'))
        print(f"legacy plaintext columns dropped: {', '.join(LEGACY_COLUMNS)}")
    print(f"done: {migrated} encrypted, {skipped} skipped (no display name)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
