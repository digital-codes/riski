"""Unit tests: person-privacy ingest hook in src.pgGen (change:
person-privacy-port). SQLite in-memory sessions exercise
``person_privacy_mode``, the redaction in ``build_base_row`` and the
``"Person_meta"`` convergence upsert / loud no-key contract — no live
database needed (the PostgreSQL RLS side lives in the integration test)."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import src.pgGen as pg
import src.privacy

pytestmark = pytest.mark.unit

PERSON_BASE = ('CREATE TABLE "Person" (sid INTEGER PRIMARY KEY AUTOINCREMENT, '
               '"oparlId" TEXT')
PERSON_META = ('CREATE TABLE "Person_meta" (sid INTEGER PRIMARY KEY '
               'AUTOINCREMENT, "person_sid" INTEGER UNIQUE, '
               'name_encrypted BLOB NOT NULL, algo TEXT, key_id TEXT, '
               'access INTEGER, modified TIMESTAMP)')


@pytest.fixture()
def keys():
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return {
        "PERSON_NAME_PUBLIC_KEY": private_key.public_key().public_bytes(
            ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo).decode(),
        "PERSON_NAME_PRIVATE_KEY": private_key.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
            ser.NoEncryption()).decode(),
    }


def _make_session(with_name_column: bool):
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        if with_name_column:
            conn.execute(text(PERSON_BASE + ", name TEXT)"))
        else:
            conn.execute(text(PERSON_BASE + ")"))
        conn.execute(text(PERSON_META))
    return sessionmaker(bind=eng)(), eng


def _ent(raw):
    kw = dict(table="Person", oparl_id="https://x/people-62047",
              oparl_key="62047")
    return pg.Entity(pg.EntityKey(**kw), raw, {"f"}, "$.persons[0]")


def test_person_name_column_set_matches_spec():
    assert pg.PERSON_NAME_COLUMNS == frozenset(
        {"name", "givenname", "familyname"})
    assert set(src.privacy.PERSON_NAME_JSON_KEYS) >= {
        "name", "givenName", "familyName", "givenname", "familyname"}


def test_person_privacy_mode_detection():
    _, eng_fresh = _make_session(with_name_column=False)
    assert pg.person_privacy_mode(eng_fresh) is True  # no name column
    _, eng_legacy = _make_session(with_name_column=True)
    assert pg.person_privacy_mode(eng_legacy) is False  # legacy mode
    assert pg.person_privacy_mode(create_engine("sqlite://")) is \
        True  # fresh database (no Person table at all)


def test_build_base_row_skips_name_columns_and_redacts_data():
    ent = _ent({"id": "https://x/people-62047", "name": "Ada Beispiel",
                "givenName": "Ada", "familyName": "Beispiel",
                "gender": "weiblich", "type": "https://x/Person"})
    row = pg.build_base_row(
        ent,
        {"Person": {"name": "S", "givenName": "S", "familyName": "S",
                    "gender": "S"}},
        {"Person": {"name": "name", "givenName": "givenname",
                    "familyName": "familyname", "gender": "gender"}},
        skip_scalar_cols=pg.PERSON_NAME_COLUMNS,
        redact_person=True)
    for col in ("name", "givenname", "familyname"):
        assert col not in row          # no plaintext column binding
    assert row["gender"] == "weiblich"
    for key in src.privacy.PERSON_NAME_JSON_KEYS:
        assert key not in row["data"]  # JSONB payload redacted
    assert ent.raw["name"] == "Ada Beispiel"  # extraction source untouched


def test_build_base_row_legacy_mode_unchanged():
    ent = _ent({"name": "Ada Beispiel", "type": "https://x/Person"})
    row = pg.build_base_row(
        ent, {"Person": {"name": "S"}},
        {"Person": {"name": "name"}})
    assert row["name"] == "Ada Beispiel"   # legacy mode: column written
    assert row["data"]["name"] == "Ada Beispiel"  # JSONB unchanged


def test_upsert_person_meta_encrypted_and_converges(keys):
    session, _ = _make_session(with_name_column=False)
    sid = session.execute(text(
        'INSERT INTO "Person" ("oparlId") VALUES (:o)'),
        {"o": "https://x/people-62047"}).lastrowid
    ent = _ent({"name": "Ada Beispiel"})
    assert pg._upsert_person_meta(session, ent, keys) == "encrypted"
    session.commit()
    rows = session.execute(text('SELECT "person_sid", name_encrypted, '
                                'algo, key_id FROM "Person_meta"')).all()
    assert len(rows) == 1
    pid, ct, algo, kid = rows[0]
    assert pid == sid
    assert algo == src.privacy.ALGO and len(kid) == 16
    assert src.privacy.decrypt_name(ct, keys) == "Ada Beispiel"
    # convergence on re-import: updated name → same row, new ciphertext
    ent2 = _ent({"name": "Ada Zweitname"})
    assert pg._upsert_person_meta(session, ent2, keys) == "encrypted"
    session.commit()
    rows = session.execute(text('SELECT "person_sid", name_encrypted '
                                'FROM "Person_meta"')).all()
    assert len(rows) == 1
    assert src.privacy.decrypt_name(rows[0][1], keys) == "Ada Zweitname"


def test_upsert_person_meta_loud_no_key():
    session, _ = _make_session(with_name_column=False)
    session.execute(text(
        'INSERT INTO "Person" ("oparlId") VALUES (:o)'),
        {"o": "https://x/people-62047"})
    ent = _ent({"name": "Ada Beispiel"})
    # the helper reports 'no-key'; the partition loop converts that into a
    # loud RuntimeError (import fails, sync baseline not advanced)
    assert pg._upsert_person_meta(session, ent, {}) == "no-key"


def test_upsert_person_meta_no_name_and_missing_person(keys):
    session, _ = _make_session(with_name_column=False)
    ent = _ent({"id": "https://x/people-62047"})  # deleted stub, no name
    assert pg._upsert_person_meta(session, ent, keys) == "no-name"
    ent_named = _ent({"name": "Ada Beispiel"})
    assert pg._upsert_person_meta(session, ent_named, keys) == \
        "missing-person"  # person row not persisted with names
