#!/usr/bin/env python3
"""Reveal person names — the single gated disclosure path of the
person-privacy capability (port of rismdl ``scripts/reveal_users.py``).

Person names are stored encrypted in ``"Person_meta"`` (RSA-OAEP-SHA256,
public key via ``PERSON_NAME_PUBLIC_KEY``); this script is the ONLY code
path that produces a plaintext name from the database:

- it carries the personal-data RLS credential (``--access-level``,
  default 999 = the maintenance credential; anything below
  ``PERSONAL_ACCESS_THRESHOLD`` 900 sees zero meta rows),
- with ``--private-key-file`` (or ``PERSON_NAME_PRIVATE_KEY``) it
  additionally decrypts and prints the names,
- without the key it lists identifiers only (sid, oparlId, web).

Examples:

    .venv/bin/python -m scripts.person_reveal --oparl-prefix https:// \
        --private-key-file ~/.ris-keys/person_names_private.pem
"""

import argparse
import os
import sys

try:
    import _bootstrap  # noqa: F401  (script mode: repo root on sys.path)
except ImportError:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import privacy  # noqa: E402
from src.db import get_engine, get_logger  # noqa: E402
from src.db.rls import MAINTENANCE_ACCESS_LEVEL, PERSONAL_ACCESS_THRESHOLD  # noqa: E402

log = get_logger("person_reveal")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="person_reveal",
        description="Reveal person identities (ids only, plaintext names "
                    "only with the private key).")
    parser.add_argument("--private-key-file",
                        default=os.environ.get("PERSON_NAME_PRIVATE_KEY", ""),
                        help="PEM private key to decrypt the names (default "
                             "env PERSON_NAME_PRIVATE_KEY)")
    parser.add_argument("--access-level", type=int,
                        default=MAINTENANCE_ACCESS_LEVEL,
                        help="app.access_level credential (default 999, the "
                             "maintenance credential; <900 sees nothing)")
    parser.add_argument("--oparl-prefix", default="",
                        help="filter persons by oparlId prefix")
    parser.add_argument("--limit", type=int, default=0,
                        help="limit rows (0 = no limit)")
    parser.add_argument("--include-deleted", action="store_true",
                        help="also list rows flagged deleted")
    parser.add_argument("--schema", default="public",
                        help='schema of the OParl tables (default "public")')
    args = parser.parse_args(argv)

    qp = lambda t: f'"{t}"' if args.schema in ("public", "") \
        else f'{args.schema}."{t}"'
    engine = get_engine(access_level=args.access_level)
    sql = (f'SELECT p.sid, p."oparlId", p.web, m.name_encrypted '
           f'FROM {qp("Person")} p LEFT JOIN {qp("Person_meta")} m '
           f'ON m."person_sid" = p.sid')
    cond, params = [], {}
    if args.oparl_prefix:
        cond.append('p."oparlId" LIKE :prefix')
        params["prefix"] = args.oparl_prefix + "%"
    if not args.include_deleted:
        cond.append("p.deleted IS NOT TRUE")
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY p.sid"
    if args.limit:
        sql += f" LIMIT {int(args.limit)}"

    from sqlalchemy import text

    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).fetchall()

    with_key = bool(args.private_key_file.strip())
    printed = 0
    for sid, oparl_id, web, ciphertext in rows:
        if with_key and ciphertext is not None:
            name = privacy.decrypt_name(
                ciphertext,
                {"PERSON_NAME_PRIVATE_KEY": args.private_key_file})
            if name is None and args.access_level < PERSONAL_ACCESS_THRESHOLD:
                print("credential below the personal-data threshold — rows "
                      "are hidden; raise --access-level", file=sys.stderr)
                return 3
            line = f"{sid}\t{oparl_id or ''}\t{web or ''}\t{name or ''}"
        else:
            line = f"{sid}\t{oparl_id or ''}\t{web or ''}"
        print(line)
        printed += 1
        if args.limit and printed >= args.limit:
            break
    if not with_key:
        print(f"# {printed} row(s); names withheld (no private key given)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
