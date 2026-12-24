from uuid import uuid4

import jwt
import psycopg
import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import text

from app import security as sec
from app.config import Settings, settings
from app.db import Ctx, tx
from app.services import reservations as svc

NEW = {"patient_ref": "CASE-1", "abo": "O", "rhd": "POS", "component": "RED_CELLS", "quantity": 1, "severity": "URGENT"}


async def test_roles_are_enforced_by_the_backend(client, hospital, bank, admin):
    assert (await client.get("/requests")).status_code == 401
    assert (await client.get("/ops/overview", headers=hospital)).status_code == 403
    assert (await client.get("/ops/audit", headers=bank)).status_code == 403
    assert (await client.post("/requests", json=NEW, headers=bank)).status_code == 403
    assert (await client.get("/donors", headers=hospital)).status_code == 403
    assert (await client.get("/ops/overview", headers=admin)).status_code == 200


async def test_forged_and_expired_tokens(client):
    claims = {"sub": str(uuid4()), "role": "ADMIN", "org": "", "sid": "x", "exp": 9999999999, "iss": "blood-network", "aud": "bn-api"}
    for tok in (jwt.encode(claims, "wrong-secret-wrong-secret-wrong-secret", "HS256"), jwt.encode(claims, None, "none"), jwt.encode(claims | {"exp": 1}, settings().jwt_secret, "HS256")):
        assert (await client.get("/ops/overview", headers={"Authorization": f"Bearer {tok}"})).status_code == 401


async def test_a_hospital_cannot_see_or_touch_another_hospitals_request(world, client, hospital):
    w = world()
    w.units(1)
    rid = w.request()
    assert (await client.get(f"/requests/{rid}/matches", headers=hospital)).status_code == 404
    r = await client.post(f"/requests/{rid}/reserve", headers=hospital | {"Idempotency-Key": uuid4().hex})
    assert r.status_code == 404
    assert (await client.post(f"/requests/{rid}/cancel", headers=hospital)).status_code == 404


async def test_a_bank_cannot_move_another_banks_reservation(world, client, bank):
    w = world()
    w.units(1)
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    r = await client.post(f"/reservations/{out['reservations'][0]['reservation_id']}/transition", json={"to": "CONFIRMED"}, headers=bank)
    assert r.status_code == 404


async def test_rls_holds_even_for_a_query_with_no_where_clause(world):
    a, b = world(), world()
    a.units(2)
    b.units(3)
    await svc.reserve(a.ctx, a.request(), 50)
    b.request()
    async with tx(a.ctx) as c:
        assert set((await c.execute(text("SELECT DISTINCT hospital_id FROM bn.blood_request"))).scalars()) == {a.hospital}
        assert (await c.execute(text("SELECT count(*) FROM bn.blood_unit"))).scalar() == 1  # only the one reserved for it
        assert (await c.execute(text("SELECT count(*) FROM bn.donor"))).scalar() == 0
    async with tx(b.bank_ctx) as c:
        assert set((await c.execute(text("SELECT DISTINCT blood_bank_id FROM bn.blood_unit"))).scalars()) == {b.banks[0]}
    async with tx(Ctx(role="")) as c:  # no identity: no rows
        for t in ("blood_unit", "blood_request", "reservation", "donor", "audit_log"):
            assert (await c.execute(text(f"SELECT count(*) FROM bn.{t}"))).scalar() == 0


@pytest.mark.parametrize("sql", [
    "UPDATE bn.audit_log SET reason='x'", "DELETE FROM bn.audit_log", "TRUNCATE bn.audit_log", "DELETE FROM bn.blood_unit",
    "INSERT INTO bn.reservation_unit SELECT gen_random_uuid(),id,'IDENTICAL',1 FROM bn.blood_unit LIMIT 1",
    "UPDATE bn.blood_request SET reserved_quantity=0", "UPDATE bn.app_user SET role='ADMIN'", "ALTER TABLE bn.blood_unit DISABLE ROW LEVEL SECURITY",
])  # fmt: skip
def test_the_application_role_cannot_rewrite_history(sql):
    with psycopg.connect(settings().dsn) as c:
        c.execute("SELECT set_config('bn.role','ADMIN',true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql)


async def test_sql_injection_is_data_not_code(client, hospital, admin):
    evil = "x'; DROP TABLE bn.blood_unit;--"
    assert (await client.post("/requests", json=NEW | {"patient_ref": evil}, headers=hospital)).status_code == 422
    assert (await client.get("/ops/audit", params={"correlation_id": evil}, headers=admin)).json() == []


async def test_validation_errors_never_echo_input(client):
    r = await client.post("/auth/register", json={"email": "a@b.example", "password": "short-secret"[:8], "kind": "HOSPITAL"})
    assert r.status_code == 422
    assert "short-se" not in r.text


async def test_body_limit(client, hospital):
    r = await client.post("/requests", content=b"{" + b" " * 70_000, headers=hospital | {"content-type": "application/json"})
    assert r.status_code == 413


async def test_refresh_rotation_and_theft_detection(client):
    r = await client.post("/auth/login", json={"email": "bank@bloodnet.example", "password": "Demo-Bl00d-Network"})
    old = r.cookies["bn_refresh"]
    assert "HttpOnly" in r.headers["set-cookie"]
    client.cookies.clear()

    async def use(tok):
        x = await client.post("/auth/refresh", headers={"Cookie": f"bn_refresh={tok}"})
        client.cookies.clear()
        return x

    r2 = await use(old)
    assert r2.status_code == 200
    new = r2.cookies["bn_refresh"]
    assert (await use(old)).status_code == 401  # replay of a used token
    assert (await use(new)).status_code == 401  # so the thief's and the victim's sessions both end


async def test_login_is_rate_limited(client):
    codes = [(await client.post("/auth/login", json={"email": "victim@x.example", "password": "nope"})).status_code for _ in range(10)]
    assert codes == [401] * 8 + [429] * 2


# ---- encryption ----
def test_ciphertext_is_bound_to_its_row_and_tamper_evident():
    ct, nonce, kid = sec.encrypt_field("+910000012345", "donor-1")
    assert b"12345" not in ct
    assert sec.decrypt_field(ct, nonce, kid, "donor-1") == "+910000012345"
    with pytest.raises(InvalidTag):
        sec.decrypt_field(ct, nonce, kid, "donor-2")  # copied onto another donor
    with pytest.raises(InvalidTag):
        sec.decrypt_field(bytes([ct[0] ^ 1]) + ct[1:], nonce, kid, "donor-1")


def test_key_rotation(monkeypatch):
    ct, nonce, kid = sec.encrypt_field("p", "d")
    old = settings().pii_keys
    monkeypatch.setattr(settings(), "pii_keys", "k2:" + "QUFB" * 10 + "QUE=," + old)
    assert sec.encrypt_field("p", "d")[2] == "k2"
    assert sec.decrypt_field(ct, nonce, kid, "d") == "p"


async def test_phone_is_masked_and_revealing_it_is_audited(client, bank, db):
    d = (await client.get("/donors", headers=bank)).json()[0]
    assert "•" in d["phone"]
    full = (await client.post(f"/donors/{d['id']}/reveal-phone", headers=bank)).json()["phone"]
    assert full.startswith("+9100000")
    assert full.endswith(d["phone"][-2:])
    assert db.execute("SELECT actor_role FROM bn.audit_log WHERE entity_id=%s AND action='donor.phone_revealed'", (d["id"],)).fetchone().actor_role == "BLOOD_BANK"


def test_production_refuses_development_secrets():
    with pytest.raises(RuntimeError):
        Settings(env="production").check()
