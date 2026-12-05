"""Row-level-security provisioning for person privacy (capability:
person-privacy; port of the RLS parts of ``../rismdl/ris_model/bootstrap.py``).

Adapted to this project's conventions:

- table ``"Person_meta"`` (CamelCase quoted, ``sid`` bigserial — house style
  instead of rismdl's lowercase ``person_meta``/``rid``/``uid``);
- roles: RW schema owner ``riski`` (all maintenance code) and RO ``wiski``
  (search/API). No application-role provisioning — rismdl's ``ris_app``
  role corresponds to ``wiski`` here;
- RLS applies to the PERSONAL table only (general content tables carry no
  ``access`` column — see the phase-out note in the change design).

The gate is DENY-BY-DEFAULT and fail-closed: ``FORCE ROW LEVEL SECURITY``
subjects the owner too, so every credentialed reader (update pipeline,
PII masking vocabulary, API guard, reveal script) presents
``app.access_level = 999`` (see ``src.db.get_engine(access_level=...)``).
The policy compares the numeric session setting against
``PERSONAL_ACCESS_THRESHOLD`` with the regex guard rismdl documented:
PostgreSQL does not guarantee short-circuit evaluation before the
``::int`` cast, so an unset credential (an unset *string*) must never be
cast — unset/empty/non-numeric ⇒ ``false`` ⇒ zero visible rows.

``apply_rls`` must be re-run idempotently (the import path does exactly
that): ``ALTER DEFAULT PRIVILEGES ... GRANT SELECT ON TABLES TO wiski``
(the standard grant recipe in root ``updateRiski_db.txt``) would
auto-grant SELECT on any future table creation, so the REVOKE re-heals
the exception on every provisioning run.
"""

import os

from sqlalchemy import text

from src.db import get_engine, get_logger

log = get_logger("db.rls")

#: the personal-data table (encrypted names — capability person-privacy)
PERSONAL_TABLE = "Person_meta"
#: name-bearing columns this capability removed from ``"Person"``
LEGACY_PERSON_NAME_COLUMNS = ("name", "givenname", "familyname")
#: rows visible only with an app.access_level >= this threshold
PERSONAL_ACCESS_THRESHOLD = 900
#: session credential of maintenance tooling (import/update/masking/reveal)
MAINTENANCE_ACCESS_LEVEL = 999
#: the RO role name — resolved like src.db credentials (env wins)
DEFAULT_RO_ROLE = "wiski"

_POLICY_BODY = """
    CASE
      WHEN current_setting('app.access_level', true) ~ '^[0-9]+$'
      THEN current_setting('app.access_level', true)::int >= {threshold}
      ELSE false
    END
"""


def _table_ddl(schema: str) -> str:
    """CREATE-IF-NOT-EXISTS for ``"Person_meta"`` (additive, idempotent)."""
    prefix = f"{schema}." if schema and schema != "public" else "public."
    return f"""
CREATE TABLE IF NOT EXISTS {prefix}"{PERSONAL_TABLE}" (
    sid bigserial PRIMARY KEY,
    created timestamp without time zone NOT NULL DEFAULT now(),
    modified timestamp without time zone,
    name_encrypted bytea NOT NULL,
    algo varchar(64) NOT NULL DEFAULT 'RSA-OAEP-SHA256',
    key_id varchar(64),
    access integer NOT NULL DEFAULT 1,
    "person_sid" bigint NOT NULL UNIQUE
        REFERENCES {prefix}"Person" (sid)
        ON UPDATE CASCADE ON DELETE CASCADE
)
"""


