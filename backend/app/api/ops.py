"""National command centre. Administrators only."""

import asyncio
import json
import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from app.config import settings
from app.db import tx
from app.deps import Admin, AnyUser
from app.errors import Problem
from app.security import allow
from app.services import live, simulation, traffic
from app.services.outbox import emit
from labs import checks
from labs.race import race

router = APIRouter(prefix="/ops", tags=["operations"])
_cache: dict[str, tuple[float, object]] = {}
_locks: dict[str, asyncio.Lock] = {}


async def cached(key: str, ttl: float, fn):
    """Single-flight cache: many open dashboards cost one query per interval."""
    async with _locks.setdefault(key, asyncio.Lock()):
        hit = _cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        val = await fn()
        _cache[key] = (time.monotonic() + ttl, val)
        return val


@router.get("/districts")
async def districts(ctx: AnyUser):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("SELECT id,name,state_code,state_name,ST_Y(centroid::geometry) lat,ST_X(centroid::geometry) lon FROM bn.district ORDER BY state_name,name"))).all()
    return [dict(r._mapping) for r in rows]


@router.get("/overview")
async def overview(ctx: Admin):
    async def q():
        async with tx(ctx) as conn:
            r = (await conn.execute(text("""SELECT
              (SELECT count(*) FROM bn.hospital WHERE NOT is_test AND is_verified) hospitals, (SELECT count(*) FROM bn.blood_bank WHERE NOT is_test AND is_verified) blood_banks,
              (SELECT count(*) FROM bn.blood_bank WHERE NOT is_operational AND NOT is_test AND is_verified) banks_offline,
              (SELECT count(*) FROM bn.blood_unit WHERE status='AVAILABLE' AND expires_at>now() AND blood_bank_id NOT IN (SELECT id FROM bn.blood_bank WHERE is_test)) units_available,
              (SELECT count(*) FROM bn.blood_unit WHERE status='AVAILABLE' AND expires_at BETWEEN now() AND now()+interval '3 days') units_expiring,
              (SELECT count(*) FROM bn.blood_request WHERE status IN ('OPEN','PARTIALLY_RESERVED','RESERVED','UNMET','MANUAL_REVIEW') AND created_at>now()-interval '24 hours') active_requests,
              (SELECT count(*) FROM bn.blood_request WHERE status IN ('PARTIALLY_RESERVED','UNMET') AND created_at>now()-interval '24 hours') short_requests,
              (SELECT count(*) FROM bn.reservation WHERE status='HELD') pending_reservations,
              (SELECT count(*) FROM bn.blood_request WHERE status='FULFILLED' AND created_at>now()-interval '30 days') fulfilled_30d,
              (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM first_reserved_at-created_at)*1000) FROM bn.blood_request
                 WHERE first_reserved_at IS NOT NULL AND created_at>now()-interval '24 hours') median_match_ms,
              (SELECT count(*) FROM bn.outbox_event WHERE published_at IS NULL) outbox_pending"""))).one()  # fmt: skip
        return dict(r._mapping) | {"transport": "kafka" if settings().kafka_bootstrap else "direct"}

    return await cached("overview", 1, q)


@router.get("/map")
async def map_data(ctx: Admin):
    async def q():
        s = settings()
        async with tx(ctx) as conn:
            banks = (await conn.execute(text("""SELECT b.id,b.name,d.name district,d.state_name state,ST_Y(b.location::geometry) lat,ST_X(b.location::geometry) lon,b.is_operational,
                  coalesce(u.n,0) available FROM bn.blood_bank b JOIN bn.district d ON d.id=b.district_id
                  LEFT JOIN (SELECT blood_bank_id,count(*) n FROM bn.blood_unit WHERE status='AVAILABLE' AND expires_at>now() GROUP BY 1) u ON u.blood_bank_id=b.id WHERE NOT b.is_test AND b.is_verified"""))).all()  # fmt: skip
            # Days of cover for red cells: stock on shelf / mean daily demand over 28 days.
            cover = (await conn.execute(text("""WITH stock AS (SELECT b.district_id,u.abo,u.rhd,count(*) n FROM bn.blood_unit u JOIN bn.blood_bank b ON b.id=u.blood_bank_id AND b.is_operational AND NOT b.is_test
                    WHERE u.status='AVAILABLE' AND u.expires_at>now() AND u.component='RED_CELLS' GROUP BY 1,2,3),
                  demand AS (SELECT h.district_id,q.abo,q.rhd,sum(q.quantity)/28.0 d FROM bn.blood_request q JOIN bn.hospital h ON h.id=q.hospital_id
                    WHERE q.component='RED_CELLS' AND q.created_at>now()-interval '28 days' AND q.simulation_id IS NULL GROUP BY 1,2,3)
                  SELECT d.id,d.name,d.state_name state,ST_Y(d.centroid::geometry) lat,ST_X(d.centroid::geometry) lon,m.abo||CASE m.rhd WHEN 'POS' THEN '+' ELSE '-' END grp,
                    coalesce(s.n,0) stock, round(m.d::numeric,2)::float8 daily_demand, round((coalesce(s.n,0)/m.d)::numeric,1)::float8 days_cover
                  FROM demand m JOIN bn.district d ON d.id=m.district_id LEFT JOIN stock s USING (district_id,abo,rhd) ORDER BY days_cover,d.name"""))).all()  # fmt: skip
        cells, worst = [], {}
        for r in cover:
            c = dict(r._mapping)
            c["level"] = "CRITICAL" if r.days_cover < s.cover_critical else "HIGH" if r.days_cover < s.cover_high else "MEDIUM" if r.days_cover < s.cover_medium else "LOW"
            cells.append(c)
            worst.setdefault(r.id, c)
        return {"banks": [dict(b._mapping) for b in banks], "districts": list(worst.values()), "cover": cells,
                "thresholds_days": {"critical": s.cover_critical, "high": s.cover_high, "medium": s.cover_medium}}  # fmt: skip

    return await cached("map", 3, q)


