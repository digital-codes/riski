"""Integration tests: person-privacy RLS provisioning, credentialed
engines, gate-verify script and the scratch-schema migration flow
(change: person-privacy-port). Runs against the live configured database
(RW credentials from .env / src/private.py); all mutations are additive
or confined to a disposable schema that is dropped afterwards."""

import json
import os

import pytest
from sqlalchemy import text

import src.db as db
import src.privacy as privacy
from src.db import rls
from src.db.rls import ensure_person_privacy

pytestmark = pytest.mark.integration

SCRATCH = "person_privacy_test"


@pytest.fixture(scope="module")
def engine():
    eng = db.get_engine(access_level=rls.MAINTENANCE_ACCESS_LEVEL)
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def module_keys():
    """Module-scoped ephemeral RSA pair wired into the environment (the
    same env contract the deployment uses), restored afterwards."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537,
                                           key_size=2048)
    saved = {k: os.environ.get(k) for k in
             ("PERSON_NAME_PUBLIC_KEY", "PERSON_NAME_PUBLIC_KEY_FILE",
              "PERSON_NAME_PRIVATE_KEY", "PERSON_NAME_PRIVATE_KEY_FILE")}
    os.environ["PERSON_NAME_PUBLIC_KEY"] = \
        private_key.public_key().public_bytes(
            ser.Encoding.PEM,
            ser.PublicFormat.SubjectPublicKeyInfo).decode()
    os.environ["PERSON_NAME_PRIVATE_KEY"] = \
        private_key.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
            ser.NoEncryption()).decode()
    for k in ("PERSON_NAME_PUBLIC_KEY_FILE",
              "PERSON_NAME_PRIVATE_KEY_FILE"):
        os.environ.pop(k, None)
    yield private_key
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    rls._NAME_CACHE["sig"] = None  # de-poison (ephemeral key != shared key)


@pytest.fixture()
def scratch_schema(engine):
    """Disposable schema with a legacy-shaped "Person" table (name
    columns + jsonb data); dropped after the test."""
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS {SCRATCH} CASCADE'))
        conn.execute(text(f'CREATE SCHEMA {SCRATCH}'))
        conn.execute(text(
            f'CREATE TABLE {SCRATCH}."Person" ('
            'sid bigserial PRIMARY KEY,'
            '"oparlKey" varchar(255) NOT NULL,'
            '"oparlId" varchar(512) NOT NULL UNIQUE,'
            "type varchar(255) NOT NULL DEFAULT '',"
            "data jsonb NOT NULL DEFAULT '{}',"
            "name varchar(256), givenname varchar(256), "
            "familyname varchar(256), gender varchar(256), web varchar(256),"
            'deleted boolean)'))
    yield f'{SCRATCH}."Person"'
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS {SCRATCH} CASCADE'))
    rls._NAME_CACHE["sig"] = None  # reset the shared vocab freshness cache


def _seed(engine, schema_person, rows):
    with engine.begin() as conn:
        for i, rec in enumerate(rows, 1):
            payload = {"id": rec["oparl"], "gender": "unbekannt"}
            for k in ("name", "givenName", "familyName"):
                if rec.get(k):
                    payload[k] = rec[k]
            conn.execute(text(
                f'INSERT INTO {schema_person} '
                '("oparlKey", "oparlId", name, givenname, familyname, data) '
                "VALUES (:k, :o, :n, :g, :f, CAST(:d AS jsonb))"),
                {"k": f"m{i}", "o": rec["oparl"],
                 "n": rec.get("name"), "g": rec.get("givenName"),
                 "f": rec.get("familyName"),
                 "d": json.dumps(payload)})


@pytest.mark.integration
def test_rls_provisioning_and_idempotency(engine, module_keys):
    rep1 = ensure_person_privacy(engine)
    rep2 = ensure_person_privacy(engine)
    assert rep1["table"] and rep2["table"]
    assert rep1["rls"]["policy"] and rep2["rls"]["policy"]
    with engine.connect() as c:
        pol = c.execute(text(
            "SELECT count(*) FROM pg_policies WHERE schemaname='public' "
            "AND tablename='Person_meta' AND policyname="
            "'personal_data_gate'")).scalar()
        assert pol == 1
        row = c.execute(text(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname='Person_meta'")).one()
        assert row == (True, True)
        # the RO role holds NO privileges on the ciphertext table
        assert c.execute(text(
            "SELECT has_table_privilege('wiski', 'public.\"Person_meta\"', "
            "'SELECT')")).scalar() is False
        # credential survives two fresh pooled connections
        for _ in range(2):
            with db.get_engine(access_level=rls.MAINTENANCE_ACCESS_LEVEL) \
                    .connect() as cc:
                assert cc.execute(text(
                    "SELECT current_setting('app.access_level', true)")
                ).scalar() == str(rls.MAINTENANCE_ACCESS_LEVEL)
        # default engine: no credential stamped
        with db.get_engine().connect() as cc:
            assert cc.execute(text(
                "SELECT current_setting('app.access_level', true)")
            ).scalar() in ("", None)


@pytest.mark.integration
def test_gate_verify_script_passes_and_detects_broken_policy(
        engine, module_keys):
    import scripts.person_rls_gate_verify as gate

    assert gate.main([]) == 0
    assert gate.main(["--no-fixture"]) == 0
    # broken-policy detection: raise the threshold constant so verdict (b)
    # sees the fixture row despite presenting a "below-threshold" credential
    saved = gate.PERSONAL_ACCESS_THRESHOLD
    gate.PERSONAL_ACCESS_THRESHOLD = 100000
    try:
        assert gate.main([]) == 1
    finally:
        gate.PERSONAL_ACCESS_THRESHOLD = saved


@pytest.mark.integration
def test_migration_scratch_schema_flow(engine, module_keys, scratch_schema):
    from scripts import person_privacy_migrate as mig

    _seed(engine, scratch_schema, [
        {"oparl": "https://x/p1", "name": "Dr.Ada Beispiel",
         "givenName": "Ada", "familyName": "Beispiel"},
        {"oparl": "https://x/p2", "name": None, "givenName": "Anton",
         "familyName": "V Berg"},
    ])
    assert mig.main(["--schema", SCRATCH, "--no-snapshot"]) == 0
    with engine.connect() as c:
        cols = {r[0] for r in c.execute(text(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_schema='{SCRATCH}' AND table_name='Person'"))}
        assert not ({"name", "givenname", "familyname"} & cols)
        rows = c.execute(text(
            f'SELECT m."person_sid", m.name_encrypted, m.algo, m.key_id, '
            f'p.data FROM {SCRATCH}."Person_meta" m '
            f'JOIN {SCRATCH}."Person" p ON p.sid = m."person_sid" '
            'ORDER BY m."person_sid"')).all()
        assert len(rows) == 2
        names = {privacy.decrypt_name(r[1], dict(os.environ)) for r in rows}
        assert names == {"Dr.Ada Beispiel", "Anton V Berg"}
        for r in rows:
            for key in privacy.PERSON_NAME_JSON_KEYS:
                assert key not in r[4]   # JSONB redacted
            assert r[2] == privacy.ALGO and len(r[3]) == 16
    # idempotent re-run: nothing to migrate, exit 0
    assert mig.main(["--schema", SCRATCH, "--no-snapshot"]) == 0


@pytest.mark.integration
def test_migration_refusal_without_key(engine, scratch_schema, monkeypatch):
    from scripts import person_privacy_migrate as mig

    monkeypatch.delenv("PERSON_NAME_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("PERSON_NAME_PUBLIC_KEY_FILE", raising=False)
    _seed(engine, scratch_schema, [{"oparl": "https://x/p9",
                                    "name": "Geheimname"}])
    rc = mig.main(["--schema", SCRATCH, "--no-snapshot"])
    assert rc == 2  # loud refusal, nothing changed
    with engine.connect() as c:
        assert c.execute(text(
            f'SELECT count(*) FROM {SCRATCH}."Person_meta"')).scalar() == 0
        # the plaintext source columns still exist unchanged
        cols = {r[0] for r in c.execute(text(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_schema='{SCRATCH}' AND table_name='Person'"))}
        assert "name" in cols


@pytest.mark.integration
def test_migration_force_drops_names_without_encryption(
        engine, scratch_schema, monkeypatch):
    from scripts import person_privacy_migrate as mig

    monkeypatch.delenv("PERSON_NAME_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("PERSON_NAME_PUBLIC_KEY_FILE", raising=False)
    _seed(engine, scratch_schema, [{"oparl": "https://x/p10",
                                    "name": "Geheimname2"}])
    assert mig.main(["--schema", SCRATCH, "--no-snapshot", "--force"]) == 0
    with engine.connect() as c:
        cols = {r[0] for r in c.execute(text(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_schema='{SCRATCH}' AND table_name='Person'"))}
        assert "name" not in cols
        assert c.execute(text(
            f'SELECT count(*) FROM {SCRATCH}."Person_meta"')).scalar() == 0


@pytest.mark.integration
def test_reveal_script_both_key_states(engine, module_keys, scratch_schema):
    import contextlib
    import io

    from scripts import person_reveal as reveal

    ensure_person_privacy(engine, SCRATCH)  # scratch Person_meta + RLS
    with engine.begin() as c:
        sid = c.execute(text(
            f'INSERT INTO {scratch_schema} ("oparlKey", "oparlId", web, '
            '"data") VALUES (\'r1\', \'https://x/rp1\', \'https://w/1\', '
            "CAST('{}' AS jsonb)) RETURNING sid")).scalar_one()
        ct, kid = privacy.encrypt_name("Nur Test X", dict(os.environ))
        c.execute(text(
            f'INSERT INTO {SCRATCH}."Person_meta" ("person_sid", '
            'name_encrypted, algo, key_id, access) VALUES '
            "(:s, :e, :a, :k, 1)"),
            {"s": sid, "e": ct, "a": privacy.ALGO, "k": kid})

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert reveal.main(["--schema", SCRATCH,
                            "--oparl-prefix", "https://x/rp"]) == 0
    assert "Nur Test X" in buf.getvalue()
    assert "https://x/rp1" in buf.getvalue()

    saved = os.environ.pop("PERSON_NAME_PRIVATE_KEY", None)
    try:
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            assert reveal.main(["--schema", SCRATCH, "--limit", "5",
                                "--private-key-file", ""]) == 0
        out = buf2.getvalue()
        assert "https://x/rp1" in out and "Nur Test X" not in out
    finally:
        if saved is not None:
            os.environ["PERSON_NAME_PRIVATE_KEY"] = saved


@pytest.mark.integration
def test_live_vocabulary_matches_mode(monkeypatch):
    """Post person-privacy cutover the live vocabulary builds from the
    DECRYPTED Person_meta names (shared reveal key); pre-cutover it built
    from the plaintext columns. Either way it must be non-empty."""
    from src.update import pgPiiMask

    # always pin the SHARED pair — module_keys may still hold an ephemeral
    # key in os.environ, which correctly fails to decrypt shared-key rows
    priv = os.path.expanduser("~/.ris-keys/person_names_private.pem")
    pub = os.path.expanduser("~/.ris-keys/person_names_public.pem")
    if not os.path.exists(priv):
        pytest.skip("live vocabulary is encrypted and the shared reveal key "
                    "is not available in this environment")
    monkeypatch.setenv("PERSON_NAME_PRIVATE_KEY", priv)
    monkeypatch.setenv("PERSON_NAME_PUBLIC_KEY", pub)
    rls._NAME_CACHE["sig"] = None
    with db.get_engine().connect() as c:
        vocab = pgPiiMask.load_vocabulary(c)
    assert len(vocab) > 0
    rls._NAME_CACHE["sig"] = None