def _column_convergence_ddl(schema: str) -> tuple[str, ...]:
    """Additive column convergence for databases predating a column set
    change (same pattern as pgIngestGate.ensure_columns)."""
    prefix = f"{schema}." if schema and schema != "public" else "public."
    return (
        f'ALTER TABLE {prefix}"{PERSONAL_TABLE}" ADD COLUMN IF NOT EXISTS '
        f'modified timestamp without time zone',
        f'ALTER TABLE {prefix}"{PERSONAL_TABLE}" ADD COLUMN IF NOT EXISTS '
        f'algo varchar(64) NOT NULL DEFAULT \'RSA-OAEP-SHA256\'',
        f'ALTER TABLE {prefix}"{PERSONAL_TABLE}" ADD COLUMN IF NOT EXISTS '
        f'key_id varchar(64)',
        f'ALTER TABLE {prefix}"{PERSONAL_TABLE}" ADD COLUMN IF NOT EXISTS '
        f'access integer NOT NULL DEFAULT 1',
    )


def ro_role_name() -> str:
    """The read-only role: ``RO_USER`` env wins, then the resolved config
    default (``wiski``)."""
    return os.environ.get("RO_USER") or DEFAULT_RO_ROLE


def table_exists(conn, table: str, schema: str = "public") -> bool:
    row = conn.execute(text(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = :t"),
        {"s": schema, "t": table}).scalar()
    return row is not None


def ensure_person_meta(engine=None, schema: str = "public") -> bool:
    """Additively create ``"Person_meta"`` (idempotent). Returns True when
    the table exists afterwards."""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(_table_ddl(schema)))
        for ddl in _column_convergence_ddl(schema):
            conn.execute(text(ddl))
    with engine.connect() as c:
        return table_exists(c, PERSONAL_TABLE, schema)


def apply_rls(engine=None, schema: str = "public") -> dict:
    """Idempotent RLS provisioning on ``"Person_meta"``.

    ENABLE + FORCE row-level security, (re)create the deny-by-default
    ``personal_data_gate`` policy, and ``REVOKE ALL`` for the RO role —
    re-applied on every provisioning run (default privileges would
    re-grant SELECT to the RO role on any future table creation).

    The REVOKE is skipped when the RO role equals the write/owner user
    (self-revocation would lock out all maintenance) or the role does not
    exist. Returns a report dict for tests/logs.
    """
    engine = engine or get_engine()
    report: dict = {"policy": False, "revoked": None}
    ro_user = ro_role_name()
    with engine.begin() as conn:
        if not table_exists(conn, PERSONAL_TABLE, schema):
            log.warning("db.rls: %s not created yet — RLS provisioning "
                        "skipped (will self-heal on the next run)",
                        PERSONAL_TABLE)
            return report
        qualified = f'"{PERSONAL_TABLE}"' if schema == "public" \
            else f'{schema}."{PERSONAL_TABLE}"'
        conn.execute(text(f'ALTER TABLE {qualified} '
                          'ENABLE ROW LEVEL SECURITY'))
        conn.execute(text(f'ALTER TABLE {qualified} '
                          'FORCE ROW LEVEL SECURITY'))
        conn.execute(text(f'DROP POLICY IF EXISTS personal_data_gate '
                          f'ON {qualified}'))
        conn.execute(text(f'CREATE POLICY personal_data_gate ON {qualified} '
            'AS PERMISSIVE FOR ALL USING ('
            + _POLICY_BODY.format(threshold=PERSONAL_ACCESS_THRESHOLD) + ')'))
        report["policy"] = True

        exists = conn.execute(text(
            "SELECT 1 FROM pg_roles WHERE rolname = :r"),
            {"r": ro_user}).scalar()
        owner = conn.execute(text("SELECT current_user")).scalar()
        if not exists:
            log.warning("db.rls: RO role %r does not exist — REVOKE skipped",
                        ro_user)
            report["revoked"] = "role-missing"
        elif ro_user == owner or ro_user == os.environ.get("DB_USER"):
            log.warning("db.rls: RO role %r equals the write/owner user — "
                        "REVOKE skipped (self-revocation guard)", ro_user)
            report["revoked"] = "owner-guard"
        else:
            conn.execute(text(f'REVOKE ALL ON {qualified} FROM "{ro_user}"'))
            report["revoked"] = ro_user
    return report