@router.get("/integrity")
async def integrity(ctx: Admin):
    async def q():
        t0 = time.perf_counter()
        checks = await simulation.integrity(ctx)
        return {"checks": checks, "healthy": not any(checks.values()), "took_ms": round((time.perf_counter() - t0) * 1000, 1)}

    return await cached("integrity", 2, q)


@router.get("/feed")
async def feed(ctx: Admin, limit: Annotated[int, Query(ge=1, le=200)] = 60):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text(f"SELECT {live.FEED_COLS} FROM bn.activity_feed ORDER BY id DESC LIMIT :n"), {"n": limit})).all()  # noqa: S608 - constant
    return [live.feed_dict(r) for r in rows]


@router.get("/stream")
async def stream(request: Request, ctx: Admin, last_event_id: Annotated[int | None, Header(alias="Last-Event-ID")] = None):
    async def gen():
        q, seen = live.subscribe(), last_event_id or 0  # subscribe BEFORE the catch-up read: no gap
        try:
            yield "retry: 2000\n\n"
            while last_event_id is not None and (batch := await live.rows_after(seen)):
                for e in batch:
                    seen = e["id"]
                    yield live.sse(e)
            # The access token was checked at connect time only, so end the stream when it would expire.
            end = time.monotonic() + settings().access_ttl_s
            while time.monotonic() < end:
                try:
                    e = await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if e is None:
                    return
                if e["id"] > seen:
                    seen = e["id"]
                    yield live.sse(e)
        finally:
            live.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.get("/audit")
