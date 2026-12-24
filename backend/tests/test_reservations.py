import asyncio
import random
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.exc import DBAPIError

from app.errors import Problem, sqlstate
from app.services import reservations as svc
from app.workers.main import sweep_once


def picked(out):
    return [u["unit_id"] for r in out["reservations"] for u in r["units"]]


# ---- ranking ----
async def test_fefo_inside_a_distance_band(world):
    w = world((1.0, 3.0))  # both inside the 0-5 km CRITICAL band
    w.units(1, bank=0, expires="20 days")
    soon = w.units(1, bank=1, expires="3 days")
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    assert picked(out) == [str(soon[0])]  # farther, but expires first


async def test_nearer_band_beats_earlier_expiry(world):
    w = world((1.0, 40.0))
    near = w.units(1, bank=0, expires="20 days")
    w.units(1, bank=1, expires="3 days")
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    assert picked(out) == [str(near[0])]


async def test_proximity_never_overrides_eligibility(world):
    w = world((0.5, 45.0))
    w.units(5, abo="A", bank=0)  # incompatible with an O recipient
    far = w.units(1, abo="O", bank=1)
    out, _ = await svc.reserve(w.ctx, w.request(qty=2), 50)
    assert picked(out) == [str(far[0])]
    assert out["status"] == "PARTIALLY_RESERVED"


async def test_radius_offline_bank_and_nearly_expired_are_excluded(world, db):
    w = world((1.0, 80.0, 2.0))
    w.units(1, bank=0, expires="2 hours")  # below minimum remaining life
    w.units(1, bank=1)  # outside the radius
    w.units(1, bank=2)
    db.execute("UPDATE bn.blood_bank SET is_operational=false WHERE id=%s", (w.banks[2],))
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    assert out["status"] == "UNMET"
    assert picked(out) == []


async def test_review_units_are_shown_but_never_reserved(world, client, admin):
    w = world()
    w.units(1, abo="O", rhd="POS")
    rid = w.request(rhd="NEG")
    m = (await client.get(f"/requests/{rid}/matches", headers=admin)).json()["matches"]
    assert [x["verdict"] for x in m] == ["REVIEW"]
    out, _ = await svc.reserve(w.ctx, rid, 50)
    assert out["status"] == "UNMET"


async def test_split_across_banks_creates_one_reservation_each(world):
    w = world((1.0, 2.0))
    w.units(2, bank=0)
    w.units(2, bank=1)
    out, _ = await svc.reserve(w.ctx, w.request(qty=4), 50)
    assert out["status"] == "RESERVED"
    assert sorted(len(r["units"]) for r in out["reservations"]) == [2, 2]


# ---- concurrency ----
@pytest.mark.parametrize("round_", range(3))
async def test_many_hospitals_few_units_zero_double_booking(world, db, round_):
    w = world((1.0, 2.0, 3.0))
    units = [u for b in range(3) for u in w.units(20, bank=b)]
    rids = [w.request(qty=random.randint(1, 3)) for _ in range(200)]
    outs = await asyncio.gather(*(svc.reserve(w.ctx, r, 50) for r in rids))
    got = [u for o, _ in outs for u in picked(o)]
    assert len(got) == len(set(got)) == len(units)  # nothing sold twice AND nothing left on the shelf
    assert db.execute("SELECT count(*) n FROM bn.blood_unit WHERE id=ANY(%s) AND status='RESERVED'", (units,)).fetchone().n == 60


async def test_locked_favourites_do_not_cause_a_false_shortage(world, db):
    """Rivals hold more locks than the first pass reads; the second pass must still find stock."""
    w = world()
    first = w.units(30, expires="5 days")
    spare = w.units(1, expires="25 days")
    with psycopg.connect(db.info.dsn, password="bn_owner_dev") as rival:
        rival.execute("SELECT 1 FROM bn.blood_unit WHERE id=ANY(%s) FOR UPDATE", (first,))
        out, _ = await svc.reserve(w.ctx, w.request(), 50)
    assert picked(out) == [str(spare[0])]