def ensure_person_privacy(engine=None, schema: str = "public") -> dict:
    """Provision the whole person-privacy schema boundary (DDL + RLS);
    idempotent, best-effort-safe for import paths. Returns the report."""
    engine = engine or get_engine()
    out = {"table": ensure_person_meta(engine, schema),
           "rls": apply_rls(engine, schema)}
    log.info("db.rls: person privacy ensured (table=%s, policy=%s, "
             "revoked=%s)", out["table"], out["rls"]["policy"],
             out["rls"]["revoked"])
    return out


# ----------------------------------------------------------------------
# Credentialed in-memory decryption helper (the ONLY sanctioned way to
# consume the ciphertexts outside scripts/person_reveal.py)
# ----------------------------------------------------------------------

_NAME_CACHE: dict = {"sig": None, "names": []}


def person_display_names(conn, env=None, use_cache: bool = True) -> list[str]:
    """Decrypt all ``Person_meta`` display names for masking/pseudonym
    vocabularies (capability person-privacy).

    MUST-KEEP invariants (spec: single disclosure path): decrypted values
    exist ONLY in process memory — no table write, no log emission, no
    report content. Uses the passed connection; on PostgreSQL it stamps
    the maintenance credential ``app.access_level = 999`` first (FORCE RLS
    binds the owner as well). Freshness is signature-cached
    (row count + max(modified)) so write-time producers
    (pgChunks/pgTeasers ``safe_vocabulary``) do not RSA-decrypt every row
    on every chunk insert.

    Degraded state (no private key / unreadable): logs LOUDLY and returns
    an empty list — callers build verbatim mirrors (fail-open per the
    pii-text-masking spec).
    """
    from src import privacy

    env = dict(os.environ) if env is None else env
    if conn.dialect.name == "postgresql":
        conn.execute(text(
            "SELECT set_config('app.access_level', '999', false)"))
    rows = conn.execute(text(
        f'SELECT "person_sid", name_encrypted, modified '
        f'FROM "{PERSONAL_TABLE}"')).all()
    newest = max((r[2] for r in rows if r[2] is not None), default=None)
    sig = (len(rows), str(newest))
    if use_cache and _NAME_CACHE["sig"] == sig:
        return list(_NAME_CACHE["names"])
    if not rows:
        log.warning("db.rls: empty Person_meta — no masking vocabulary "
                    "(fail open: mirrors are verbatim copies)")
        _NAME_CACHE["sig"] = sig
        _NAME_CACHE["names"] = []
        return []
    if not privacy.private_key_available(env):
        # first-class PUBLIC mode (no reveal key on the serving process):
        # the wiski role cannot reach Person_meta at all, level-0 callers
        # need no keys — vocabulary consumers fall back to the masked
        # mirrors. INFO (not WARNING): intended configuration, only the
        # update pipeline must escalate (it needs ciphertext-name
        # matching, see pgPiiMask).
        log.info("db.rls: PERSON_NAME_PRIVATE_KEY not configured — "
                 "public mirrors-only mode (in-process person-name "
                 "matching disabled); configure the reveal key to enable")
        _NAME_CACHE["sig"] = sig
        _NAME_CACHE["names"] = []
        return []
    names: list[str] = []
    undecryptable = 0
    for _sid, ciphertext, _mod in rows:
        name = privacy.decrypt_name(ciphertext, env)
        if name:
            names.append(name)
        else:
            undecryptable += 1
    if undecryptable:
        log.warning("db.rls: %d/%d Person_meta rows not decryptable with "
                    "the configured private key (key rotation pending?)",
                    undecryptable, len(rows))
    names.sort(key=len, reverse=True)
    _NAME_CACHE["sig"] = sig
    _NAME_CACHE["names"] = names
    return list(names)