async def audit(ctx: Admin, entity_id: Annotated[str | None, Query(pattern=r"^[0-9a-fA-F-]{36}$")] = None, correlation_id: str | None = None, before: int | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""SELECT id,occurred_at,actor_id,actor_role,action,entity,entity_id,old_value,new_value,request_id,correlation_id,reason FROM bn.audit_log
              WHERE (CAST(:e AS uuid) IS NULL OR entity_id=CAST(:e AS uuid)) AND (CAST(:c AS text) IS NULL OR correlation_id=:c) AND (CAST(:b AS bigint) IS NULL OR id<:b)
              ORDER BY occurred_at DESC,id DESC LIMIT :n"""), {"e": entity_id, "c": correlation_id, "b": before, "n": limit})).all()  # fmt: skip
    return [dict(r._mapping) for r in rows]


@router.get("/messages")
async def messages(ctx: Admin, limit: Annotated[int, Query(ge=1, le=200)] = 60):
    async def q():
        async with tx(ctx) as conn:
            rows = (await conn.execute(text("""SELECT seq,id,audience,priority,kind,recipient_name,recipient_email,subject,body,is_simulated,status,attempts,last_error,created_at,delivered_at,
                    round(extract(epoch FROM delivered_at-created_at)*1000)::int AS took_ms FROM bn.notification ORDER BY seq DESC LIMIT :n"""), {"n": limit})).all()  # fmt: skip
            s = (await conn.execute(text("""SELECT count(*) FILTER (WHERE status='DELIVERED') delivered,count(*) FILTER (WHERE status IN ('QUEUED','SENDING')) waiting,count(*) FILTER (WHERE status='FAILED') failed,
                    count(*) FILTER (WHERE priority='EMERGENCY') emergencies,percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM delivered_at-created_at)*1000) FILTER (WHERE delivered_at IS NOT NULL) median_ms,
                    max(last_error) FILTER (WHERE status IN ('QUEUED','SENDING')) AS waiting_because FROM bn.notification WHERE created_at>now()-interval '24 hours'"""))).one()  # fmt: skip
        c = settings()
        return {"items": [dict(r._mapping) for r in rows], "stats": dict(s._mapping), "via_n8n": bool(c.n8n_webhook), "links": {"n8n": f"{c.n8n_url}/workflow/bloodnetwork0001", "inbox": c.inbox_url} if c.n8n_webhook else None}

    return await cached(f"messages{limit}", 0.7, q)


class Broadcast(BaseModel):
    state: str = Field(pattern="^[A-Z]{2}$")
    group: Literal["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]


@router.post("/messages/broadcast", status_code=202)
async def broadcast(body: Broadcast, ctx: Admin):
    if not await allow(f"broadcast:{ctx.user_id}", 10):
        raise Problem(429, "rate_limited", "Too many broadcasts. Wait a minute.", {"Retry-After": "60"})
    i = uuid4()
    async with tx(ctx) as conn:
        region = (await conn.execute(text("SELECT min(state_name) FROM bn.district WHERE state_code=:s"), {"s": body.state})).scalar()
        if region is None:
            raise Problem(422, "unknown_region", "Choose a state from the list.")
        await emit(conn, ctx, "EmergencyBroadcast", i, i, {"region": region, "group": body.group, "message": body.message, "simulated": False})
        await conn.execute(text("SELECT bn.audit_access('broadcast.sent','broadcast',:i)"), {"i": i})
    return {"id": i}


class Drill(BaseModel):
    requests: int = Field(40, ge=1, le=300)
    severity: Literal["URGENT", "CRITICAL", "MIXED"] = "CRITICAL"
    state: str | None = Field(None, pattern="^[A-Z]{2}$")
    duration_s: float = Field(10, ge=0, le=60)
    radius_km: float = Field(120, gt=0, le=500)


@router.post("/simulations", status_code=202)
async def simulate(body: Drill, ctx: Admin):
    return {"simulation_id": await simulation.start(ctx, body.model_dump())}


@router.get("/simulations")
async def simulations(ctx: Admin):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("SELECT id,params,status,result,created_at,finished_at FROM bn.simulation_run ORDER BY created_at DESC LIMIT 10"))).all()
    return [dict(r._mapping) for r in rows]


@router.post("/simulations/reset")
async def reset(ctx: Admin):
    await traffic.stop()
    return await simulation.reset(ctx)


class Race(BaseModel):
    contenders: int = Field(300, ge=2, le=1000)
    units: int = Field(60, ge=1, le=1000)


_race = asyncio.Lock()


@router.post("/labs/race")
async def run_race(body: Race, ctx: Admin):
    async with _race:
        return {"naive": await race("naive", body.contenders, body.units), "safe": await race("safe", body.contenders, body.units)}


class Traffic(BaseModel):
    per_minute: int = Field(ge=0, le=600, description="0 stops the stream")


@router.get("/traffic")
async def traffic_status(ctx: Admin):
    return traffic.status()


@router.post("/traffic")
async def set_traffic(body: Traffic, ctx: Admin):
    await (traffic.start(ctx, body.per_minute) if body.per_minute else traffic.stop())
    return traffic.status()


@router.get("/pulse")
async def pulse(ctx: Admin):
    """The last 60 complete seconds, straight from the request table."""

    async def q():
        async with tx(ctx) as conn:
            rows = (await conn.execute(text("""WITH s AS (SELECT generate_series(date_trunc('second',now())-interval '60 s', date_trunc('second',now())-interval '1 s', interval '1 s') sec)
                  SELECT s.sec, count(q.id) requests, count(q.id) FILTER (WHERE q.status IN ('UNMET','PARTIALLY_RESERVED')) short,
                         percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM q.first_reserved_at-q.created_at)*1000) FILTER (WHERE q.first_reserved_at IS NOT NULL) match_ms
                    FROM s LEFT JOIN bn.blood_request q ON q.created_at>=s.sec AND q.created_at<s.sec+interval '1 s' AND q.created_at>now()-interval '62 s' GROUP BY 1 ORDER BY 1"""))).all()  # fmt: skip
        return [{"t": r.sec, "requests": r.requests, "short": r.short, "match_ms": round(r.match_ms, 1) if r.match_ms is not None else None} for r in rows]

    return await cached("pulse", 0.8, q)


@router.get("/checks")
async def list_checks(ctx: Admin):
    return checks.catalogue()


_checks = asyncio.Lock()


@router.post("/checks")
async def run_checks(ctx: Admin):
    """Runs every edge case and streams each result as one JSON line."""
    if _checks.locked():
        raise Problem(409, "checks_running", "The checks are already running.")

    async def gen():
        async with _checks:
            async for r in checks.run_all(ctx.user_id):
                yield json.dumps(r) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})
