"""Request and reservation use cases. Each public function is ONE database transaction."""

import hashlib
import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings
from app.db import Ctx, tx
from app.errors import Problem
from app.metrics import CLAIM_TIME, CLAIMS
from app.services.outbox import emit
from app.services.retry import with_retry

EVENT_FOR = {"CONFIRMED": "ReservationConfirmed", "CANCELLED": "ReservationCancelled", "EXPIRED": "ReservationExpired",
             "DISPATCHED": "ReservationDispatched", "RECEIVED": "ReservationReceived"}  # fmt: skip

_REQ_INFO = text("""
  SELECT q.*, h.name AS hospital_name, d.name AS district, d.state_name AS state,
         ST_Y(h.location::geometry) AS lat, ST_X(h.location::geometry) AS lon
    FROM bn.blood_request q JOIN bn.hospital h ON h.id=q.hospital_id JOIN bn.district d ON d.id=h.district_id WHERE q.id=:id""")


def _brief(q) -> dict:
    return {"request_id": q.id, "hospital": q.hospital_name, "district": q.district, "state": q.state, "lat": q.lat, "lon": q.lon,
            "group": f"{q.abo}{'+' if q.rhd == 'POS' else '-'}", "component": q.component, "quantity": q.quantity,
            "severity": q.severity, "simulated": q.simulation_id is not None}  # fmt: skip


async def _insert_request(conn: AsyncConnection, ctx: Ctx, hospital_id: UUID, b: dict, simulation_id: UUID | None):
    rid = uuid4()
    await conn.execute(
        text("""INSERT INTO bn.blood_request (id,hospital_id,patient_ref,abo,rhd,special_phenotype,component,quantity,severity,simulation_id,status)
                VALUES (:id,:h,:patient_ref,CAST(:abo AS bn.abo_group),CAST(:rhd AS bn.rhd_type),:special_phenotype,CAST(:component AS bn.component_type),
                        :quantity,CAST(:severity AS bn.severity),:sim,CASE WHEN :special_phenotype THEN 'MANUAL_REVIEW' ELSE 'OPEN' END::bn.request_status)"""),
        {**b, "id": rid, "h": hospital_id, "sim": simulation_id},
    )
    q = (await conn.execute(_REQ_INFO, {"id": rid})).one()
    await emit(conn, ctx, "RequestCreated", rid, rid, _brief(q))
    if b["special_phenotype"]:
        await emit(conn, ctx, "RequestNeedsReview", rid, rid, _brief(q))
    return q


async def create_request(ctx: Ctx, hospital_id: UUID, body: dict, simulation_id: UUID | None = None) -> UUID:
    async with tx(ctx) as conn:
        return (await _insert_request(conn, ctx, hospital_id, body, simulation_id)).id


async def _claim(conn: AsyncConnection, ctx: Ctx, request_id: UUID, radius_km: float) -> dict:
    rows = (
        await conn.execute(
            text("""SELECT c.*, b.name AS bank_name, ST_Y(b.location::geometry) AS lat, ST_X(b.location::geometry) AS lon, u.abo, u.rhd, u.unit_no
                      FROM bn.claim_units(:id,:r,make_interval(mins=>:hold)) c JOIN bn.blood_bank b ON b.id=c.blood_bank_id
                      LEFT JOIN bn.blood_unit u ON u.id=c.unit_id ORDER BY c.distance_m,c.expires_at"""),
            {"id": request_id, "r": radius_km * 1000, "hold": settings().hold_minutes},
        )
    ).all()
    q = (await conn.execute(_REQ_INFO, {"id": request_id})).one()
    by_res: dict[UUID, dict] = {}
    for r in rows:
        g = by_res.setdefault(r.reservation_id, {"reservation_id": r.reservation_id, "blood_bank_id": r.blood_bank_id, "blood_bank": r.bank_name,
                                                 "distance_km": round(r.distance_m / 1000, 1), "lat": r.lat, "lon": r.lon, "units": []})  # fmt: skip
        g["units"].append({"unit_id": r.unit_id, "unit_no": r.unit_no, "group": f"{r.abo}{'+' if r.rhd == 'POS' else '-'}",
                           "verdict": r.verdict, "expires_at": r.expires_at})  # fmt: skip
    for g in by_res.values():
        await emit(conn, ctx, "UnitsReserved", g["reservation_id"], g["reservation_id"],
                   {**_brief(q), "bank": g["blood_bank"], "bank_lat": g["lat"], "bank_lon": g["lon"], "units": len(g["units"]), "distance_km": g["distance_km"]})  # fmt: skip
    if q.status in ("UNMET", "PARTIALLY_RESERVED"):
        await emit(conn, ctx, "RequestUnmet", request_id, request_id, {**_brief(q), "short_by": q.quantity - q.reserved_quantity - q.fulfilled_quantity})
    return {"request_id": request_id, "status": q.status, "requested": q.quantity, "reserved": q.reserved_quantity,
            "fulfilled": q.fulfilled_quantity, "newly_reserved": len(rows), "reservations": list(by_res.values())}  # fmt: skip


