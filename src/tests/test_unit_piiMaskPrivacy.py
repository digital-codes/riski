"""Unit tests: pgPiiMask vocabulary in person-privacy mode (change:
person-privacy-port) — SQLite in-memory; live-DB stamping is covered by
the integration test."""

import pytest
from sqlalchemy import create_engine, text

from src.update import pgPiiMask

pytestmark = pytest.mark.unit

PERSON_META = ('CREATE TABLE "Person_meta" (sid INTEGER PRIMARY KEY '
               'AUTOINCREMENT, "person_sid" INTEGER UNIQUE, '
               'name_encrypted BLOB NOT NULL, algo TEXT, key_id TEXT, '
               'access INTEGER, modified TIMESTAMP)')


@pytest.fixture()
def keys():
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = {
        "PERSON_NAME_PUBLIC_KEY": private_key.public_key().public_bytes(
            ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo).decode(),
        "PERSON_NAME_PRIVATE_KEY": private_key.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
            ser.NoEncryption()).decode(),
    }
    return key


@pytest.fixture()
def conn_privacy_mode(keys):
    """SQLite conn WITHOUT legacy Person name columns + two encrypted
    Person_meta rows."""
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text('CREATE TABLE "Person" (sid INTEGER PRIMARY KEY, '
                       '"oparlId" TEXT)'))
        c.execute(text(PERSON_META))
    enc1 = None  # (placeholder removed)
    del enc1
    from src import privacy
    rows = []
    with eng.begin() as c:
        for i, display in enumerate(("Ada Beispiel", "Cem Özdemir"), 1):
            ct, kid = privacy.encrypt_name(display, keys)
            c.execute(text('INSERT INTO "Person_meta" ("person_sid", '
                           'name_encrypted, algo, key_id, access) '
                           'VALUES (:p, :e, :a, :k, 1)'),
                      {"p": i, "e": ct, "a": privacy.ALGO, "k": kid})
    return eng.connect(), keys


@pytest.mark.unit
def test_privacy_mode_vocabulary_from_decrypted_names(conn_privacy_mode,
                                                      monkeypatch):
    conn, keys = conn_privacy_mode
    monkeypatch.setenv("PERSON_NAME_PRIVATE_KEY", keys["PERSON_NAME_PRIVATE_KEY"])
    monkeypatch.delenv("PERSON_NAME_PRIVATE_KEY_FILE", raising=False)
    pgPiiMask._NAME_CACHE_RESET() if hasattr(pgPiiMask, "_NAME_CACHE_RESET") \
        else None
    vocab = pgPiiMask.load_vocabulary(conn)
    assert "Ada Beispiel" in vocab
    # title-cased parts of >= 4 chars are included (parts masking)
    assert "Beispiel" in vocab
    # longest-first ordering (compound names win)
    assert vocab == sorted(vocab, key=len, reverse=True)
    # nothing plaintext ever written back: the stored ciphertext is intact
    (ct,) = conn.execute(text('SELECT name_encrypted FROM "Person_meta" '
                              'WHERE "person_sid" = 1')).one()
    assert ct.startswith(b"") and b"Ada" not in ct


@pytest.mark.unit
def test_privacy_mode_degraded_without_key(conn_privacy_mode, monkeypatch,
                                           caplog):
    conn, keys = conn_privacy_mode
    monkeypatch.delenv("PERSON_NAME_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("PERSON_NAME_PRIVATE_KEY_FILE", raising=False)
    from src.db import rls
    rls._NAME_CACHE["sig"] = None  # reset freshness cache
    vocab = pgPiiMask.load_vocabulary(conn)
    assert vocab == []  # fail open, no names to mask
    assert any("PERSON_NAME_PRIVATE_KEY" in r.message for r in caplog.records)


@pytest.mark.unit
def test_legacy_mode_vocabulary_unchanged():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text('CREATE TABLE "Person" (sid INTEGER PRIMARY KEY, '
                       '"oparlId" TEXT, name TEXT, givenname TEXT, '
                       'familyname TEXT)'))
        c.execute(text("INSERT INTO \"Person\" (\"oparlId\", name, "
                       "givenname, familyname) VALUES "
                       "('x', 'Prof. Dr. Ines Muster', 'Ines', 'Muster')"))
    conn = eng.connect()
    vocab = pgPiiMask.load_vocabulary(conn)
    assert "Ines Muster" in vocab      # titles stripped
    assert "Muster" in vocab           # parts >= 4 title-cased
    assert "Ines" in vocab


@pytest.mark.unit
def test_missing_person_table_fails_open():
    eng = create_engine("sqlite://")
    conn = eng.connect()  # no Person / Person_meta at all
    with pytest.raises(Exception):
        pgPiiMask.load_vocabulary(conn)
    # safe_vocabulary (write-time path) keeps working:
    assert pgPiiMask.safe_vocabulary(conn) == []