async def test_same_request_reserved_twice_at_once(world):
    w = world()
    w.units(10)
    rid = w.request(qty=3)
    res = await asyncio.gather(*(svc.reserve(w.ctx, rid, 50) for _ in range(6)), return_exceptions=True)
    good = [r for r in res if not isinstance(r, Exception)]
    assert len(good) == 1
    assert len(picked(good[0][0])) == 3
    assert all(sqlstate(r) == "BN001" for r in res if isinstance(r, Exception))


async def test_idempotent_retries_reserve_once(world):
    w = world()
    w.units(10)
    rid = w.request(qty=2)
    res = await asyncio.gather(*(svc.reserve(w.ctx, rid, 50, "key-12345678") for _ in range(8)))
    assert sum(not replayed for _, replayed in res) == 1
    assert all(o == res[0][0] for o, _ in res)
    with pytest.raises(Problem) as e:
        await svc.reserve(w.ctx, rid, 60, "key-12345678")
    assert e.value.code == "idempotency_key_reused"


async def test_confirm_cancel_dispatch_storm(world, db):
    """Everyone acts on the same reservations at once. Any order is fine; the books must balance."""
    w = world()
    w.units(12)
    outs = [await svc.reserve(w.ctx, w.request(qty=2), 50) for _ in range(6)]
    ids = [r["reservation_id"] for o, _ in outs for r in o["reservations"]]
    jobs = [svc.transition(c, i, to) for i in ids for c, to in ((w.bank_ctx, "CONFIRMED"), (w.ctx, "CANCELLED"), (w.bank_ctx, "DISPATCHED"), (w.bank_ctx, "CANCELLED"), (w.ctx, "RECEIVED"))]
    random.shuffle(jobs)
    res = await asyncio.gather(*jobs, return_exceptions=True)
    assert {sqlstate(r) for r in res if isinstance(r, Exception)} <= {"BN001"}  # no deadlock, no surprise


# ---- database guards: attack the tables directly, bypassing the application ----
@pytest.mark.parametrize(("sql", "state"), [
    ("INSERT INTO bn.reservation_unit SELECT %(other)s,unit_id,verdict,1 FROM bn.reservation_unit WHERE unit_id=%(u)s", "23505"),
    ("UPDATE bn.blood_unit SET abo='AB' WHERE id=%(u)s", "BN001"),
    ("UPDATE bn.blood_unit SET status='DISCARDED' WHERE id=%(u)s; UPDATE bn.blood_unit SET status='AVAILABLE' WHERE id=%(u)s", "BN001"),
    ("UPDATE bn.blood_request SET reserved_quantity=-1 WHERE id=%(r)s", "23514"),
    ("UPDATE bn.blood_request SET reserved_quantity=99 WHERE id=%(r)s", "23514"),
])  # fmt: skip
async def test_database_refuses_corruption(world, db, sql, state):
    w = world()
    (u, *_), r = w.units(3), w.request()
    out, _ = await svc.reserve(w.ctx, r, 50)
    other, _ = await svc.reserve(w.ctx, w.request(), 50)
    u = picked(out)[0]
    with pytest.raises(psycopg.Error) as e, psycopg.connect(db.info.dsn, password="bn_owner_dev") as c:
        for stmt in sql.split(";"):
            c.execute(stmt, {"u": u, "r": r, "other": other["reservations"][0]["reservation_id"]})
    assert e.value.sqlstate == state


async def test_unit_that_expires_while_waiting_cannot_be_dispatched(world, db):
    w = world()
    (u,) = w.units(1, expires="1.2 seconds")
    db.execute("UPDATE bn.blood_unit SET status='RESERVED' WHERE id=%s", (u,))
    with psycopg.connect(db.info.dsn, password="bn_owner_dev") as c:
        c.execute("SELECT now()")  # transaction starts while the unit is still good
        await asyncio.sleep(1.4)
        with pytest.raises(psycopg.Error) as e:
            c.execute("UPDATE bn.blood_unit SET status='DISPATCHED' WHERE id=%s", (u,))
    assert e.value.sqlstate == "BN002"
    db.execute("UPDATE bn.blood_unit SET status='EXPIRED' WHERE id=%s", (u,))


