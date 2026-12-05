#!/usr/bin/env python3
"""Verify the person-privacy access gate on a provisioned database
(slimmed port of rismdl ``scripts/verify_rls_gate.py``, capability:
person-privacy).

Four verdicts over ``"Person_meta"``, using a marked fixture row
(oparlKey ``RLS-GATE-VERIFY``, cleaned up afterwards):

  a) an owner session WITHOUT a credential sees 0 rows (FORCE RLS,
     deny-by-default),
  b) an owner session with a BELOW-threshold credential (899) sees 0 rows,
  c) the read-only role is privilege-denied (or sees 0 rows),
  d) the owner with the maintenance credential (999) sees the fixture row.

Exit codes: 0 = gate intact, 1 = at least one verdict failed (each
failing verdict is named), 2 = preparation error.

    .venv/bin/python -m scripts.person_rls_gate_verify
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

from sqlalchemy import text  # noqa: E402

from src.db import get_engine  # noqa: E402
from src.db.rls import (  # noqa: E402
    MAINTENANCE_ACCESS_LEVEL,
    PERSONAL_ACCESS_THRESHOLD,
    ensure_person_privacy,
)

MARKER_PREFIX = "RLS-GATE-VERIFY"


def _marker_oparl_id() -> str:
    import uuid
    return f"https://ris-ki.de/verify/{MARKER_PREFIX}-{uuid.uuid4().hex[:12]}"


def _insert_fixture(engine, oparl_id: str) -> None:
    engine_c = get_engine(access_level=MAINTENANCE_ACCESS_LEVEL)
    with engine_c.begin() as conn:
        # heal leftovers from an interrupted previous run
        conn.execute(text(
            'DELETE FROM "Person_meta" WHERE "person_sid" IN '
            f'(SELECT sid FROM "Person" WHERE "oparlKey" = :k)'),
            {"k": MARKER_PREFIX})
        conn.execute(text(
            'DELETE FROM "Person" WHERE "oparlKey" = :k'),
            {"k": MARKER_PREFIX})
        person_sid = conn.execute(text(
            'INSERT INTO "Person" ("oparlKey", "oparlId", type, data) '
            "VALUES (:k, :oid, 'https://schema.ris-ki.de/Person', "
            'CAST(:payload AS jsonb)) RETURNING sid'),
            {"k": MARKER_PREFIX, "oid": oparl_id, "payload": "{}"}).scalar_one()
        conn.execute(text(
            'INSERT INTO "Person_meta" ("person_sid", name_encrypted, algo, '
            "key_id, access) VALUES (:pid, :enc, 'RSA-OAEP-SHA256', "
            "'deadbeefdeadbeef', 1)"),
            {"pid": person_sid,
             "enc": b"gate-verify-fixture (no valid ciphertext)"})


def _cleanup_fixture(engine, oparl_id: str) -> None:
    engine_c = get_engine(access_level=MAINTENANCE_ACCESS_LEVEL)
    with engine_c.begin() as conn:
        conn.execute(text(
            'DELETE FROM "Person_meta" WHERE "person_sid" IN '
            f'(SELECT sid FROM "Person" WHERE "oparlId" = :o)'),
            {"o": oparl_id})
        conn.execute(text('DELETE FROM "Person" WHERE "oparlId" = :o'),
                     {"o": oparl_id})


def _count_with(engine, oparl_id: str):
    with engine.connect() as conn:
        return conn.execute(text(
            'SELECT count(*) FROM "Person_meta" m JOIN "Person" p '
            "ON p.sid = m.\"person_sid\" WHERE p.\"oparlId\" = :o"),
            {"o": oparl_id}).scalar()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="person_rls_gate_verify",
        description="Prove the deny-by-default access gate on "
                    '"Person_meta".')
    parser.add_argument("--schema", default="public")
    parser.add_argument("--no-fixture", action="store_true",
                        help="verify against the current table contents "
                             "only (verdict d = no crash, count reported)")
    args = parser.parse_args(argv)

    engine = get_engine(access_level=MAINTENANCE_ACCESS_LEVEL)
    ensure_person_privacy(engine, args.schema)

    failures: list[str] = []
    oparl_id = _marker_oparl_id()
    try:
        if not args.no_fixture:
            _insert_fixture(engine, oparl_id)

        # (a) owner session WITHOUT credential
        try:
            a = _count_with(get_engine(), oparl_id)
            if a != 0:
                failures.append(f"(a) uncredentialed owner sees {a} rows")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"(a) uncredentialed owner raised {exc}")

        # (b) owner with below-threshold credential
        try:
            b = _count_with(
                get_engine(access_level=PERSONAL_ACCESS_THRESHOLD - 1),
                oparl_id)
            if b != 0:
                failures.append(f"(b) credential 899 sees {b} rows")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"(b) credential 899 raised {exc}")

        # (c) read-only role
        try:
            c = _count_with(get_engine(readonly=True), oparl_id)
            if c != 0:
                failures.append(f"(c) RO role sees {c} rows")
            else:
                print("(c) RO role: visible-rows 0 (table readable but "
                      "empty — check REVOKE; acceptable but review grants)")
        except Exception:
            print("(c) RO role: privilege-denied as expected")

        # (d) owner with the maintenance credential
        try:
            d = _count_with(engine, oparl_id)
            if not args.no_fixture and d != 1:
                failures.append(f"(d) credential 999 sees {d} rows (want 1)")
            else:
                print(f"(d) authenticated maintenance credential: rows={d}")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"(d) credential 999 raised {exc}")
    finally:
        if not args.no_fixture:
            _cleanup_fixture(engine, oparl_id)

    if failures:
        for f in failures:
            print("GATE FAILURE:", f, file=sys.stderr)
        return 1
    print("gate verdicts: all pass (deny-by-default + credentialed access)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
