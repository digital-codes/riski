"""Unit tests for the access-level maintenance-engine option
(change: person-privacy-port, capability: database-access-layer).

SQLite has no ``set_config`` — the hook is PostgreSQL-only, so the unit
part asserts engine caching/URL identity/option-typing; the live
``current_setting`` assertions live in
``test_integration_personPrivacy.py``."""

import pytest

import src.db as db


@pytest.fixture()
def _clean_cred_cache():
    saved_cred = dict(db._cred_engines)
    saved_default = dict(db._engines)
    yield
    db._cred_engines.clear()
    db._cred_engines.update(saved_cred)
    db._engines.clear()
    db._engines.update(saved_default)


@pytest.mark.unit
def test_credentialed_engine_cached_separately(_clean_cred_cache):
    url = "sqlite://"
    e1 = db.get_engine(url=url, access_level=999)
    e2 = db.get_engine(url=url, access_level=999)
    assert e1 is e2
    # different level → different engine
    assert db.get_engine(url=url, access_level=900) is not e1
    # default engine untouched, identical URL (credential never in DSN)
    default = db.get_engine(url=url)
    assert default is not e1
    assert db._engines.get(url) is default
    assert str(default.url) == str(e1.url)
    assert "app.access_level" not in str(e1.url)


@pytest.mark.unit
def test_access_level_accepts_int_and_str(_clean_cred_cache):
    url = "sqlite://"
    e_int = db.get_engine(url=url, access_level=999)
    e_str = db.get_engine(url=url, access_level="999")
    assert e_int is e_str  # numeric equivalence


@pytest.mark.unit
def test_default_engine_path_unchanged(_clean_cred_cache):
    url = "sqlite://"
    e1 = db.get_engine(url=url)
    e2 = db.get_engine(url=url)
    assert e1 is e2
    # postgres defaults keep autocommit semantics for readonly
    assert db.get_engine(readonly=True) is db.get_engine(readonly=True)
