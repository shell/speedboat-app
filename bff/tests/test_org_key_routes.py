import asyncio
import logging
from uuid import UUID

import asyncpg
import httpx
import pytest

from app.auth.identity import Identity
from app.keys.crypto import DEV_KEY_ENCRYPTION_KEY, SecretCipher, key_aad, Sealed
from app.db.seed_dev import seed_dev
from tests.conftest import ACME_ORG, ALICE, BOB
from tests.db_fixtures import TABLES

pytestmark = pytest.mark.db

GLOBEX_ORG = UUID("00000000-0000-0000-0000-0000000000d0")
CAROL = Identity(
    user_id=UUID("00000000-0000-0000-0000-0000000000d1"),
    org_id=GLOBEX_ORG,
    role="member",
    email="carol@globex.test",
    org_name="Globex",
)


def _run(dsn: str, fn):
    async def go():
        conn = await asyncpg.connect(dsn)
        try:
            return await fn(conn)
        finally:
            await conn.close()

    return asyncio.run(go())


@pytest.fixture
def db(migrated_db):
    async def seed(conn):
        await conn.execute(
            "INSERT INTO orgs (id, external_id, name) VALUES ($1,'org_acme','Acme'),($2,'org_globex','Globex')",
            ACME_ORG,
            GLOBEX_ORG,
        )
        for ident, ext in ((ALICE, "alice"), (BOB, "bob"), (CAROL, "carol")):
            await conn.execute(
                "INSERT INTO users (id, external_id, email) VALUES ($1,$2,$3)", ident.user_id, ext, ident.email
            )
            await conn.execute(
                "INSERT INTO memberships (org_id, user_id, role) VALUES ($1,$2,$3)",
                ident.org_id,
                ident.user_id,
                ident.role,
            )

    _run(migrated_db, seed)
    yield migrated_db
    _run(migrated_db, lambda c: c.execute(f"TRUNCATE {TABLES} CASCADE"))


@pytest.fixture
def client_for(make_client, db, app_dsn):
    def _make(identity=ALICE):
        c, _ = make_client(lambda r: httpx.Response(200, json={"data": []}), identity=identity, key=None, database_url=app_dsn)
        return c

    return _make


def _rows(db, where="true"):
    return _run(db, lambda c: c.fetch(f"SELECT * FROM org_api_keys WHERE {where} ORDER BY created_at"))


def test_member_can_read_metadata_not_secret(client_for):
    admin = client_for(ALICE)
    assert admin.put("/api/org/key", json={"name": "Prod", "secret": "psk-abc-defghijk"}).status_code == 200
    member = client_for(BOB)
    r = member.get("/api/org/key")
    assert r.status_code == 200
    key = r.json()["key"]
    assert key["name"] == "Prod" and key["prefix"] == "psk-abc-" and key["last_four"] == "hijk"
    assert key["created_by_email"] == "alice@acme.test"
    assert "secret" not in key and "ciphertext" not in r.text and "defghijk" not in r.text


def test_member_cannot_put_or_delete(client_for):
    member = client_for(BOB)
    r = member.put("/api/org/key", json={"name": "x", "secret": "psk-a-b"})
    assert r.status_code == 403 and r.json()["error"]["type"] == "forbidden"
    r = member.delete("/api/org/key")
    assert r.status_code == 403 and r.json()["error"]["type"] == "forbidden"


def test_admin_replace_revokes_previous(client_for, db):
    c = client_for(ALICE)
    c.put("/api/org/key", json={"name": "one", "secret": "psk-a-one"})
    c.put("/api/org/key", json={"name": "two", "secret": "psk-a-two"})
    rows = _rows(db)
    assert len(rows) == 2
    active = [r for r in rows if r["revoked_at"] is None]
    assert len(active) == 1 and active[0]["name"] == "two"
    assert [r for r in rows if r["revoked_at"] is not None][0]["name"] == "one"


def test_put_trims_whitespace(client_for, db):
    c = client_for(ALICE)
    r = c.put("/api/org/key", json={"name": "k", "secret": "  psk-a-b\n"})
    assert r.status_code == 200 and r.json()["key"]["last_four"] == "-a-b"[-4:]
    row = _rows(db)[0]
    cipher = SecretCipher(DEV_KEY_ENCRYPTION_KEY)
    plain = cipher.decrypt(
        Sealed(row["ciphertext"], row["nonce"], row["kek_version"]), aad=key_aad(row["org_id"], row["id"])
    )
    assert plain == "psk-a-b" and row["last_four"] == "psk-a-b"[-4:] and row["prefix"] == "psk-a-"


