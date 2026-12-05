"""Unit tests: pii_givenvocab_mask privacy-mode vocabulary builder
(change: person-privacy-port). SQLite in-memory; the spaCy import of the
erasure pipeline module is part of the module contract and only imported
at collection time here."""

import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

pytestmark = pytest.mark.unit

pii_givenvocab_mask = pytest.importorskip("pii_givenvocab_mask")

PERSON_META = ('CREATE TABLE "Person_meta" (sid INTEGER PRIMARY KEY, '
               '"person_sid" INTEGER UNIQUE, name_encrypted BLOB NOT NULL, '
               'algo TEXT, key_id TEXT, access INTEGER, modified TIMESTAMP)')


@pytest.fixture()
def keys(monkeypatch):
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    env = {
        "PERSON_NAME_PUBLIC_KEY": private_key.public_key().public_bytes(
            ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo).decode(),
        "PERSON_NAME_PRIVATE_KEY": private_key.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
            ser.NoEncryption()).decode(),
    }
    monkeypatch.setenv("PERSON_NAME_PRIVATE_KEY", env["PERSON_NAME_PRIVATE_KEY"])
    monkeypatch.delenv("PERSON_NAME_PRIVATE_KEY_FILE", raising=False)
    return env


@pytest.fixture()
def conn(keys):
    from src import privacy
    eng = create_engine("sqlite://")
    displays = ("Dr. Bettina Lisbach", "Anton van der Berg", "Meier",
                "Prof. Dr. Cem Özdemir")
    with eng.begin() as c:
        c.execute(text('CREATE TABLE "Person" (sid INTEGER PRIMARY KEY, '
                       '"oparlId" TEXT, deleted BOOLEAN)'))
        c.execute(text(PERSON_META))
        for i, display in enumerate(displays, 1):
            ct, kid = privacy.encrypt_name(display, keys)
            c.execute(text('INSERT INTO "Person" (sid, "oparlId", deleted) '
                           'VALUES (:s, :o, FALSE)'),
                      {"s": i, "o": f"https://x/people-{i}"})
            c.execute(text('INSERT INTO "Person_meta" ("person_sid", '
                           'name_encrypted, algo, key_id, access) '
                           'VALUES (:p, :e, :a, :k, 1)'),
                      {"p": i, "e": ct, "a": privacy.ALGO, "k": kid})
    return eng.connect()


def test_given_vocab_from_decrypted_names(conn):
    parts = pii_givenvocab_mask.build_vocab(conn)
    assert "Bettina" in parts          # first token of a 3-token name
    assert "Anton" in parts            # particles ignored for given names
    assert "Cem" in parts              # title-stripped first token
    assert "Özdemir" not in parts      # family tokens never in given vocab
    assert "Meier" not in parts        # single-token display → family only
    assert "Dr." not in parts          # honorifics are not names
    assert parts == sorted(parts, key=len, reverse=True)


def test_family_vocab_from_decrypted_names(conn):
    parts = pii_givenvocab_mask.build_vocab_family(conn)
    assert "Lisbach" in parts          # last token
    assert "Berg" in parts             # 'van der Berg' → capitalized piece
    assert "Meier" in parts            # single-token display IS surnamed
    assert "Anton" not in parts        # given names never in family vocab
    assert "Bettina" not in parts