async def reserve(ctx: Ctx, request_id: UUID, radius_km: float, idem_key: str | None = None) -> tuple[dict, bool]:
    """Match and reserve atomically. Returns (response, replayed)."""

    async def run() -> tuple[dict, bool]:
        async with tx(ctx) as conn:
            scope = UUID(ctx.user_id) if ctx.user_id else request_id
            if idem_key:
                fp = hashlib.sha256(f"reserve|{request_id}|{radius_km}".encode()).hexdigest()
                # A concurrent duplicate BLOCKS here on the primary key until the first commits or rolls back.
                first = (await conn.execute(text("INSERT INTO bn.idempotency_key (scope,key,request_hash) VALUES (:s,:k,:h) ON CONFLICT DO NOTHING RETURNING 1"),
                                            {"s": scope, "k": idem_key, "h": fp})).scalar()  # fmt: skip
                if not first:
                    row = (await conn.execute(text("SELECT request_hash,response FROM bn.idempotency_key WHERE scope=:s AND key=:k"), {"s": scope, "k": idem_key})).one()
                    if row.request_hash != fp:
                        raise Problem(422, "idempotency_key_reused", "This Idempotency-Key was used for a different request.")
                    return row.response, True
            out = json.loads(json.dumps(await _claim(conn, ctx, request_id, radius_km), default=str))
            if idem_key:  # same transaction: the stored answer and the reservation commit together
                await conn.execute(text("UPDATE bn.idempotency_key SET response=CAST(:r AS jsonb) WHERE scope=:s AND key=:k"),
                                   {"r": json.dumps(out), "s": scope, "k": idem_key})  # fmt: skip
            return out, False

    with CLAIM_TIME.time():
        out, replayed = await with_retry(run)
    if not replayed:
        CLAIMS.labels(out["status"]).inc()
    return out, replayed


async def _transition(conn: AsyncConnection, ctx: Ctx, reservation_id: UUID, to: str) -> dict:
    r = (await conn.execute(text("SELECT * FROM bn.transition_reservation(:id,CAST(:to AS bn.reservation_status))"), {"id": reservation_id, "to": to})).one()
    bank = (await conn.execute(text("SELECT name,ST_Y(location::geometry) lat,ST_X(location::geometry) lon FROM bn.blood_bank WHERE id=:b"), {"b": r.blood_bank_id})).one()
    hosp = (await conn.execute(text("SELECT h.name,d.name district,d.state_name state FROM bn.hospital h JOIN bn.district d ON d.id=h.district_id WHERE h.id=:h"), {"h": r.hospital_id})).one()
    await emit(conn, ctx, EVENT_FOR[to], reservation_id, reservation_id,
               {"request_id": r.request_id, "bank": bank.name, "bank_lat": bank.lat, "bank_lon": bank.lon, "hospital": hosp.name, "district": hosp.district,
                "state": hosp.state, "units": len(r.unit_ids), "simulated": r.simulation_id is not None, "reason": ctx.reason})  # fmt: skip
    return {"reservation_id": reservation_id, "status": to, "units": len(r.unit_ids)}


async def transition(ctx: Ctx, reservation_id: UUID, to: str) -> dict:
    async def run():
        async with tx(ctx) as conn:
            return await _transition(conn, ctx, reservation_id, to)

    return await with_retry(run)


async def cancel_request(ctx: Ctx, request_id: UUID) -> dict:
    async def run():
        async with tx(ctx) as conn:
            q = (await conn.execute(text("SELECT id,status FROM bn.blood_request WHERE id=:id FOR UPDATE"), {"id": request_id})).one_or_none()
            if q is None:
                raise Problem(404, "not_found", "Request not found.")
            if q.status in ("CANCELLED", "FULFILLED"):
                raise Problem(409, "invalid_state", f"Request is already {q.status}.")
            live = (await conn.execute(text("SELECT id,status FROM bn.reservation WHERE request_id=:id AND status IN ('HELD','CONFIRMED','DISPATCHED') ORDER BY id"), {"id": request_id})).all()
            if any(r.status == "DISPATCHED" for r in live):
                raise Problem(409, "invalid_state", "Blood is already on its way. Receive it before closing the request.")
            for r in live:
                await _transition(conn, ctx, r.id, "CANCELLED")
            await conn.execute(text("UPDATE bn.blood_request SET status='CANCELLED',updated_at=clock_timestamp() WHERE id=:id"), {"id": request_id})
            info = (await conn.execute(_REQ_INFO, {"id": request_id})).one()
            await emit(conn, ctx, "RequestCancelled", request_id, request_id, _brief(info))
            return {"request_id": request_id, "status": "CANCELLED", "released_reservations": len(live)}

    return await with_retry(run)
