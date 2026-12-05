"""Pseudonymization of personal names (GDPR Art. 4(5) pseudonyms,
ISO/IEC 20889:2018 encryption-based de-identification, DSK Kurzpapier Nr. 12).

Port of ``ris_ingest/privacy.py`` from the sibling project ``../rismdl``
(capability: person-privacy) — keep helper names, key-env-var names,
ciphertext wire format and ``key_id`` semantics IDENTICAL so both projects
can share one key pair (``~/.ris-keys/``) and ciphertexts remain
cross-project decryptable.

Public-key separation: ingest only ever holds the PUBLIC key
(``PERSON_NAME_PUBLIC_KEY`` — path to a PEM file, a ``file://`` path or
inline PEM) and writes ``Person_meta.name_encrypted``; the PRIVATE key
(``PERSON_NAME_PRIVATE_KEY``) lives only on the reveal path
(``scripts/person_reveal.py``) and the credentialed maintenance reads
(PII masking vocabulary, API guard — see ``docs/dataprotection.md``).
No plaintext name is ever written back to the database.

Algorithm: RSA-OAEP with SHA-256 (BSI TR-02102-1 conformant). Every
``Person_meta`` row records the ``key_id`` (SHA-256 fingerprint, first 16
hex chars) so key rotation stays traceable. Decode helpers never raise.
"""

import base64
import os
from typing import Optional

from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import padding, rsa

#: the recorded algorithm label for every encrypted row
ALGO = "RSA-OAEP-SHA256"

#: OParl record keys carrying person names (JSONB redaction set)
PERSON_NAME_JSON_KEYS = ("name", "givenName", "familyName",
                         "givenname", "familyname")


def _oaep() -> padding.OAEP:
    return padding.OAEP(
        mgf=padding.MGF1(hashes.SHA256()),
        algorithm=hashes.SHA256(),
        label=None,
    )


def _load_pem_bytes(source: Optional[str]) -> Optional[bytes]:
    """PEM bytes from a source that may be a file path or inline PEM."""
    if not source:
        return None
    stripped = source.strip()
    if "-----BEGIN" in stripped:  # inline PEM
        return stripped.encode("utf-8")
    path = stripped
    if path.startswith("file://"):
        path = path[len("file://"):]
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _public_key_from_env(env: Optional[dict] = None) -> Optional[rsa.RSAPublicKey]:
    env = dict(os.environ) if env is None else env
    pem = _load_pem_bytes(
        env.get("PERSON_NAME_PUBLIC_KEY") or env.get("PERSON_NAME_PUBLIC_KEY_FILE"))
    if not pem:
        return None
    try:
        key = ser.load_pem_public_key(pem)
    except (ValueError, TypeError):
        return None
    return key if isinstance(key, rsa.RSAPublicKey) else None


def _private_key_from_env(env: Optional[dict] = None) -> Optional[rsa.RSAPrivateKey]:
    env = dict(os.environ) if env is None else env
    pem = _load_pem_bytes(
        env.get("PERSON_NAME_PRIVATE_KEY") or env.get("PERSON_NAME_PRIVATE_KEY_FILE"))
    if not pem:
        return None
    try:
        key = ser.load_pem_private_key(pem, password=None)
    except Exception:  # noqa: BLE001 - wrong format or unexpected passphrase
        return None
    return key if isinstance(key, rsa.RSAPrivateKey) else None


def public_key_available(env: Optional[dict] = None) -> bool:
    return _public_key_from_env(env) is not None


def private_key_available(env: Optional[dict] = None) -> bool:
    return _private_key_from_env(env) is not None


def key_id(pub: rsa.RSAPublicKey) -> str:
    """SHA-256 fingerprint of the public key's DER encoding (16 hex chars)."""
    der = pub.public_bytes(ser.Encoding.DER, ser.PublicFormat.SubjectPublicKeyInfo)
    digest = hashes.Hash(hashes.SHA256())
    digest.update(der)
    return digest.finalize().hex()[:16]


def encrypt_name(name: str, env: Optional[dict] = None) -> Optional[tuple[bytes, str]]:
    """Encrypt one name with the configured public key.

    Returns (name_encrypted, key_id) or None when no key is configured —
    the caller then logs the case; post-cutover the import treats it as a
    configuration error (loud failure) instead of storing plaintext."""
    pub = _public_key_from_env(env)
    if pub is None:
        return None
    ciphertext = pub.encrypt(name.encode("utf-8"), _oaep())
    return base64.b64encode(ciphertext), key_id(pub)


def decrypt_name(ciphertext_b64: bytes, env: Optional[dict] = None) -> Optional[str]:
    """Decrypt one ``Person_meta.name_encrypted`` value with the private
    key. Returns None without a key or on any failure — this is a pure
    read helper and must never raise."""
    priv = _private_key_from_env(env)
    if priv is None:
        return None
    try:
        return priv.decrypt(base64.b64decode(ciphertext_b64), _oaep()).decode("utf-8")
    except Exception:  # noqa: BLE001 - wrong key/corrupt value
        return None


def redact_person_data_keys(data: dict | None) -> dict | None:
    """Shallow copy of an OParl PERSON record without the name-bearing
    keys (JSONB redaction set) — call ONLY for person records: the
    ``name`` key of an Organization record is not personal data. Used by
    the ingest hook and the one-off migration."""
    if data is None:
        return None
    if not data:
        return {}
    return {k: v for k, v in data.items() if k not in PERSON_NAME_JSON_KEYS}


def person_display_name(raw: dict | None) -> Optional[str]:
    """The display name of a raw OParl person record: the ``name`` field,
    falling back to ``givenName familyName`` composition (deleted stubs
    return None)."""
    if not raw:
        return None
    name = (raw.get("name") or "").strip()
    if name:
        return name
    given = (raw.get("givenName") or raw.get("givenname") or "").strip()
    fam = (raw.get("familyName") or raw.get("familyname") or "").strip()
    composed = " ".join(p for p in (given, fam) if p)
    return composed or None
