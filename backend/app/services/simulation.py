"""Emergency simulator. It calls the SAME service functions as the public API: real matching,
real row locks, real events. Only the patients are invented, and every row is tagged."""

import asyncio
import json
import random
import time
from collections import Counter
from uuid import UUID, uuid4

from sqlalchemy import text

from app.db import Ctx, tx
from app.errors import Problem
from app.log import log
from app.services import reservations as svc
from app.services.outbox import emit

GROUPS = [("O", 37), ("B", 32), ("A", 22), ("AB", 9)]  # rough Indian distribution, synthetic use only
COMPONENTS = [("RED_CELLS", 60), ("PLATELETS", 18), ("PLASMA", 14), ("WHOLE_BLOOD", 6), ("CRYO", 2)]
_tasks: set[asyncio.Task] = set()


def pick(rng: random.Random, table):
    return rng.choices([v for v, _ in table], [w for _, w in table])[0]


async def integrity(ctx: Ctx) -> dict:
    async with tx(ctx) as conn:
        return {r.check_name: r.violations for r in (await conn.execute(text("SELECT * FROM bn.integrity_report()"))).all()}


async def start(ctx: Ctx, p: dict) -> UUID:
    sid = uuid4()
    async with tx(ctx) as conn:
        await conn.execute(text("SELECT pg_advisory_xact_lock(4343001)"))  # two clicks, one simulation
        if (await conn.execute(text("SELECT 1 FROM bn.simulation_run WHERE status='RUNNING' AND created_at>now()-interval '5 minutes'"))).scalar():
            raise Problem(409, "simulation_running", "A simulation is already running.")
        hospitals = (await conn.execute(text("""SELECT h.id FROM bn.hospital h JOIN bn.district d ON d.id=h.district_id
              WHERE NOT h.is_test AND h.is_verified AND (CAST(:s AS text) IS NULL OR d.state_code=:s) ORDER BY random() LIMIT 400"""), {"s": p["state"]})).scalars().all()  # fmt: skip
        if not hospitals:
            raise Problem(422, "unknown_region", "No hospitals in that region.")
        await conn.execute(text("INSERT INTO bn.simulation_run (id,params,started_by) VALUES (:i,CAST(:p AS jsonb),CAST(:u AS uuid))"), {"i": sid, "p": json.dumps(p), "u": ctx.user_id})
        await emit(conn, ctx, "SimulationStarted", sid, sid, {**p, "simulated": True})
    t = asyncio.create_task(_run(ctx, sid, p, hospitals))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return sid


async def _run(ctx: Ctx, sid: UUID, p: dict, hospitals: list[UUID]) -> None:
    rng, sem, lat, outcomes, units = random.Random(p.get("seed")), asyncio.Semaphore(12), [], Counter(), Counter()

    async def one(i: int) -> None:
        await asyncio.sleep(p["duration_s"] * i / p["requests"])
        sev = p["severity"] if p["severity"] != "MIXED" else rng.choice(["URGENT", "CRITICAL"])
        body = {"patient_ref": f"SIM-{sid.hex[:6]}-{i:04d}", "abo": pick(rng, GROUPS), "rhd": "NEG" if rng.random() < 0.08 else "POS", "special_phenotype": False,
                "component": pick(rng, COMPONENTS), "quantity": rng.choice([1, 2, 2, 3, 4, 6]), "severity": sev}  # fmt: skip
        hosp = rng.choice(hospitals)
        async with sem:
            try:
                rid = await svc.create_request(ctx, hosp, body, sid)
                t0 = time.perf_counter()
                out, _ = await svc.reserve(ctx, rid, p["radius_km"])
                lat.append((time.perf_counter() - t0) * 1000)
                outcomes[out["status"]] += 1
                units["requested"] += out["requested"]
                units["reserved"] += out["reserved"]
            except Exception as e:  # noqa: BLE001 - one failed request must not stop the drill
                outcomes["ERROR"] += 1
                log.exception("simulation_request_failed", error=type(e).__name__)

    status = "FINISHED"
    result: dict = {}
    try:
        await asyncio.gather(*(one(i) for i in range(p["requests"])))
        lat.sort()
        result = {"outcomes": dict(outcomes), "units": dict(units), "reserve_ms": {f"p{q}": round(lat[min(len(lat) - 1, len(lat) * q // 100)], 1) for q in (50, 95, 99)} if lat else {},
                  "integrity": await integrity(ctx)}  # fmt: skip
    except Exception:  # noqa: BLE001
        status = "FAILED"
        log.exception("simulation_failed")
    async with tx(ctx) as conn:
        await conn.execute(text("UPDATE bn.simulation_run SET status=:s,result=CAST(:r AS jsonb),finished_at=now() WHERE id=:i"), {"s": status, "r": json.dumps(result), "i": sid})
        await emit(conn, ctx, "SimulationFinished", sid, sid, {"simulated": True, "status": status, **result})


async def reset(ctx: Ctx) -> dict:
    """Undo through the normal cancel path, so stock returns lawfully and the audit trail stays."""
    async with tx(ctx) as conn:
        if (await conn.execute(text("SELECT 1 FROM bn.simulation_run WHERE status='RUNNING' AND created_at>now()-interval '5 minutes'"))).scalar():
            raise Problem(409, "simulation_running", "Wait for the running simulation to finish.")
        ids = (await conn.execute(text("SELECT id FROM bn.blood_request WHERE simulation_id IS NOT NULL AND status NOT IN ('CANCELLED','FULFILLED') ORDER BY id"))).scalars().all()
    sem, done, skipped = asyncio.Semaphore(10), 0, 0
    ctx = ctx.because("simulation reset")

    async def one(i):
        nonlocal done, skipped
        async with sem:
            try:
                await svc.cancel_request(ctx, i)
                done += 1
            except Problem:
                skipped += 1

    await asyncio.gather(*(one(i) for i in ids))
    return {"requests_cancelled": done, "skipped_already_dispatched": skipped}
