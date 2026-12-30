"""Shared PostgreSQL access layer (capability: database-access-layer).

Credential resolution order: POSTGRES_URL env -> DB_*/RO_* env ->
src/private.py -> safe defaults. Engines are process-wide singletons.

Maintenance credentials (change: person-privacy-port): engines created
with ``access_level=...`` stamp the row-level-security session setting
``app.access_level`` on every fresh pooled connection via a connect hook
(``set_config(..., false)`` — session-scoped, NOT transaction-local, so it
survives the whole pooled connection; it re-issues automatically on
recycled connections and never appears in the URL/DSN). Use ``999`` (the
maintenance credential: update pipeline, PII masking vocabulary,
maintenance/reveal scripts) or ``900`` (``PERSONAL_ACCESS_THRESHOLD``).
Credentialed engines are maintenance-only; default engines stay
credential-free (deny-by-default on gated tables).
"""

import os
import logging
from contextlib import contextmanager
from typing import Any, Mapping

from sqlalchemy import create_engine, event as _sa_event, inspect, Table, text
from sqlalchemy.engine import Engine, Connection
from sqlalchemy.orm import scoped_session, sessionmaker, declarative_base

# ----------------------------------------------------------------------
# Configuration – resolution order (env wins, change: instance-agnostic-config):
#   1. POSTGRES_URL / POSTGRES_RO_URL env vars (full URL, wins everything)
#   2. environment variables (DB_*, RO_*)
#   3. src/private.py module attributes (DB_*, RO_*)
#   4. safe local defaults
# ----------------------------------------------------------------------

def _load_private():
    try:
        import src.private as pr

        return pr
    except Exception:
        return None


def build_url(user: str, pwd: str, host: str, name: str) -> str:
    return f"postgresql+psycopg2://{user}:{pwd}@{host}/{name}"


# libpq connect_timeout (seconds) for every pooled engine: bounds the
# TCP connect + auth handshake of a fresh physical connection. Without
# it, an unreachable/blocked DB host makes the client hang in kernel
# connect (no RST from a firewall → minutes of SYN retries), which
# froze riskiUpdate's startup preflight after its last checkpoint
# (`_preflight_db_problem` is the first DB touch after the dir probes).
# This bounds ONLY the handshake — query/run time is unaffected.
CONNECT_TIMEOUT = 30


def _resolve_config() -> dict:
    """Resolve connection settings.

    Order: environment variable -> private.py attribute -> safe default.
    The full-URL env vars ``POSTGRES_URL`` / ``POSTGRES_RO_URL`` override
    everything. Env-first so a second instance never needs an edited
    source file (change: instance-agnostic-config).
    """
    pr = _load_private()

    def _get(attr: str, env_key: str, default: str | None = None) -> str | None:
        value = os.getenv(env_key)
        if value:
            return value
        if pr is not None:
            value = getattr(pr, attr, None)
            if value:
                return value
        return default

    user = _get("DB_USER", "DB_USER", "riski")
    pwd = _get("DB_PWD", "DB_PWD", "riski")
    name = _get("DB_NAME", "DB_NAME", "riski_agentic")
    host = _get("DB_HOST", "DB_HOST", "localhost")
    ro_user = _get("RO_USER", "RO_USER", user)
    ro_pwd = _get("RO_PWD", "RO_PWD", pwd)

    return {
        "DB_USER": user,
        "DB_PWD": pwd,
        "DB_NAME": name,
        "DB_HOST": host,
        "RO_USER": ro_user,
        "RO_PWD": ro_pwd,
        "POSTGRES_URL": os.getenv("POSTGRES_URL") or build_url(user, pwd, host, name),
        "POSTGRES_RO_URL": os.getenv("POSTGRES_RO_URL")
        or build_url(ro_user, ro_pwd, host, name),
    }


globals().update(_resolve_config())

_engines: dict[str, Engine] = {}
# credentialed maintenance engines (access-level stamped, see get_engine) —
# cached per (url, access_level) so pool reuse can never drop the grant
_cred_engines: dict[tuple[str, str], Engine] = {}
Session = scoped_session(sessionmaker())
Base = declarative_base()