def test_put_bad_format_is_400_without_echo(client_for, db):
    c = client_for(ALICE)
    bad = "not-a-key-SUPERSECRETVALUE"
    r = c.put("/api/org/key", json={"name": "k", "secret": bad})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["type"] == "invalid_request" and err["message"] == "Expected a key like psk-<access>-<secret>."
    assert "SUPERSECRETVALUE" not in r.text
    long = "x" * 600
    r = c.put("/api/org/key", json={"name": "k", "secret": long})
    assert r.status_code == 400 and "xxxxx" not in r.text
    assert _rows(db) == []


def test_other_org_sees_no_key(client_for):
    client_for(ALICE).put("/api/org/key", json={"name": "k", "secret": "psk-a-b"})
    carol = client_for(CAROL)
    assert carol.get("/api/org/key").json() == {"key": None}
    r = carol.get("/api/models")
    assert r.status_code == 409 and r.json()["error"]["type"] == "org_key_missing"


def test_active_key_is_used_upstream_then_revoked(client_for):
    c = client_for(ALICE)
    c.put("/api/org/key", json={"name": "k", "secret": "psk-a-b"})
    assert c.get("/api/models").status_code == 200
    assert c.delete("/api/org/key").status_code == 204
    assert c.get("/api/org/key").json() == {"key": None}
    assert c.get("/api/models").status_code == 409


def test_replace_drops_catalog_entry(client_for):
    c = client_for(ALICE)
    dropped = []
    real = c.app.state.catalogs.drop
    c.app.state.catalogs.drop = lambda kid: (dropped.append(kid), real(kid))[1]
    first = c.put("/api/org/key", json={"name": "a", "secret": "psk-a-one"}).json()["key"]["id"]
    assert dropped == []
    c.put("/api/org/key", json={"name": "b", "secret": "psk-a-two"})
    assert dropped == [UUID(first)]
    c.delete("/api/org/key")
    assert len(dropped) == 2


def test_seed_dev_is_idempotent(migrated_db):
    cipher = SecretCipher(DEV_KEY_ENCRYPTION_KEY)

    async def go(conn):
        await seed_dev(conn, cipher)
        await seed_dev(conn, cipher)
        return (
            await conn.fetchval("SELECT count(*) FROM orgs"),
            await conn.fetchval("SELECT count(*) FROM users"),
            await conn.fetch("SELECT k.name, k.prefix, k.revoked_at, u.email FROM org_api_keys k LEFT JOIN users u ON u.id = k.created_by"),
        )

    try:
        orgs, users, keys = _run(migrated_db, go)
    finally:
        _run(migrated_db, lambda c: c.execute(f"TRUNCATE {TABLES} CASCADE"))
    assert orgs == 2 and users == 1
    assert len(keys) == 1 and keys[0]["name"] == "Mock key" and keys[0]["revoked_at"] is None
    assert keys[0]["email"] == "alice@acme.test"


def test_key_secret_never_logged(client_for, caplog):
    c = client_for(ALICE)
    caplog.set_level(logging.DEBUG)
    c.put("/api/org/key", json={"name": "k", "secret": "psk-LOGME-SECRETPART"})
    c.put("/api/org/key", json={"name": "k", "secret": "bad-LOGME2-SECRETPART2"})
    c.get("/api/models")
    text = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    assert "SECRETPART" not in text and "LOGME" not in text


def test_service_scopes_by_org_id_even_without_rls(db, owner_dsn):
    """The BFF's own `org_id = $1` predicate holds when RLS does not apply (owner connection)."""
    from app.keys.service import OrgKeyService
    class _Catalogs:
        def drop(self, key_id):
            pass

    async def go():
        pool = await asyncpg.create_pool(owner_dsn, min_size=1, max_size=2)
        try:
            svc = OrgKeyService(pool, SecretCipher(DEV_KEY_ENCRYPTION_KEY), _Catalogs())
            await svc.replace(ALICE, name="Acme", secret="psk-acme-secretaaaa")
            assert await svc.active(CAROL) is None
            assert await svc.active_secret(CAROL) is None
            await svc.revoke(CAROL)  # must not touch Acme's key
            secret = await svc.active_secret(ALICE)
            assert secret is not None and secret.secret == "psk-acme-secretaaaa"
            await svc.replace(CAROL, name="Globex", secret="psk-globex-secretbbbb")
            assert (await svc.active_secret(ALICE)).secret == "psk-acme-secretaaaa"
            assert (await svc.active_secret(CAROL)).secret == "psk-globex-secretbbbb"
        finally:
            await pool.close()

    asyncio.run(go())
