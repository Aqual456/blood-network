import asyncio
import os
from uuid import uuid4

import pytest

from app.services import reservations as svc
from app.services import simulation
from app.workers.main import DirectPublisher, handle, relay_once


async def drain(pub=None):
    while await relay_once(pub or DirectPublisher()):
        pass


async def test_event_exists_only_if_the_change_committed_and_is_projected_once(world, db):
    w = world()
    w.units(1)
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    res = out["reservations"][0]["reservation_id"]
    ev = db.execute("SELECT * FROM bn.outbox_event WHERE entity_id=%s", (res,)).fetchone()
    assert (ev.event_type, ev.published_at, ev.correlation_id) == ("UnitsReserved", None, "test-corr")
    await drain()
    db.execute("UPDATE bn.outbox_event SET published_at=NULL WHERE id=%s", (ev.id,))  # crash before "mark published"
    await drain()
    assert db.execute("SELECT count(*) n FROM bn.activity_feed WHERE event_id=%s", (ev.event_id,)).fetchone().n == 1


async def test_broker_outage_loses_nothing(world, db):
    class Down:
        async def publish(self, rows):
            return set()

    w = world()
    w.units(1)
    await svc.reserve(w.ctx, w.request(), 50)
    with pytest.raises(RuntimeError):
        await relay_once(Down())
    assert db.execute("SELECT min(attempts) a FROM bn.outbox_event WHERE published_at IS NULL").fetchone().a >= 1
    await drain()
    assert db.execute("SELECT count(*) n FROM bn.outbox_event WHERE published_at IS NULL").fetchone().n == 0


@pytest.mark.parametrize("raw", [b"", b"not json", b'{"event_id":"x"}', None])
async def test_poison_message_goes_to_the_dead_letter_path(raw):
    assert await handle("blood.requests", raw, None) == "dead"


async def test_emergency_drill_uses_the_real_engine_and_resets(client, admin, db):
    before = db.execute("SELECT count(*) n FROM bn.blood_unit WHERE status='AVAILABLE'").fetchone().n
    r = await client.post("/ops/simulations", json={"requests": 40, "duration_s": 0, "state": "KA"}, headers=admin)
    assert r.status_code == 202, r.text
    await asyncio.gather(*simulation._tasks)
    s = (await client.get("/ops/simulations", headers=admin)).json()[0]
    assert s["status"] == "FINISHED"
    assert s["result"]["outcomes"].get("ERROR") is None
    assert not any(s["result"]["integrity"].values())
    taken = db.execute("SELECT count(*) n FROM bn.blood_unit WHERE status='AVAILABLE'").fetchone().n
    assert before - taken == s["result"]["units"]["reserved"] > 0
    assert (await client.post("/ops/simulations/reset", headers=admin)).json()["requests_cancelled"] == 40
    assert db.execute("SELECT count(*) n FROM bn.blood_unit WHERE status='AVAILABLE'").fetchone().n == before


async def test_public_api_flow(client, hospital, bank):
    body = {"patient_ref": f"C-{uuid4().hex[:6]}", "abo": "B", "rhd": "POS", "component": "RED_CELLS", "quantity": 1, "severity": "CRITICAL"}
    rid = (await client.post("/requests", json=body, headers=hospital)).json()["id"]
    m = (await client.get(f"/requests/{rid}/matches", headers=hospital)).json()
    assert m["matches"][0]["why"]
    assert (await client.post(f"/requests/{rid}/reserve", headers=hospital)).status_code == 400  # key is mandatory
    h = hospital | {"Idempotency-Key": uuid4().hex}
    a, b = await client.post(f"/requests/{rid}/reserve", headers=h), await client.post(f"/requests/{rid}/reserve", headers=h)
    assert a.json() == b.json()
    assert b.headers["idempotent-replayed"] == "true"
    assert a.json()["reservations"][0]["units"][0]["unit_id"] == m["matches"][0]["unit_id"]  # what you saw is what you get
    page = (await client.get("/requests?limit=2", headers=hospital)).json()
    nxt = (await client.get(f"/requests?limit=2&cursor={page['next_cursor'].replace('+', '%2B')}", headers=hospital)).json()
    assert not {x["id"] for x in page["items"]} & {x["id"] for x in nxt["items"]}


async def test_special_phenotype_goes_to_a_human(client, hospital):
    body = {"patient_ref": "OH-1", "abo": "O", "rhd": "POS", "component": "RED_CELLS", "quantity": 1, "severity": "CRITICAL", "special_phenotype": True}
    rid = (await client.post("/requests", json=body, headers=hospital)).json()["id"]
    assert (await client.get(f"/requests/{rid}/matches", headers=hospital)).json()["matches"] == []
    r = await client.post(f"/requests/{rid}/reserve", headers=hospital | {"Idempotency-Key": uuid4().hex})
    assert (r.status_code, r.json()["code"]) == (409, "manual_review_required")


async def test_worker_survives_a_taken_metrics_port():
    """Regression: a second worker on the same host used to crash on startup."""
    import socket
    import sys

    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))  # noqa: S104 - occupies the port on purpose
        s.listen()
        env = os.environ | {"BN_WORKER_METRICS_PORT": str(s.getsockname()[1])}
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", "app.workers.main", env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        lines = [await asyncio.wait_for(p.stdout.readline(), 15) for _ in range(2)]
        p.terminate()
        assert await asyncio.wait_for(p.wait(), 15) == 0
    assert b"metrics_port_unavailable" in lines[0]
    assert b"worker_started" in lines[1]