def _make_access_level_hook(level: str):
    """Connect-time hook stamping the RLS credential onto every fresh
    pooled connection (change: person-privacy-port).

    ``set_config(..., false)`` is SESSION-scoped (not transaction-local):
    the credential survives the whole pooled connection's lifetime and is
    re-issued on every new/recycled physical connection. The stamp is
    committed immediately — a SET left uncommitted would be reverted by
    the pool's reset-on-return ROLLBACK (verified on live 18.6). The
    setting is a per-session Postgres configuration only — it never
    appears in the connection URL/DSN."""
    def _stamp(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("SELECT set_config('app.access_level', %s, false)", (level,))
        cur.close()
        # commit: a SET executed inside psycopg2's opening transaction is
        # reverted by the pool's reset-on-return ROLLBACK — committing
        # makes the credential SESSION-scoped (survives recycling)
        dbapi_conn.commit()
    return _stamp


def get_engine(url: str | None = None, readonly: bool = False,
               autocommit: bool | None = None,
               access_level: int | str | None = None) -> Engine:
    """Return a cached SQLAlchemy Engine.

    The optional *url* overrides the default database URL. Engines are cached
    per URL for the lifetime of the process, ensuring a single connection pool
    per target database. With ``readonly=True`` the read-only role URL is used
    (unless an explicit *url* is given).

    *autocommit* sets driver-level autocommit (``isolation_level=
    "AUTOCOMMIT"``, PostgreSQL only): every statement commits itself, so an
    unreleased pool connection can never sit in ``idle in transaction``
    holding its ACCESS SHARE locks (the wiski-role DDL blocker). Default:
    autocommit is ENABLED for readonly engines, DISABLED for the write
    engine; pass ``True``/``False`` explicitly to override. Writes keep real
    transactions (unit-of-work semantics) regardless of this parameter.

    *access_level* (change: person-privacy-port) requests a MAINTENANCE
    engine whose fresh pooled connections carry the row-level-security
    credential ``app.access_level`` (PostgreSQL session setting, never part
    of the URL). Needed access-controlled rows: ``999`` = maintenance
    credential of the update pipeline / masking / maintenance scripts,
    ``900`` = ``PERSONAL_ACCESS_THRESHOLD`` of the ``Person_meta`` gate
    (capability person-privacy). Credentialed engines are maintenance-only
    (separate cache; the global ORM ``Session`` is NOT bound to them).
    Engines created without it behave exactly as before (no credential
    stamped, identical URLs).
    """
    if url is None:
        url = POSTGRES_RO_URL if readonly else POSTGRES_URL
    if access_level is not None:
        level = str(int(access_level)) if not isinstance(access_level, str) \
            else access_level
        cache_key = (url, level)
        engine = _cred_engines.get(cache_key)
        if engine is None:
            kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
            if url and url.startswith("postgresql"):
                if autocommit is None:
                    autocommit = readonly
                if autocommit:
                    kwargs["isolation_level"] = "AUTOCOMMIT"
                kwargs.update(pool_size=16, max_overflow=8,
                              connect_args={"connect_timeout": CONNECT_TIMEOUT})
            engine = create_engine(url, **kwargs)
            if url and url.startswith("postgresql"):
                _sa_event.listen(engine, "connect",
                                 _make_access_level_hook(level))
            _cred_engines[cache_key] = engine
        return engine
    engine = _engines.get(url)
    if engine is None:
        if autocommit is None:
            autocommit = readonly
        kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
        if url and url.startswith("postgresql"):
            if autocommit:
                kwargs["isolation_level"] = "AUTOCOMMIT"
            # pool sized for the hybrid-recall fan-out (up to 12 concurrent
            # per-signal queries per request, change: api-latency-optimization)
            kwargs.update(pool_size=16, max_overflow=8,
                          connect_args={"connect_timeout": CONNECT_TIMEOUT})
        engine = create_engine(url, **kwargs)
        _engines[url] = engine
        if not readonly:
            Session.configure(bind=engine)
    return engine


def table_exists(name: str, engine: Engine | None = None) -> bool:
    """Check whether *name* exists in the current database."""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return inspect(conn).has_table(name)


def upsert(table: Table, pk: Mapping[str, Any], values: Mapping[str, Any]) -> None:
    """Insert or update a row using ``ON CONFLICT DO UPDATE``.

    ``pk`` is a mapping of the primary-key columns, ``values`` contains the
    columns to set on conflict.
    """
    insert_stmt = table.insert().values(**{**pk, **values})
    conflict_stmt = insert_stmt.on_conflict_do_update(
        index_elements=list(pk.keys()), set_=values
    )
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(conflict_stmt)
        conn.commit()


@contextmanager
def db_connection(readonly: bool = False,
                  access_level: int | str | None = None) -> Connection:
    """Yield a raw connection that commits on success, rolls back on error.

    With *access_level* the connection comes from the credentialed
    maintenance engine (see :func:`get_engine`; e.g. 999 for the
    personal-data gate)."""
    engine = get_engine(readonly=readonly, access_level=access_level)
    conn = engine.connect()
    trans = conn.begin()
    try:
        yield conn
        trans.commit()
    except Exception:
        trans.rollback()
        raise
    finally:
        conn.close()


def get_logger(name: str) -> logging.Logger:
    """Return a module-level logger with a simple console handler."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger
