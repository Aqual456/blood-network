"""Continuous synthetic traffic through the real services: new requests, banks confirming and
dispatching, hospitals receiving, and donations that replace what is used. One stream per API
process; it stops by itself so a forgotten browser tab cannot run for days."""

import asyncio
import json
import random
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text

from app.db import Ctx, tx
from app.domain.compatibility import SHELF_LIFE_DAYS
from app.log import log
from app.services import reservations as svc
from app.services.outbox import emit
from app.services.simulation import COMPONENTS, GROUPS, pick

MAX_S = 15 * 60
_task: asyncio.Task | None = None
_state = {"per_minute": 0, "started": 0.0, "requests": 0, "errors": 0}
NEXT = {"HELD": "CONFIRMED", "CONFIRMED": "DISPATCHED", "DISPATCHED": "RECEIVED"}


def status() -> dict:
    on = _task is not None and not _task.done()
    return {"running": on, "per_minute": _state["per_minute"] if on else 0, "requests": _state["requests"], "errors": _state["errors"],
            "stops_in_s": max(0, round(MAX_S - (time.monotonic() - _state["started"]))) if on else 0}  # fmt: skip


async def stop() -> None:
    global _task
    if _task and not _task.done():
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)
    _task = None


async def start(ctx: Ctx, per_minute: int) -> None:
    global _task
    await stop()
    sid = uuid4()
    async with tx(ctx) as conn:
        await conn.execute(text("INSERT INTO bn.simulation_run (id,params,status,started_by) VALUES (:i,CAST(:p AS jsonb),'TRAFFIC',CAST(:u AS uuid))"),
                           {"i": sid, "p": json.dumps({"kind": "traffic", "per_minute": per_minute}), "u": ctx.user_id})  # fmt: skip
    _state.update(per_minute=per_minute, started=time.monotonic(), requests=0, errors=0)
    _task = asyncio.create_task(_run(ctx, sid, per_minute))


async def donate(ctx: Ctx, group: tuple[str, str], component: str, n: int) -> None:
    """A donation arrives at a random bank and is registered as that bank."""
    async with tx(ctx) as conn:
        b = (await conn.execute(text("SELECT id,name,ST_Y(location::geometry) lat,ST_X(location::geometry) lon FROM bn.blood_bank WHERE is_operational AND NOT is_test AND is_verified ORDER BY random() LIMIT 1"))).one()
    bank = Ctx(role="BLOOD_BANK", org_id=str(b.id), correlation_id=ctx.correlation_id, reason="live traffic")
    at = datetime.now(UTC) - timedelta(minutes=5)
    async with tx(bank) as conn:
        await conn.execute(text("""INSERT INTO bn.blood_unit (blood_bank_id,unit_no,batch_no,abo,rhd,component,collected_at,expires_at) VALUES (:b,:u,'LIVE',CAST(:a AS bn.abo_group),CAST(:r AS bn.rhd_type),CAST(:c AS bn.component_type),:t,:e)"""),
                           [{"b": b.id, "u": f"L-{uuid4().hex[:12]}", "a": group[0], "r": group[1], "c": component, "t": at, "e": at + timedelta(days=SHELF_LIFE_DAYS[component])} for _ in range(n)])  # fmt: skip
        await emit(conn, bank, "UnitsRegistered", b.id, b.id, {"bank": b.name, "bank_lat": b.lat, "bank_lon": b.lon, "units": n, "component": component, "group": group[0] + ("+" if group[1] == "POS" else "-"), "simulated": True})


async def _run(ctx: Ctx, sid, per_minute: int) -> None:
    async with tx(ctx) as conn:
        hospitals = (await conn.execute(text("SELECT id FROM bn.hospital WHERE NOT is_test AND is_verified"))).scalars().all()
    sem, one_at_a_time, jobs = asyncio.Semaphore(8), asyncio.Lock(), set()

    async def guard(coro) -> None:
        async with sem:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - e.g. a user cancelled it first
                _state["errors"] += 1
                log.warning("traffic_step_failed", error=f"{type(e).__name__}: {e}"[:200])

    async def request() -> None:
        body = {"patient_ref": f"LIVE-{uuid4().hex[:8]}", "abo": pick(random, GROUPS), "rhd": "NEG" if random.random() < 0.08 else "POS", "special_phenotype": False,
                "component": pick(random, COMPONENTS), "quantity": random.choice([1, 1, 2, 2, 3]), "severity": random.choice(["ROUTINE", "URGENT", "CRITICAL"])}  # fmt: skip
        rid = await svc.create_request(ctx, random.choice(hospitals), body, sid)
        out, _ = await svc.reserve(ctx, rid, 120)
        _state["requests"] += 1
        if out["reserved"]:
            await donate(ctx, (body["abo"], body["rhd"]), body["component"], out["reserved"])

    async def advance() -> None:
        async with one_at_a_time:  # otherwise two steps pick the same reservation and one is refused
            await _advance()

    async def _advance() -> None:
        async with tx(ctx) as conn:
            r = (await conn.execute(text("""SELECT s.id,s.status FROM bn.reservation s JOIN bn.blood_request q ON q.id=s.request_id
                  WHERE q.simulation_id=:s AND s.status IN ('HELD','CONFIRMED','DISPATCHED') AND s.updated_at<now()-interval '2 seconds' ORDER BY s.updated_at LIMIT 1"""), {"s": sid})).one_or_none()  # fmt: skip
        if r:
            await svc.transition(ctx.because("live traffic"), r.id, NEXT[r.status])

    open_ = True

    def spawn(step) -> None:
        if not open_:  # a step scheduled before stop() must not run after it
            return
        t = asyncio.create_task(guard(step()))
        jobs.add(t)
        t.add_done_callback(jobs.discard)

    try:
        while time.monotonic() - _state["started"] < MAX_S:
            if len(jobs) < 60:  # shed load rather than queue without limit
                spawn(request)
                for i in range(4):  # one request makes about 1.3 reservations of three steps each
                    asyncio.get_running_loop().call_later(0.1 * i, spawn, advance)
            await asyncio.sleep(random.expovariate(per_minute / 60))  # arrivals are random, like real ones
    finally:
        open_ = False
        for t in list(jobs):
            t.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
