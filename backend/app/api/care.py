"""Hospital and blood-bank endpoints."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from app.config import settings
from app.db import tx
from app.deps import AnyUser, Bank, Hospital, IdemKey, Requester, cursor_decode, cursor_encode
from app.domain.compatibility import SHELF_LIFE_DAYS, Abo, Component, Rhd
from app.errors import Problem
from app.security import decrypt_field
from app.services import reservations as svc
from app.services.outbox import emit

router = APIRouter(tags=["care"])
Limit = Annotated[int, Query(ge=1, le=100)]
Radius = Annotated[float, Query(gt=0, le=500, description="Search radius in km")]


class NewRequest(BaseModel):
    patient_ref: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9\-_/]+$", description="Your own case number. Never a name.")
    abo: Abo
    rhd: Rhd
    component: Component
    quantity: int = Field(ge=1, le=50)
    severity: Literal["ROUTINE", "URGENT", "CRITICAL"]
    special_phenotype: bool = Field(False, description="Bombay (Oh) or other rare phenotype, or a known antibody: disables automatic matching")


def _request_row(q) -> dict:
    return {k: getattr(q, k) for k in ("id", "patient_ref", "abo", "rhd", "component", "quantity", "reserved_quantity", "fulfilled_quantity", "severity",
                                       "status", "special_phenotype", "created_at", "hospital_name")} | {"simulated": q.simulation_id is not None}  # fmt: skip


@router.post("/requests", status_code=201)
async def create_request(body: NewRequest, ctx: Hospital):
    return {"id": await svc.create_request(ctx, UUID(ctx.org_id), body.model_dump())}


@router.get("/requests")
async def list_requests(ctx: AnyUser, status: Annotated[str | None, Query(pattern="^[A-Z_]+$")] = None, cursor: str | None = None, limit: Limit = 25):
    ts, last = cursor_decode(cursor)
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""SELECT q.*,h.name AS hospital_name FROM bn.blood_request q JOIN bn.hospital h ON h.id=q.hospital_id
              WHERE (CAST(:s AS text) IS NULL OR q.status::text=:s) AND (CAST(:ts AS timestamptz) IS NULL OR (q.created_at,q.id)<(:ts,CAST(:last AS uuid)))
              ORDER BY q.created_at DESC,q.id DESC LIMIT :n"""), {"s": status, "ts": ts, "last": last, "n": limit + 1})).all()  # fmt: skip
    page = rows[:limit]
    return {"items": [_request_row(r) for r in page], "next_cursor": cursor_encode(page[-1].created_at, page[-1].id) if len(rows) > limit else None}


@router.get("/requests/{request_id}/matches")
async def matches(request_id: UUID, ctx: Requester, radius_km: Radius = None, limit: Limit = 30):  # type: ignore[assignment]
    radius_km = radius_km or settings().default_radius_km
    async with tx(ctx) as conn:
        q = (await conn.execute(text("SELECT * FROM bn.blood_request WHERE id=:id"), {"id": request_id})).one_or_none()
        if q is None:
            raise Problem(404, "not_found", "Request not found.")
        rows = (await conn.execute(text("SELECT * FROM bn.find_matches(:id,:r,:n)"), {"id": request_id, "r": radius_km * 1000, "n": limit})).all()
        bands = (await conn.execute(text("SELECT CASE :s WHEN 'CRITICAL' THEN 'distance band, then exact group, then earliest expiry' ELSE 'exact group, then distance band, then earliest expiry' END"), {"s": q.severity})).scalar()
    now = datetime.now(UTC)
    out = []
    for i, m in enumerate(rows, 1):
        why = [{"IDENTICAL": "Same ABO and RhD group", "COMPATIBLE": "Different group, compatible for this component",
                "REVIEW": "Needs a clinician's decision; never reserved automatically"}[m.verdict],
               f"{m.distance_m / 1000:.1f} km away (band {m.band + 1})", f"Expires in {max(0, (m.expires_at - now).total_seconds() / 86400):.1f} days"]  # fmt: skip
        out.append({"rank": i, "unit_id": m.unit_id, "blood_bank": m.bank_name, "group": f"{m.unit_abo}{'+' if m.unit_rhd == 'POS' else '-'}", "verdict": m.verdict,
                    "distance_km": round(m.distance_m / 1000, 1), "expires_at": m.expires_at, "lat": m.lat, "lon": m.lon, "why": why})  # fmt: skip
    return {"request": {"id": q.id, "status": q.status, "special_phenotype": q.special_phenotype}, "ranking": bands, "matches": out,
            "notice": "Eligibility only. Crossmatch and clinical verification are required before transfusion."}  # fmt: skip


