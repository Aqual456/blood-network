import asyncio
from uuid import uuid4

import httpx
import pytest

from app.config import settings
from app.services import messages as M
from app.services import reservations as svc
from app.workers.main import DirectPublisher, relay_once


async def drain():
    while await relay_once(DirectPublisher()):
        pass


@pytest.fixture
def n8n(monkeypatch, db):
    """A stand-in for n8n that records calls. The real one is exercised by labs/messages_live.py."""
    db.execute("DELETE FROM bn.notification")
    monkeypatch.setattr(settings(), "n8n_webhook", "http://n8n/webhook/blood-network")

    class Fake:
        mode, calls = "ok", []

        def __init__(self):
            self.calls = []
            self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

        async def handle(self, req):
            import json

            if self.mode == "down":
                raise httpx.ConnectError("refused")
            if self.mode == "slow":
                raise httpx.ReadTimeout("slow")
            self.calls.append((req.headers["x-bn-key"], json.loads(req.content)))
            return {"ok": httpx.Response(200, json={"ok": True}), "error": httpx.Response(500), "html": httpx.Response(200, text="<html>")}[self.mode]

    return Fake()


def named(w, db, hospital="City Hospital", bank="City Bank"):
    db.execute("UPDATE bn.hospital SET name=%s WHERE id=%s", (hospital, w.hospital))
    db.execute("UPDATE bn.blood_bank SET name=%s WHERE id=%s", (bank, w.banks[0]))
    return w


async def shortage(w):
    """CRITICAL request for 2 with only 1 in stock: bank, hospital and national desk are told."""
    w.units(1)
    await svc.reserve(w.ctx, w.request(qty=2), 50)
    await drain()


def due(db):
    db.execute("UPDATE bn.notification SET next_attempt_at=now() WHERE status IN ('QUEUED','SENDING')")


async def test_the_right_people_are_told_emergencies_first(world, db, n8n):
    await shortage(named(world(), db))
    rows = db.execute("SELECT audience,priority,subject FROM bn.notification ORDER BY audience").fetchall()
    assert [(r.audience, r.priority) for r in rows] == [("BLOOD_BANK", "HIGH"), ("HOSPITAL", "EMERGENCY"), ("NATIONAL", "EMERGENCY")]
    assert await M.dispatch_once(n8n.client, M.Breaker(), batch=2) == 2
    assert {c[1]["priority"] for c in n8n.calls} == {"EMERGENCY"}
    assert n8n.calls[0][0] == settings().n8n_key
    await M.dispatch_once(n8n.client, M.Breaker())
    assert db.execute("SELECT count(*) n FROM bn.notification WHERE status='DELIVERED' AND delivered_at IS NOT NULL").fetchone().n == 3


async def test_redelivered_event_sends_no_second_message(world, db, n8n):
    await shortage(world())
    db.execute("UPDATE bn.outbox_event SET published_at=NULL")
    await drain()
    assert db.execute("SELECT count(*) n FROM bn.notification").fetchone().n == 3


@pytest.mark.parametrize("mode", ["down", "slow"])
async def test_outage_loses_nothing_and_uses_up_no_attempts(world, db, n8n, mode):
    await shortage(world())
    n8n.mode, br = mode, M.Breaker(threshold=3, pause_s=60)
    for _ in range(12):
        due(db)
        await M.dispatch_once(n8n.client, br)
    assert not br.closed()  # it stopped hammering
    rows = db.execute("SELECT status,attempts FROM bn.notification").fetchall()
    assert {(r.status, r.attempts) for r in rows} == {("QUEUED", 0)}
    n8n.mode, br = "ok", M.Breaker()
    due(db)
    await M.dispatch_once(n8n.client, br)
    assert db.execute("SELECT count(*) n FROM bn.notification WHERE status='DELIVERED'").fetchone().n == 3


