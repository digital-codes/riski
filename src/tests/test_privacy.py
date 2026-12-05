"""Pseudonymization module tests: RSA-OAEP roundtrip, key separation,
wrong-key and no-key behaviour, JSONB redaction helpers (no database
needed). Ported from ``../rismdl/tests/test_privacy.py`` (capability:
person-privacy) — behaviour kept identical."""

from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import rsa

import pytest

from src import privacy


@pytest.fixture()
def keys():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return {
        "PERSON_NAME_PUBLIC_KEY": private_key.public_key().public_bytes(
            ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo).decode(),
        "PERSON_NAME_PRIVATE_KEY": private_key.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
            ser.NoEncryption()).decode(),
    }


def test_encrypt_decrypt_roundtrip(keys):
    result = privacy.encrypt_name("Ada Beispiel", keys)
    assert result is not None
    ciphertext, key_id = result
    assert isinstance(ciphertext, bytes) and len(key_id) == 16
    assert privacy.decrypt_name(ciphertext, keys) == "Ada Beispiel"


def test_key_separation_public_key_cannot_decrypt(keys):
    ciphertext, _ = privacy.encrypt_name("Ada Beispiel", keys)
    public_only = {"PERSON_NAME_PUBLIC_KEY": keys["PERSON_NAME_PUBLIC_KEY"]}
    assert privacy.decrypt_name(ciphertext, public_only) is None


def test_wrong_private_key_fails_without_crash(keys):
    ciphertext, _ = privacy.encrypt_name("Ada Beispiel", keys)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wrong = {**keys, "PERSON_NAME_PRIVATE_KEY": other.private_bytes(
        ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode()}
    assert privacy.decrypt_name(ciphertext, wrong) is None


def test_unloadable_key_material_returns_none():
    assert privacy.encrypt_name("x", {"PERSON_NAME_PUBLIC_KEY": "not a pem"}) is None
    assert privacy.decrypt_name(b"bm9wZQ==",
                                {"PERSON_NAME_PRIVATE_KEY": "not a pem"}) is None


def test_no_key_configured_yields_none():
    assert privacy.encrypt_name("x", {}) is None
    assert privacy.decrypt_name(b"bm9wZQ==", {}) is None
    assert not privacy.public_key_available({})
    assert not privacy.private_key_available({})


def test_key_from_file_path(keys, tmp_path):
    path = tmp_path / "public.pem"
    path.write_text(keys["PERSON_NAME_PUBLIC_KEY"])
    env = {"PERSON_NAME_PUBLIC_KEY": str(path)}
    assert privacy.public_key_available(env)
    result = privacy.encrypt_name("Ada Beispiel", env)
    assert result is not None
    assert privacy.decrypt_name(result[0], keys) == "Ada Beispiel"


def test_key_from_file_url(keys, tmp_path):
    path = tmp_path / "public.pem"
    path.write_text(keys["PERSON_NAME_PUBLIC_KEY"])
    env = {"PERSON_NAME_PUBLIC_KEY": path.as_uri()}
    assert privacy.public_key_available(env)


def test_key_from_file_alias(keys, tmp_path):
    path = tmp_path / "private.pem"
    path.write_text(keys["PERSON_NAME_PRIVATE_KEY"])
    env = {"PERSON_NAME_PRIVATE_KEY_FILE": str(path)}
    assert privacy.private_key_available(env)


def test_key_id_is_stable_per_key(keys):
    _, id1 = privacy.encrypt_name("a", keys)
    _, id2 = privacy.encrypt_name("b", keys)
    assert id1 == id2
    assert len(id1) == 16 and all(c in "0123456789abcdef" for c in id1)


def test_shared_pair_from_ris_keys_matches_rismdl_provisioning():
    """The deployment re-uses the sibling project's pair: the shared
    public key (if present) must load through the same helpers and yield
    a stable 16-hex key id (skip when the path is absent)."""
    import os
    path = os.path.expanduser("~/.ris-keys/person_names_public.pem")
    if not os.path.exists(path):
        pytest.skip("~/.ris-keys/person_names_public.pem not present")
    env = {"PERSON_NAME_PUBLIC_KEY": path}
    assert privacy.public_key_available(env)
    result = privacy.encrypt_name("Ada Beispiel", env)
    assert result is not None
    _, kid = result
    assert len(kid) == 16
    # second call yields the same id (stability of the fingerprint)
    assert privacy.encrypt_name("x", env)[1] == kid


def test_redact_person_data_keys():
    raw = {"id": "https://x/p1", "type": "https://schema.ris-ki.de/Person",
           "name": "Bettina Lisbach", "givenName": "Bettina",
           "familyName": "Lisbach", "gender": "weiblich",
           "formOfAddress": "Frau", "affix": "Stadträtin", "body": "https://x/b1"}
    red = privacy.redact_person_data_keys(raw)
    for k in privacy.PERSON_NAME_JSON_KEYS:
        assert k not in red
    # non-identifying columns stay (declared by pii-text-masking)
    assert red["gender"] == "weiblich"
    assert red["formOfAddress"] == "Frau"
    assert red["affix"] == "Stadträtin"
    assert red["body"] == "https://x/b1"
    # input untouched (shallow copy)
    assert raw["name"] == "Bettina Lisbach"


def test_redact_person_data_keys_empty():
    assert privacy.redact_person_data_keys(None) is None
    assert privacy.redact_person_data_keys({}) == {}
    # call-site contract: used ONLY for Person records — it always strips
    # the name-bearing keys (an Organization record must never be routed
    # through this helper, its "name" is not personal data)
    out = privacy.redact_person_data_keys({"name": "X", "other": 1})
    assert out == {"other": 1}


def test_person_display_name():
    assert privacy.person_display_name(
        {"name": "Dr. Bettina Lisbach"}) == "Dr. Bettina Lisbach"
    assert privacy.person_display_name(
        {"givenName": "Bettina", "familyName": "Lisbach"}) == "Bettina Lisbach"
    assert privacy.person_display_name({"id": "x"}) is None
    assert privacy.person_display_name(None) is None
    assert privacy.person_display_name({}) is None
