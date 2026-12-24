import numpy as np
import pytest
from sqlalchemy import text

from app.analytics import etl, forecast
from app.analytics.models import MODELS, backtest
from app.config import settings
from app.db import system_ctx, tx
from app.services import reservations as svc


def series(days=140, level=(5, 0.2), seed=1, weekend=0.5):
    rng, dow = np.random.default_rng(seed), np.arange(days) % 7
    lam = np.tile(np.array(level), 8)[:, None] * np.where(dow == 6, weekend, 1.0)[None, :]
    return rng.poisson(lam).astype(float), dow


@pytest.mark.parametrize("name", MODELS)
def test_no_model_can_see_the_future(name):
    y, dow = series()
    a = MODELS[name](y[:, :100], dow[:100], dow[100:107])
    y2 = y.copy()
    y2[:, 100:] = 1e6  # an absurd future must change nothing
    assert np.array_equal(a, MODELS[name](y2[:, :100], dow[:100], dow[100:107]))
    assert a.shape == (16, 7)
    assert (a >= 0).all()


def test_test_weeks_do_not_influence_the_choice():
    y, dow = series()
    first = backtest(y, dow)
    y2 = y.copy()
    y2[:, -7 * first["test_weeks"] :] = 0
    assert backtest(y2, dow)["chosen"] == first["chosen"]


def test_weekday_model_wins_when_there_is_a_weekday_pattern_and_scores_are_right():
    y, dow = series(days=200, level=(40, 30), weekend=0.1)
    day = {m: np.abs(f(y[:, :-7], dow[:-7], dow[-7:]) - y[:, -7:]).mean() for m, f in MODELS.items()}
    assert day["28-day average with weekday pattern"] < 0.8 * day["28-day moving average (baseline)"]
    b = backtest(y, dow)
    m = b["models"][b["chosen"]]
    assert m["mae"] == pytest.approx(np.abs(b["_pred"] - b["_actual"]).mean(), abs=1e-3)
    assert 0.6 < b["interval_80_coverage"] <= 1


def test_too_little_history_is_refused():
    with pytest.raises(ValueError, match="not enough history"):
        backtest(*series(days=60))


def test_risk_behaves_sensibly():
    p = lambda e, s: forecast.shortage_probability(e, s, 2.5)  # noqa: E731
    assert p(0, 0) == 0
    assert p(10, 0) > 0.95
    assert p(10, 100) < 0.001
    assert p(10, 5) > p(10, 10) > p(10, 20)
    assert [forecast.level(x, settings()) for x in (0.6, 0.3, 0.15, 0.01)] == ["CRITICAL", "HIGH", "MEDIUM", "LOW"]


async def test_etl_is_incremental_repeatable_and_agrees_with_the_source(world, db):
    await etl.run()
    assert (await etl.reconcile())["agrees"]
    assert (await etl.run())["rows"] == 0  # nothing changed, nothing written
    w = world()
    w.units(1)
    rid = w.request(qty=1)
    out, _ = await svc.reserve(w.ctx, rid, 50)
    assert (await etl.run())["rows"] >= 1
    fact = lambda: db.execute("SELECT * FROM dw.fact_requests WHERE request_id=%s", (rid,)).fetchone()  # noqa: E731
    assert (fact().request_status, fact().fulfilled_quantity) == ("RESERVED", 0)
    for ctx, to in ((w.bank_ctx, "CONFIRMED"), (w.bank_ctx, "DISPATCHED"), (w.ctx, "RECEIVED")):
        await svc.transition(ctx, out["reservations"][0]["reservation_id"], to)
    await etl.run()  # a later change to the same request updates its row, never adds one
    assert (fact().request_status, fact().fulfilled_quantity, fact().unfulfilled_quantity) == ("FULFILLED", 1, 0)
    assert (await etl.reconcile())["agrees"]


async def test_late_commit_is_not_lost(world, db):
    """Stamped before the watermark, committed after it: the overlap window must still find it."""
    await etl.run()
    w = world()
    rid = w.request()
    db.execute("UPDATE bn.blood_request SET updated_at=now()-interval '5 minutes' WHERE id=%s", (rid,))
    await etl.run()
    assert db.execute("SELECT count(*) n FROM dw.fact_requests WHERE request_id=%s", (rid,)).fetchone().n == 1


async def test_analytics_api(client, admin, hospital):
    assert (await client.get("/analytics/forecast", headers=hospital)).status_code == 403
    r = (await client.post("/analytics/refresh", headers=admin)).json()
    assert r["reconciliation"]["agrees"]
    w = (await client.get("/analytics/warehouse", headers=admin)).json()
    assert w["total"]["requested"] == sum(m["requested"] for m in w["months"]) == sum(d["requested"] for d in w["districts"]) == sum(g["requested"] for g in w["groups"])
    q = (await client.get("/analytics/cube", headers=admin)).json()
    grand = next(x for x in q["cube"] if (x["district"], x["grp"]) == ("All districts", "All"))
    assert grand["requested"] == w["total"]["requested"] == q["rollup"][-1]["requested"]
    f = (await client.get("/analytics/forecast", headers=admin)).json()
    assert len(f["daily"]) == 7
    assert len(f["cells"]) == 37 * 8
    assert sum(c["expected"] for c in f["cells"]) == pytest.approx(sum(d["units"] for d in f["daily"]), rel=0.02)
    async with tx(system_ctx("t")) as c:
        assert (await c.execute(text("SELECT min(day)-max(r.as_of) FROM dw.forecast f JOIN dw.forecast_run r ON r.id=f.run_id WHERE r.id=(SELECT max(id) FROM dw.forecast_run)"))).scalar() == 1


async def test_drills_never_count_as_demand(client, admin, db):
    import asyncio

    from app.services import simulation

    await etl.run()
    n = db.execute("SELECT count(*) n FROM dw.fact_requests").fetchone().n
    await client.post("/ops/simulations", json={"requests": 10, "duration_s": 0}, headers=admin)
    await asyncio.gather(*simulation._tasks)
    await etl.run()
    assert db.execute("SELECT count(*) n FROM dw.fact_requests").fetchone().n == n
    await client.post("/ops/simulations/reset", headers=admin)
