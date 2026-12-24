"""Seven-day red-cell demand forecast per district and blood group, and the shortage risk it implies."""

import json
import math
from datetime import timedelta

import numpy as np
from sqlalchemy import text

from app.analytics.models import BASELINE, MODELS, H, backtest, scores
from app.db import system_ctx, tx


async def load():
    async with tx(system_ctx("forecast")) as c:
        cells = (await c.execute(text("SELECT d.district_key,g.blood_group_key,d.name,g.label FROM dw.dim_district d CROSS JOIN dw.dim_blood_group g ORDER BY 1,2"))).all()
        rows = (await c.execute(text("""SELECT x.day,f.district_key,f.blood_group_key,sum(f.requested_quantity) q FROM dw.fact_requests f JOIN dw.dim_date x USING (date_key) WHERE f.component='RED_CELLS' GROUP BY 1,2,3"""))).all()
    if not rows:
        raise ValueError("the warehouse is empty")
    d0, d1 = min(r.day for r in rows), max(r.day for r in rows)
    at = {(c.district_key, c.blood_group_key): i for i, c in enumerate(cells)}
    y = np.zeros((len(cells), (d1 - d0).days + 1))
    for r in rows:
        y[at[r.district_key, r.blood_group_key], (r.day - d0).days] = float(r.q)
    # Stop at the last COMPLETE day. The newest day is still filling up, and a demo that was left
    # off for a while has near-empty days that would look like a collapse in demand.
    total = y.sum(0)
    ok = np.nonzero(total[:-1] >= 0.4 * np.median(total[total > 0]))[0]
    end = int(ok[-1]) + 1 if len(ok) else 0
    days = [d0 + timedelta(days=i) for i in range(end)]
    return cells, y[:, 1:end], np.array([d.weekday() for d in days[1:]]), days[-1] if days else d0  # the first day is partial too


async def run() -> dict:
    cells, y, dow, as_of = await load()
    bt = backtest(y, dow)
    pred, actual = bt.pop("_pred"), bt.pop("_actual")
    label, name = np.array([c.label for c in cells]), np.array([c.name for c in cells])
    bt["by_group"] = {g: scores(actual[:, label == g], pred[:, label == g]) | {"mean_weekly_units": round(float(actual[:, label == g].mean()), 1)} for g in dict.fromkeys(label)}
    bt["by_district"] = {d: scores(actual[:, name == d], pred[:, name == d]) | {"mean_weekly_units": round(float(actual[:, name == d].mean()), 1)} for d in dict.fromkeys(name)}
    bt["baseline"] = BASELINE
    future = [as_of + timedelta(days=i + 1) for i in range(H)]
    f = np.maximum(MODELS[bt["chosen"]](y, dow, np.array([d.weekday() for d in future])), 0)
    async with tx(system_ctx("forecast")) as c:
        rid = (await c.execute(text("INSERT INTO dw.forecast_run (as_of,model,dispersion,evaluation) VALUES (:a,:m,:d,CAST(:e AS jsonb)) RETURNING id"), {"a": as_of, "m": bt["chosen"], "d": bt["dispersion"], "e": json.dumps(bt)})).scalar()
        await c.execute(text("INSERT INTO dw.forecast SELECT :r,* FROM unnest(CAST(:d AS int[]),CAST(:g AS smallint[]),CAST(:t AS date[]),CAST(:v AS float8[]))"),
                        {"r": rid, "d": [c_.district_key for c_ in cells for _ in future], "g": [c_.blood_group_key for c_ in cells for _ in future], "t": future * len(cells), "v": [float(v) for v in f.ravel()]})  # fmt: skip
    return {"run_id": rid, "as_of": as_of, "model": bt["chosen"]}


def shortage_probability(expected: float, stock: int, phi: float) -> float:
    """P(7-day demand > stock) with no new donations. Demand is approximated by a gamma-like
    spread via the normal curve with a continuity correction; variance = phi x mean."""
    if expected <= 0:
        return 0.0
    z = (stock + 0.5 - expected) / math.sqrt(phi * expected)
    return min(1.0, max(0.0, 0.5 * math.erfc(z / math.sqrt(2))))


def level(p: float, s) -> str:
    return "CRITICAL" if p >= s.risk_critical else "HIGH" if p >= s.risk_high else "MEDIUM" if p >= s.risk_medium else "LOW"