# ---- lifecycle ----
async def test_full_lifecycle_and_audit(world, db):
    w = world()
    (u,) = w.units(1)
    rid = w.request()
    out, _ = await svc.reserve(w.ctx, rid, 50)
    res = out["reservations"][0]["reservation_id"]
    with pytest.raises(DBAPIError) as e:
        await svc.transition(w.ctx, res, "CONFIRMED")  # a hospital cannot confirm for the bank
    assert sqlstate(e.value) == "BN403"
    with pytest.raises(DBAPIError) as e:
        await svc.transition(w.bank_ctx, res, "DISPATCHED")  # cannot skip a step
    assert sqlstate(e.value) == "BN001"
    for ctx, to in ((w.bank_ctx, "CONFIRMED"), (w.bank_ctx, "DISPATCHED"), (w.ctx, "RECEIVED")):
        await svc.transition(ctx, res, to)
    assert w.status(u) == "DISPATCHED"
    q = db.execute("SELECT * FROM bn.blood_request WHERE id=%s", (rid,)).fetchone()
    assert (q.status, q.reserved_quantity, q.fulfilled_quantity) == ("FULFILLED", 0, 1)
    trail = db.execute("SELECT action,actor_role,old_value,correlation_id FROM bn.audit_log WHERE entity_id=%s ORDER BY id", (res,)).fetchall()
    assert [t.action for t in trail] == ["reservation.held", "reservation.confirmed", "reservation.dispatched", "reservation.received"]
    assert [t.actor_role for t in trail] == ["HOSPITAL", "BLOOD_BANK", "BLOOD_BANK", "HOSPITAL"]
    assert trail[1].old_value == {"status": "HELD"}
    assert all(t.correlation_id == "test-corr" for t in trail)


async def test_lapsed_hold_returns_to_stock(world, db):
    w = world()
    (u,) = w.units(1)
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    res = out["reservations"][0]["reservation_id"]
    db.execute("UPDATE bn.reservation SET hold_expires_at=now()-interval '1 s' WHERE id=%s", (res,))
    with pytest.raises(DBAPIError) as e:
        await svc.transition(w.bank_ctx, res, "CONFIRMED")
    assert sqlstate(e.value) == "BN002"
    await sweep_once()
    assert w.status(u) == "AVAILABLE"
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    assert picked(out) == [str(u)]


async def test_cancelling_a_request_releases_every_bank(world):
    w = world((1.0, 2.0))
    units = w.units(1, bank=0) + w.units(1, bank=1)
    rid = w.request(qty=2)
    await svc.reserve(w.ctx, rid, 50)
    await svc.cancel_request(w.ctx, rid)
    assert [w.status(u) for u in units] == ["AVAILABLE"] * 2


async def test_failure_midway_leaves_nothing_behind(world, db, monkeypatch):
    """Atomicity: crash after units were claimed but before commit."""
    w = world()
    (u,) = w.units(1)
    rid = w.request()

    async def boom(*a, **k):
        raise RuntimeError("crash")

    before = db.execute("SELECT count(*) n FROM bn.outbox_event").fetchone().n
    monkeypatch.setattr(svc, "emit", boom)
    with pytest.raises(RuntimeError):
        await svc.reserve(w.ctx, rid, 50, f"idem-{uuid4()}")
    assert w.status(u) == "AVAILABLE"
    assert db.execute("SELECT count(*) n FROM bn.reservation WHERE request_id=%s", (rid,)).fetchone().n == 0
    assert db.execute("SELECT count(*) n FROM bn.outbox_event").fetchone().n == before
