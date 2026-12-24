import asyncio

import pytest
from sqlalchemy import text

from app.services import reservations as svc
from labs.checks import CHECKS, run_all


async def test_every_live_check_passes_twice(db):
    """Twice, because the second run reuses the same test organisations."""
    for _ in range(2):
        res = [r async for r in run_all("") if r["state"] != "running"]
        assert len(res) == len(CHECKS) == 23
        assert [r for r in res if r["state"] == "failed"] == []
    left = db.execute("SELECT count(*) n FROM bn.blood_unit u JOIN bn.blood_bank b ON b.id=u.blood_bank_id WHERE b.is_test AND u.status IN ('AVAILABLE','RESERVED')").fetchone().n
    assert left == 0


async def test_a_broken_engine_is_reported_as_failed(monkeypatch):
    """The checks must be able to fail: make the engine ignore the owner of a request."""
    real = svc.reserve

    async def leaky(ctx, *a, **k):
        from dataclasses import replace

        return await real(replace(ctx, role="ADMIN"), *a, **k)

    monkeypatch.setattr(svc, "reserve", leaky)
    failed = [r["id"] for r in [x async for x in run_all("")] if r["state"] == "failed"]
    assert [CHECKS[i][3].__name__ for i in failed] == ["tenant"]


async def test_message_checks_can_fail(monkeypatch, db):
    """Without escaping and without duplicate detection, exactly the matching checks must fail."""
    from app.services import messages as M
    from app.workers import projector

    n = iter(range(10**6))

    async def forgetful(conn, env):
        for _ in range(2):
            await conn.execute(text("INSERT INTO bn.notification (event_id,audience,priority,kind,recipient_name,recipient_email,subject,body,is_simulated,status) VALUES (:e,'REGION','NORMAL','x',:r,'x@x.example','s',:b,true,'IN_APP')"),
                               {"e": env.event_id, "r": str(next(n)), "b": env.payload.get("message", "-")})  # fmt: skip

    monkeypatch.setattr(M.html, "escape", lambda s: s)
    failed = [CHECKS[r["id"]][3].__name__ for r in [x async for x in run_all("")] if r["state"] == "failed"]
    assert failed == ["hostile_message"]
    monkeypatch.undo()
    monkeypatch.setattr(projector.messages, "store", forgetful)
    failed = [CHECKS[r["id"]][3].__name__ for r in [x async for x in run_all("")] if r["state"] == "failed"]
    assert "one_alert" in failed
    db.execute("DELETE FROM bn.notification")


async def test_live_traffic_runs_and_stops(client, admin, db):
    r = await client.post("/ops/traffic", json={"per_minute": 600}, headers=admin)
    assert r.json()["running"]
    await asyncio.sleep(4)
    p = (await client.get("/ops/pulse", headers=admin)).json()
    assert len(p) == 60
    assert sum(x["requests"] for x in p) > 5
    s = (await client.post("/ops/traffic", json={"per_minute": 0}, headers=admin)).json()
    assert (s["running"], s["errors"]) == (False, 0)
    assert db.execute("SELECT count(*) n FROM bn.reservation WHERE status<>'HELD' AND created_at>now()-interval '6 s'").fetchone().n > 0
    assert (await client.post("/ops/simulations/reset", headers=admin)).status_code == 200  # leave no simulated requests behind


@pytest.mark.parametrize("path", ["/ops/traffic", "/ops/checks", "/ops/pulse"])
async def test_only_administrators(client, hospital, path):
    assert (await client.get(path, headers=hospital)).status_code == 403
