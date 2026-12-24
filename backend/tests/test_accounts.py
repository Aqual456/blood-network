import asyncio
from uuid import uuid4

import pytest

from app import deps
from app import security as sec

PW = "correct horse battery"


@pytest.fixture(autouse=True)
def fresh_limits():
    sec._local.clear()


def form(kind="HOSPITAL", **k):
    return {"kind": kind, "organisation": "New Test Organisation", "licence_no": f"KA/{uuid4().hex[:8]}", "contact_name": "Dr A. Tester", "district_id": 1, "lat": 12.9, "lon": 77.6,
            "email": f"{uuid4().hex[:10]}@new.example", "password": PW} | k  # fmt: skip


async def signin(client, email, password=PW):
    r = await client.post("/auth/login", json={"email": email, "password": password})
    client.cookies.clear()
    return r


async def account(client, admin, email, status=None):
    items = (await client.get("/auth/users", params={"status": status} if status else {}, headers=admin)).json()["items"]
    return next((u for u in items if u["email"] == email), None)


async def decide(client, admin, uid, status, note=""):
    return await client.patch(f"/auth/users/{uid}", json={"status": status, "note": note}, headers=admin)


async def test_hospital_signup_to_first_request(client, admin):
    f = form()
    assert (await client.post("/auth/register", json=f)).status_code == 202
    r = await signin(client, f["email"])
    assert (r.status_code, r.json()["code"]) == (403, "account_pending")
    assert (await signin(client, f["email"], "wrong password!")).json()["code"] == "invalid_credentials"  # a stranger learns nothing
    u = await account(client, admin, f["email"], "PENDING")
    assert (u["role"], u["org_name"], u["licence_no"], u["district"]) == ("HOSPITAL", f["organisation"], f["licence_no"], "Bengaluru Urban")
    assert (await decide(client, admin, u["id"], "ACTIVE")).status_code == 200
    s = (await signin(client, f["email"])).json()
    assert (s["user"]["role"], s["user"]["org_name"]) == ("HOSPITAL", f["organisation"])
    h = {"Authorization": f"Bearer {s['access_token']}"}
    body = {"patient_ref": "C-1", "abo": "B", "rhd": "POS", "component": "RED_CELLS", "quantity": 1, "severity": "CRITICAL"}
    assert (await client.post("/requests", json=body, headers=h)).status_code == 201
    assert (await client.get("/inventory/summary", headers=h)).status_code == 403  # got the hospital's rights, not a bank's


async def test_blood_bank_stock_is_offered_only_while_the_account_is_active(client, admin, db):
    f = form("BLOOD_BANK")
    await client.post("/auth/register", json=f)
    bank = lambda: db.execute("SELECT b.* FROM bn.blood_bank b JOIN bn.app_user u ON u.blood_bank_id=b.id WHERE u.email=%s", (f["email"],)).fetchone()  # noqa: E731
    assert (bank().is_operational, bank().is_verified) == (False, False)
    u = await account(client, admin, f["email"])
    await decide(client, admin, u["id"], "ACTIVE")
    assert (bank().is_operational, bank().is_verified) == (True, True)
    h = {"Authorization": f"Bearer {(await signin(client, f['email'])).json()['access_token']}"}
    assert (await client.get("/inventory/summary", headers=h)).status_code == 200
    assert (await decide(client, admin, u["id"], "SUSPENDED", "licence lapsed")).status_code == 200
    assert bank().is_operational is False
    assert (await client.get("/inventory/summary", headers=h)).status_code == 401  # the unexpired token stops working too
    r = await signin(client, f["email"])
    assert r.json()["code"] == "account_suspended"
    assert "licence lapsed" in r.json()["detail"]
    assert (await decide(client, admin, u["id"], "ACTIVE")).status_code == 200


async def test_nobody_can_sign_up_as_administrator(client, db):
    assert (await client.post("/auth/register", json=form("ADMIN"))).status_code == 422
    f = form() | {"role": "ADMIN", "status": "ACTIVE", "is_verified": True}
    assert (await client.post("/auth/register", json=f)).status_code == 202
    u = db.execute("SELECT role,status FROM bn.app_user WHERE email=%s", (f["email"],)).fetchone()
    assert (u.role, u.status) == ("HOSPITAL", "PENDING")