@router.post("/requests/{request_id}/reserve")
async def reserve(request_id: UUID, ctx: Requester, resp: Response, idempotency_key: IdemKey = None, radius_km: Radius = None):  # type: ignore[assignment]
    if not idempotency_key:
        raise Problem(400, "idempotency_key_required", "Send an Idempotency-Key header so a retry cannot reserve twice.")
    out, replayed = await svc.reserve(ctx, request_id, radius_km or settings().default_radius_km, idempotency_key)
    resp.headers["Idempotent-Replayed"] = str(replayed).lower()
    return out


@router.post("/requests/{request_id}/cancel")
async def cancel_request(request_id: UUID, ctx: Requester):
    return await svc.cancel_request(ctx.because("cancelled by requester"), request_id)


@router.get("/reservations")
async def list_reservations(ctx: AnyUser, status: Annotated[str | None, Query(pattern="^[A-Z_]+$")] = None, cursor: str | None = None, limit: Limit = 25):
    ts, last = cursor_decode(cursor)
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""SELECT s.id,s.request_id,s.status,s.hold_expires_at,s.created_at,h.name AS hospital,b.name AS blood_bank,q.severity,q.component,q.patient_ref,
                q.simulation_id IS NOT NULL AS simulated, ST_Distance(h.location,b.location)/1000 AS distance_km,
                (SELECT json_agg(json_build_object('unit_no',u.unit_no,'group',u.abo||CASE u.rhd WHEN 'POS' THEN '+' ELSE '-' END,'verdict',ru.verdict,'expires_at',u.expires_at) ORDER BY u.expires_at)
                   FROM bn.reservation_unit ru JOIN bn.blood_unit u ON u.id=ru.unit_id WHERE ru.reservation_id=s.id) AS units
              FROM bn.reservation s JOIN bn.hospital h ON h.id=s.hospital_id JOIN bn.blood_bank b ON b.id=s.blood_bank_id JOIN bn.blood_request q ON q.id=s.request_id
              WHERE (CAST(:s AS text) IS NULL OR s.status::text=:s) AND (CAST(:ts AS timestamptz) IS NULL OR (s.created_at,s.id)<(:ts,CAST(:last AS uuid)))
              ORDER BY s.created_at DESC,s.id DESC LIMIT :n"""), {"s": status, "ts": ts, "last": last, "n": limit + 1})).all()  # fmt: skip
    page = rows[:limit]
    return {"items": [dict(r._mapping) | {"units": r.units or [], "distance_km": round(r.distance_km, 1)} for r in page],
            "next_cursor": cursor_encode(page[-1].created_at, page[-1].id) if len(rows) > limit else None}  # fmt: skip


class Move(BaseModel):
    to: Literal["CONFIRMED", "DISPATCHED", "RECEIVED", "CANCELLED"]
    reason: str = Field("", max_length=200)


@router.post("/reservations/{reservation_id}/transition")
async def move(reservation_id: UUID, body: Move, ctx: AnyUser):
    return await svc.transition(ctx.because(body.reason), reservation_id, body.to)


# ---- blood bank ----
class NewUnits(BaseModel):
    abo: Abo
    rhd: Rhd
    component: Component
    count: int = Field(ge=1, le=100)
    batch_no: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9\-_/]+$")
    collected_at: datetime
    storage_location: str = Field("", max_length=60)

    @model_validator(mode="after")
    def sane(self):
        if self.collected_at.tzinfo is None:
            raise ValueError("collected_at needs a time zone")
        if self.collected_at > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("collected_at is in the future")
        if self.collected_at + timedelta(days=SHELF_LIFE_DAYS[self.component]) <= datetime.now(UTC):
            raise ValueError("these units have already expired")
        return self


@router.post("/inventory", status_code=201)
async def register_units(body: NewUnits, ctx: Bank):
    bank, tag = UUID(ctx.org_id), uuid4().hex[:8].upper()
    exp = body.collected_at + timedelta(days=SHELF_LIFE_DAYS[body.component])
    async with tx(ctx) as conn:
        await conn.execute(text("""INSERT INTO bn.blood_unit (blood_bank_id,unit_no,batch_no,abo,rhd,component,collected_at,expires_at,storage)
              VALUES (:b,:n,:batch,CAST(:abo AS bn.abo_group),CAST(:rhd AS bn.rhd_type),CAST(:c AS bn.component_type),:col,:exp,jsonb_build_object('location',CAST(:loc AS text)))"""),
              [{"b": bank, "n": f"U-{tag}-{i:03d}", "batch": body.batch_no, "abo": body.abo, "rhd": body.rhd, "c": body.component, "col": body.collected_at, "exp": exp, "loc": body.storage_location} for i in range(body.count)])  # fmt: skip
        b = (await conn.execute(text("SELECT name,ST_Y(location::geometry) lat,ST_X(location::geometry) lon FROM bn.blood_bank WHERE id=:b"), {"b": bank})).one()
        await emit(conn, ctx, "UnitsRegistered", bank, bank, {"bank": b.name, "bank_lat": b.lat, "bank_lon": b.lon, "units": body.count, "component": body.component,
                                                             "group": f"{body.abo}{'+' if body.rhd == 'POS' else '-'}", "simulated": False})  # fmt: skip
    return {"registered": body.count, "expires_at": exp}


@router.get("/inventory/summary")
async def inventory_summary(ctx: Bank):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""SELECT component,abo,rhd,count(*) FILTER (WHERE status='AVAILABLE' AND expires_at>now()) AS available,
               count(*) FILTER (WHERE status='RESERVED') AS reserved, count(*) FILTER (WHERE status='AVAILABLE' AND expires_at BETWEEN now() AND now()+interval '3 days') AS expiring
               FROM bn.blood_unit WHERE status IN ('AVAILABLE','RESERVED') GROUP BY 1,2,3 ORDER BY 1,2,3"""))).all()  # fmt: skip
    return [dict(r._mapping) for r in rows]