@pytest.mark.parametrize("mode", ["error", "html"])
async def test_a_message_n8n_keeps_refusing_ends_as_failed_not_forever(world, db, n8n, mode):
    await shortage(world())
    n8n.mode = mode
    for _ in range(M.MAX_ATTEMPTS + 2):
        due(db)
        await M.dispatch_once(n8n.client, M.Breaker())
    rows = db.execute("SELECT status,attempts,last_error FROM bn.notification").fetchall()
    assert {(r.status, r.attempts) for r in rows} == {("FAILED", M.MAX_ATTEMPTS)}
    assert all(r.last_error for r in rows)


async def test_two_dispatchers_never_send_the_same_message(world, db, n8n):
    for _ in range(4):
        await shortage(world())
    await asyncio.gather(*(M.dispatch_once(n8n.client, M.Breaker()) for _ in range(4)))
    ids = [c[1]["id"] for c in n8n.calls]
    assert len(ids) == len(set(ids)) == 12


async def test_crashed_dispatcher_releases_its_messages(world, db, n8n):
    await shortage(world())
    db.execute("UPDATE bn.notification SET status='SENDING',next_attempt_at=now()-interval '1 s'")  # leased, then the process died
    assert await M.dispatch_once(n8n.client, M.Breaker()) == 3


async def test_a_hostile_name_cannot_inject_html_or_headers(world, db, n8n):
    await shortage(named(world(), db, hospital="<img src=x onerror=alert(1)>\r\nBcc: everyone@x.example"))
    await M.dispatch_once(n8n.client, M.Breaker())
    for _, c in n8n.calls:
        assert "<img" not in c["html"]
        assert not {"\r", "\n"} & set(c["subject"])


async def test_noise_is_filtered(world, db, n8n, client, admin):
    from app.services import simulation
    from labs.checks import run_all

    [r async for r in run_all("")]
    await drain()
    # Proving-ground hospitals write to nobody. Only the two alert checks do, and both are marked as drills.
    left = db.execute("SELECT kind,recipient_name,is_simulated FROM bn.notification").fetchall()
    assert [(r.kind, r.recipient_name, r.is_simulated) for r in left] == [("EmergencyBroadcast", "All blood banks, Proving ground", True)] * 2
    db.execute("DELETE FROM bn.notification")
    await client.post("/ops/simulations", json={"requests": 15, "duration_s": 0, "severity": "URGENT"}, headers=admin)
    await asyncio.gather(*simulation._tasks)
    await drain()
    assert db.execute("SELECT count(*) n FROM bn.notification WHERE kind='UnitsReserved'").fetchone().n == 0
    await client.post("/ops/simulations/reset", headers=admin)


async def test_broadcast_and_account_mail(client, admin, hospital, db, n8n):
    b = {"state": "KA", "group": "O-", "message": "Mass casualty near Hubballi. Prepare all O negative red cells."}
    assert (await client.post("/ops/messages/broadcast", json=b, headers=hospital)).status_code == 403
    assert (await client.post("/ops/messages/broadcast", json=b | {"state": "ZZ"}, headers=admin)).status_code == 422
    assert (await client.post("/ops/messages/broadcast", json=b, headers=admin)).status_code == 202
    email = f"{uuid4().hex[:8]}@new.example"
    await client.post("/auth/register", json={"kind": "HOSPITAL", "organisation": "Mail Test", "licence_no": "KA-1234", "contact_name": "Dr Mail", "district_id": 1, "lat": 12.9, "lon": 77.6, "email": email, "password": "correct horse battery"})
    u = next(x for x in (await client.get("/auth/users", headers=admin)).json()["items"] if x["email"] == email)
    await client.patch(f"/auth/users/{u['id']}", json={"status": "ACTIVE"}, headers=admin)
    await drain()
    m = (await client.get("/ops/messages", headers=admin)).json()
    assert [(x["audience"], x["priority"]) for x in m["items"]] == [("USER", "NORMAL"), ("REGION", "EMERGENCY")]
    assert m["items"][0]["recipient_email"] == email
    assert m["links"]["n8n"]
    assert email not in str(db.execute("SELECT payload FROM bn.outbox_event WHERE event_type='AccountDecided'").fetchall())