@pytest.mark.parametrize(("change", "code"), [
    ({"password": "short"}, "validation_failed"), ({"password": "aaaaaaaaaaaaaaa"}, "validation_failed"), ({"organisation": "   "}, "validation_failed"),
    ({"licence_no": "<script>"}, "validation_failed"), ({"district_id": 9999}, "unknown_district"), ({"lat": 28.6, "lon": 77.2}, "location_mismatch"), ({"lat": 77.6, "lon": 12.9}, "validation_failed"),
])  # fmt: skip
async def test_bad_signups_are_explained(client, change, code):
    r = await client.post("/auth/register", json=form() | change)
    assert (r.status_code, r.json()["code"]) == (422, code)


async def test_existing_email_is_neither_revealed_nor_changed(client, db):
    r = await client.post("/auth/register", json=form(email="Admin@BloodNet.example"))
    assert (r.status_code, r.json()) == (202, {"status": "pending_approval"})
    assert db.execute("SELECT role FROM bn.app_user WHERE lower(email)='admin@bloodnet.example'").fetchall() == [("ADMIN",)]


async def test_double_click_creates_one_account(client, db):
    f = form()
    rs = await asyncio.gather(*(client.post("/auth/register", json=f) for _ in range(6)))
    assert {r.status_code for r in rs} == {202}
    assert db.execute("SELECT count(*) n FROM bn.app_user WHERE email=%s", (f["email"],)).fetchone().n == 1
    assert db.execute("SELECT count(*) n FROM bn.hospital h WHERE name=%s AND NOT is_verified AND NOT EXISTS (SELECT 1 FROM bn.app_user u WHERE u.hospital_id=h.id)", (f["organisation"],)).fetchone().n == 0


async def test_review_rules(client, admin, hospital, db):
    f = form()
    await client.post("/auth/register", json=f)
    u = await account(client, admin, f["email"])
    assert (await client.get("/auth/users", headers=hospital)).status_code == 403
    assert (await decide(client, hospital, u["id"], "ACTIVE")).status_code == 403
    assert (await decide(client, admin, u["id"], "REJECTED")).status_code == 422  # a reason is required
    rs = await asyncio.gather(*(decide(client, admin, u["id"], "REJECTED", "licence not found") for _ in range(3)))
    assert sorted(r.status_code for r in rs) == [200, 409, 409]
    assert (await decide(client, admin, u["id"], "SUSPENDED", "nonsense")).status_code == 409  # REJECTED -> SUSPENDED is not a step
    assert "licence not found" in (await signin(client, f["email"])).json()["detail"]
    log = db.execute("SELECT action,reason FROM bn.audit_log WHERE entity_id=%s ORDER BY id", (u["id"],)).fetchall()
    assert [tuple(x) for x in log] == [("app_user.registered", None), ("app_user.rejected", "licence not found")]
    me = await account(client, admin, "admin@bloodnet.example")
    assert (await decide(client, admin, me["id"], "SUSPENDED", "oops")).json()["code"] == "own_account"


async def test_administrator_invitation(client, admin, hospital, db):
    email = f"{uuid4().hex[:8]}@ops.example"
    assert (await client.post("/auth/invites", json={"email": email}, headers=hospital)).status_code == 403
    first = (await client.post("/auth/invites", json={"email": email}, headers=admin)).json()["token"]
    token = (await client.post("/auth/invites", json={"email": email}, headers=admin)).json()["token"]
    assert (await client.post("/auth/invites/accept", json={"token": first, "password": PW})).status_code == 410  # replaced
    rs = await asyncio.gather(*(client.post("/auth/invites/accept", json={"token": token, "password": PW}) for _ in range(4)))
    assert sorted(r.status_code for r in rs) == [201, 410, 410, 410]
    s = (await signin(client, email)).json()
    assert s["user"]["role"] == "ADMIN"
    late = (await client.post("/auth/invites", json={"email": "late@ops.example"}, headers=admin)).json()["token"]
    db.execute("UPDATE bn.admin_invite SET expires_at=now()-interval '1 s' WHERE email='late@ops.example'")
    assert (await client.post("/auth/invites/accept", json={"token": late, "password": PW})).status_code == 410
    assert db.execute("SELECT count(*) n FROM bn.admin_invite WHERE encode(token_hash,'escape') LIKE %s", (f"%{token[:12]}%",)).fetchone().n == 0
    deps._status.clear()