@router.get("/inventory")
async def list_inventory(ctx: Bank, component: Component | None = None, status: Literal["AVAILABLE", "RESERVED", "DISPATCHED", "EXPIRED", "DISCARDED"] = "AVAILABLE", limit: Limit = 50):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""SELECT id,unit_no,batch_no,abo,rhd,component,status,collected_at,expires_at,storage FROM bn.blood_unit
               WHERE status=CAST(:s AS bn.unit_status) AND (CAST(:c AS text) IS NULL OR component::text=:c) ORDER BY expires_at,id LIMIT :n"""), {"s": status, "c": component, "n": limit})).all()  # fmt: skip
    return [dict(r._mapping) for r in rows]


class Discard(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


@router.post("/inventory/{unit_id}/discard")
async def discard(unit_id: UUID, body: Discard, ctx: Bank):
    ctx = ctx.because(body.reason)
    async with tx(ctx) as conn:
        u = (await conn.execute(text("SELECT status FROM bn.blood_unit WHERE id=:id FOR UPDATE"), {"id": unit_id})).one_or_none()
        if u is None:
            raise Problem(404, "not_found", "Unit not found.")
        if u.status == "RESERVED":
            raise Problem(409, "invalid_state", "This unit is reserved. Cancel its reservation first.")
        await conn.execute(text("UPDATE bn.blood_unit SET status='DISCARDED' WHERE id=:id"), {"id": unit_id})
        await emit(conn, ctx, "UnitDiscarded", unit_id, UUID(ctx.org_id), {"units": 1, "reason": body.reason, "simulated": False})
    return {"id": unit_id, "status": "DISCARDED"}


class Operational(BaseModel):
    is_operational: bool


@router.get("/bank/availability")
async def get_availability(ctx: Bank):
    async with tx(ctx) as conn:
        return {"is_operational": (await conn.execute(text("SELECT is_operational FROM bn.blood_bank WHERE id=:b"), {"b": UUID(ctx.org_id)})).scalar()}


@router.patch("/bank/availability")
async def bank_availability(body: Operational, ctx: Bank):
    async with tx(ctx) as conn:
        b = (await conn.execute(text("UPDATE bn.blood_bank SET is_operational=:o WHERE id=:b RETURNING name,ST_Y(location::geometry) lat,ST_X(location::geometry) lon"),
                                {"o": body.is_operational, "b": UUID(ctx.org_id)})).one()  # fmt: skip
        await emit(conn, ctx, "BankAvailabilityChanged", UUID(ctx.org_id), UUID(ctx.org_id), {"bank": b.name, "bank_lat": b.lat, "bank_lon": b.lon, "operational": body.is_operational, "simulated": False})
    return {"is_operational": body.is_operational}


@router.get("/donors")
async def donors(ctx: Bank, limit: Limit = 25):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("SELECT id,display_name,abo,rhd,phone_last2 FROM bn.donor ORDER BY display_name,id LIMIT :n"), {"n": limit})).all()
    return [{"id": r.id, "name": r.display_name, "group": f"{r.abo}{'+' if r.rhd == 'POS' else '-'}", "phone": f"+91 •••••• ••{r.phone_last2}"} for r in rows]


@router.post("/donors/{donor_id}/reveal-phone")
async def reveal(donor_id: UUID, ctx: Bank):
    async with tx(ctx) as conn:
        d = (await conn.execute(text("SELECT * FROM bn.donor WHERE id=:id"), {"id": donor_id})).one_or_none()
        if d is None:
            raise Problem(404, "not_found", "Donor not found.")
        await conn.execute(text("SELECT bn.audit_access('donor.phone_revealed','donor',:id)"), {"id": donor_id})
    return {"phone": decrypt_field(d.phone_ciphertext, d.phone_nonce, d.phone_key_id, aad=str(d.id))}
