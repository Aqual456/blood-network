"""Warehouse (OLAP) and forecast endpoints. Read-only apart from the manual refresh."""

import asyncio
from collections import defaultdict

from fastapi import APIRouter
from sqlalchemy import text

from app.analytics import etl, forecast
from app.config import settings
from app.db import tx
from app.deps import Admin
from app.errors import Problem

router = APIRouter(prefix="/analytics", tags=["analytics"])
_lock = asyncio.Lock()


@router.get("/warehouse")
async def warehouse(ctx: Admin):
    """GROUPING SETS answers four questions in ONE scan of the fact table."""
    async with tx(ctx) as c:
        rows = (await c.execute(text("""SELECT x.month_start,d.name district,d.state_name state,g.label grp, grouping(x.month_start,d.name,g.label) k,
                sum(f.requested_quantity)::int requested,sum(f.unfulfilled_quantity)::int unmet,count(*)::int requests
              FROM dw.fact_requests f JOIN dw.dim_date x USING (date_key) JOIN dw.dim_district d USING (district_key) JOIN dw.dim_blood_group g USING (blood_group_key)
              GROUP BY GROUPING SETS ((x.month_start),(d.name,d.state_name),(g.label),()) ORDER BY 1,2,4"""))).all()  # fmt: skip
        hosp = (await c.execute(text("""SELECT h.name,sum(f.requested_quantity)::int requested,sum(f.unfulfilled_quantity)::int unmet FROM dw.fact_requests f JOIN dw.dim_hospital h USING (hospital_key)
              GROUP BY h.hospital_key,h.name HAVING sum(f.requested_quantity)>=100 ORDER BY sum(f.unfulfilled_quantity)::float/sum(f.requested_quantity) DESC,h.name LIMIT 8"""))).all()  # fmt: skip
        run = (await c.execute(text("SELECT finished_at,rows_upserted,duration_ms FROM dw.etl_run ORDER BY id DESC LIMIT 1"))).one_or_none()
    pick = lambda k, *cols: [{**{x: getattr(r, x) for x in cols}, "requested": r.requested, "unmet": r.unmet} for r in rows if r.k == k]  # noqa: E731
    return {"months": pick(0b011, "month_start"), "districts": sorted(pick(0b101, "district", "state"), key=lambda r: -r["unmet"] / r["requested"]), "groups": pick(0b110, "grp"),
            "total": next(iter(pick(0b111)), None), "hospitals": [dict(h._mapping) for h in hosp], "loaded": dict(run._mapping) if run else None}  # fmt: skip


@router.get("/cube")
async def cube(ctx: Admin):
    """District x blood group with subtotals in both directions, plus state roll-ups."""
    async with tx(ctx) as c:
        cells = (await c.execute(text("""SELECT coalesce(d.name,'All districts') district,coalesce(g.label,'All') grp,sum(f.requested_quantity)::int requested,sum(f.unfulfilled_quantity)::int unmet
              FROM dw.fact_requests f JOIN dw.dim_district d USING (district_key) JOIN dw.dim_blood_group g USING (blood_group_key) GROUP BY CUBE (d.name,g.label)"""))).all()  # fmt: skip
        roll = (await c.execute(text("""SELECT x.year,x.month,d.state_name state,sum(f.requested_quantity)::int requested,sum(f.unfulfilled_quantity)::int unmet
              FROM dw.fact_requests f JOIN dw.dim_date x USING (date_key) JOIN dw.dim_district d USING (district_key) GROUP BY ROLLUP (x.year,x.month,d.state_name) ORDER BY 1 NULLS LAST,2 NULLS LAST,3 NULLS LAST"""))).all()  # fmt: skip
    return {"cube": [dict(r._mapping) for r in cells], "rollup": [dict(r._mapping) for r in roll]}


@router.get("/forecast")
async def get_forecast(ctx: Admin):
    s = settings()
    async with tx(ctx) as c:
        run = (await c.execute(text("SELECT * FROM dw.forecast_run ORDER BY id DESC LIMIT 1"))).one_or_none()
        if run is None:
            raise Problem(404, "no_forecast", "The first forecast is still being prepared. It takes about a minute after the first start.")
        rows = (await c.execute(text("""WITH f AS (SELECT district_key,blood_group_key,sum(expected_units) e FROM dw.forecast WHERE run_id=:r GROUP BY 1,2),
              s AS (SELECT b.district_id,u.abo||CASE u.rhd WHEN 'POS' THEN '+' ELSE '-' END label,count(*)::int n FROM bn.blood_unit u JOIN bn.blood_bank b ON b.id=u.blood_bank_id
                    WHERE u.status='AVAILABLE' AND u.component='RED_CELLS' AND u.expires_at>now() AND b.is_operational AND NOT b.is_test GROUP BY 1,2)
              SELECT d.district_id id,d.name,d.state_name state,ST_Y(x.centroid::geometry) lat,ST_X(x.centroid::geometry) lon,g.label grp,f.e expected,coalesce(s.n,0) stock
                FROM f JOIN dw.dim_district d USING (district_key) JOIN dw.dim_blood_group g USING (blood_group_key) JOIN bn.district x ON x.id=d.district_id LEFT JOIN s ON s.district_id=d.district_id AND s.label=g.label"""), {"r": run.id})).all()  # fmt: skip
        daily = (await c.execute(text("SELECT day,sum(expected_units) units FROM dw.forecast WHERE run_id=:r GROUP BY 1 ORDER BY 1"), {"r": run.id})).all()
        past = (await c.execute(text("""SELECT x.day,sum(f.requested_quantity)::int units FROM dw.fact_requests f JOIN dw.dim_date x USING (date_key)
              WHERE f.component='RED_CELLS' AND x.day BETWEEN CAST(:a AS date)-27 AND :a GROUP BY 1 ORDER BY 1"""), {"a": run.as_of})).all()  # fmt: skip
    cells = []
    for r in rows:
        p = forecast.shortage_probability(r.expected, r.stock, run.dispersion)
        cells.append({**r._mapping, "expected": round(r.expected, 1), "probability": round(p, 3), "level": forecast.level(p, s)})
    cells.sort(key=lambda x: (-x["probability"], -x["expected"]))
    worst: dict[int, dict] = {}
    for x in cells:
        worst.setdefault(x["id"], x)
    counts = defaultdict(int)
    for x in cells:
        counts[x["level"]] += 1
    return {"as_of": run.as_of, "created_at": run.created_at, "model": run.model, "evaluation": run.evaluation, "cells": cells, "districts": list(worst.values()), "counts": counts,
            "history": [dict(r._mapping) for r in past], "daily": [{"day": r.day, "units": round(r.units, 1)} for r in daily],
            "thresholds": {"critical": s.risk_critical, "high": s.risk_high, "medium": s.risk_medium}}  # fmt: skip


@router.post("/refresh")
async def refresh(ctx: Admin):
    if _lock.locked():
        raise Problem(409, "already_running", "A refresh is already running.")
    async with _lock:
        loaded = await etl.run(wait=True)
        try:
            f = await forecast.run()
        except ValueError as e:
            raise Problem(409, "not_enough_history", str(e).capitalize() + ".") from None
        return {"etl": loaded, "forecast": f, "reconciliation": await etl.reconcile()}
