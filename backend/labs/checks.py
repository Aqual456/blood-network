"""Live edge-case checks. Each one sets up its own stock at a test-only hospital far out at sea,
attacks the REAL services, and reports what it expected and what it saw. Works as the ordinary
application role: no superuser, no mocks. Adding a check = adding a decorated function."""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import psycopg
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.analytics import etl
from app.config import settings
from app.db import Ctx, tx
from app.errors import Problem, sqlstate
from app.services import reservations as svc
from app.services import simulation
from app.services.messages import email_html
from app.services.outbox import Envelope
from app.workers.projector import project
from labs.deadlock import experiment

CHECKS: list[tuple[str, str, str, object]] = []
KM = 1 / 111.0


def check(group: str, title: str, expect: str):
    def deco(fn):
        CHECKS.append((group, title, expect, fn))
        return fn

    return deco


class Bench:
    """One hospital with nearby banks, reused between runs and emptied afterwards."""

    def __init__(self, name: str, slot: int, run: uuid.UUID, corr: str):
        self.name, self.run, self.lat, self.lon = name, run, -30.0 - slot, 80.0
        self.hospital = uuid.uuid5(uuid.NAMESPACE_URL, f"bn-check:{name}:h")
        self.corr, self.banks = corr, []
        self.ctx = Ctx(role="HOSPITAL", org_id=str(self.hospital), correlation_id=corr, reason="proving ground")
        self.admin = Ctx(role="ADMIN", correlation_id=corr, reason="proving ground")

    async def open(self, *km: float) -> "Bench":
        async with tx(self.admin) as c:
            await c.execute(text("INSERT INTO bn.hospital (id,name,district_id,location,is_test) SELECT :i,'Proving ground hospital',min(id),ST_MakePoint(:x,:y)::geography,true FROM bn.district ON CONFLICT DO NOTHING"), {"i": self.hospital, "x": self.lon, "y": self.lat})
            for n, d in enumerate(km):
                b = uuid.uuid5(uuid.NAMESPACE_URL, f"bn-check:{self.name}:b{n}:{d}")
                self.banks.append(b)
                await c.execute(text("INSERT INTO bn.blood_bank (id,name,district_id,location,is_test) SELECT :i,:n,min(id),ST_MakePoint(:x,:y)::geography,true FROM bn.district ON CONFLICT DO NOTHING"),
                                {"i": b, "n": f"Proving ground bank {'ABC'[n]}", "x": self.lon, "y": self.lat + d * KM})  # fmt: skip
        await self.close()  # leftovers of an interrupted run
        return self

    def bank(self, n: int = 0) -> Ctx:
        return Ctx(role="BLOOD_BANK", org_id=str(self.banks[n]), correlation_id=self.corr, reason="proving ground")

    async def stock(self, n: int, abo="O", rhd="POS", bank=0, hours: float = 480) -> list[str]:
        ids = [uuid.uuid4() for _ in range(n)]
        async with tx(self.bank(bank)) as c:
            await c.execute(text("""INSERT INTO bn.blood_unit (id,blood_bank_id,unit_no,batch_no,abo,rhd,component,collected_at,expires_at)
                  VALUES (:i,:b,:u,'CHECK',CAST(:a AS bn.abo_group),CAST(:r AS bn.rhd_type),'RED_CELLS',now()-interval '1 day',now()+make_interval(secs=>:s))"""),
                  [{"i": i, "b": self.banks[bank], "u": f"C-{i.hex[:14]}", "a": abo, "r": rhd, "s": hours * 3600} for i in ids])  # fmt: skip
        return [str(i) for i in ids]

    async def ask(self, qty=1, abo="O", rhd="POS", severity="CRITICAL", special=False) -> uuid.UUID:
        body = {"patient_ref": "CHECK", "abo": abo, "rhd": rhd, "component": "RED_CELLS", "quantity": qty, "severity": severity, "special_phenotype": special}
        return await svc.create_request(self.ctx, self.hospital, body, self.run)

    async def get(self, qty=1, **k) -> dict:
        return (await svc.reserve(self.ctx, await self.ask(qty, **k), 60))[0]

    async def one(self, sql: str, **p):
        async with tx(self.admin) as c:
            return (await c.execute(text(sql), p)).scalar()

    async def on_shelf(self) -> int:
        return await self.one("SELECT count(*) FROM bn.blood_unit WHERE blood_bank_id=ANY(:b) AND status='AVAILABLE'", b=self.banks)

    async def close(self) -> None:
        async with tx(self.admin) as c:
            reqs = (await c.execute(text("SELECT id FROM bn.blood_request WHERE hospital_id=:h AND status NOT IN ('CANCELLED','FULFILLED')"), {"h": self.hospital})).scalars().all()
        sem = asyncio.Semaphore(8)

        async def cancel(r):
            async with sem:
                try:
                    await svc.cancel_request(self.admin, r)
                except Problem:
                    pass  # already dispatched

        await asyncio.gather(*(cancel(r) for r in reqs))
        for n in range(len(self.banks)):
            async with tx(self.bank(n)) as c:
                await c.execute(text("UPDATE bn.blood_bank SET is_operational=true WHERE id=:b"), {"b": self.banks[n]})
                await c.execute(text("UPDATE bn.blood_unit SET status='DISCARDED' WHERE status IN ('AVAILABLE','EXPIRED')"))


def units(out: dict) -> list[str]:
    return [u["unit_id"] for r in out["reservations"] for u in r["units"]]


async def refused(coro) -> str:
    """The code a call was refused with, or 'allowed'."""
    try:
        await coro
    except Problem as e:
        return e.code
    except (DBAPIError, psycopg.Error) as e:
        return sqlstate(e) or "error"
    return "allowed"


# ---------------- competing for blood ----------------
@check("Competing for blood", "120 requests hit 10 units at the same moment", "Exactly 10 succeed, each with a different unit")
async def stampede(b: Bench):
    await b.open(1)
    await b.stock(10)
    rids = [await b.ask() for _ in range(120)]
    got = [u for o in await asyncio.gather(*(svc.reserve(b.ctx, r, 60) for r in rids)) for u in units(o[0])]
    return len(got) == len(set(got)) == 10, f"{len(got)} succeeded with {len(set(got))} different units; {120 - len(got)} told there is none"


@check("Competing for blood", "A hospital's button is pressed 8 times at once", "One reservation; every press gets the same answer")
async def double_click(b: Bench):
    await b.open(1)
    await b.stock(10)
    r, key = await b.ask(2), uuid.uuid4().hex
    outs = await asyncio.gather(*(svc.reserve(b.ctx, r, 60, key) for _ in range(8)))
    fresh, same = sum(not x for _, x in outs), all(o == outs[0][0] for o, _ in outs)
    return fresh == 1 and same and await b.on_shelf() == 8, f"{fresh} reservation made, {8 - fresh} replays, answers {'identical' if same else 'DIFFER'}"


@check("Competing for blood", "Bank and hospital act on one reservation at the same instant", "One wins; the other is refused; stock stays correct")
async def tug_of_war(b: Bench):
    await b.open(1)
    await b.stock(1)
    rid = uuid.UUID((await b.get())["reservations"][0]["reservation_id"])
    codes = await asyncio.gather(refused(svc.transition(b.ctx, rid, "CANCELLED")), refused(svc.transition(b.bank(), rid, "EXPIRED")), refused(svc.transition(b.bank(), rid, "DISPATCHED")))
    return codes.count("allowed") == 1 and await b.on_shelf() == 1, f"{codes.count('allowed')} accepted, {len(codes) - codes.count('allowed')} refused, unit back on the shelf"


@check("Competing for blood", "Two transactions deadlock on purpose", "PostgreSQL detects it; a retry completes both")
async def deadlock(_b: Bench):
    r = await experiment("live", 1, False, 5)
    return r["deadlocks"] >= 1 and r["committed"] == 2, f"{r['deadlocks']} deadlock detected in {r['median_detection_ms']} ms, {r['committed']} of 2 committed"


# ---------------- medical safety ----------------
@check("Medical safety", "Wrong group next door, right group 40 km away", "The compatible unit is chosen, not the near one")
async def proximity(b: Bench):
    await b.open(0.5, 40)
    await b.stock(5, abo="A")
    (far,) = await b.stock(1, bank=1)
    out = await b.get()
    return units(out) == [far], f"Reserved the O+ unit {out['reservations'][0]['distance_km'] if out['reservations'] else '?'} km away; ignored 5 A+ units"


@check("Medical safety", "RhD-negative patient, only RhD-positive stock", "Nothing reserved automatically")
async def rhd(b: Bench):
    await b.open(1)
    await b.stock(3)
    out = await b.get(rhd="NEG")
    return out["reserved"] == 0 and await b.on_shelf() == 3, f"{out['reserved']} reserved; left for a clinician to decide"


@check("Medical safety", "Bombay (Oh) patient with plenty of O+ in stock", "Automatic matching refused")
async def bombay(b: Bench):
    await b.open(1)
    await b.stock(3)
    code = await refused(svc.reserve(b.ctx, await b.ask(special=True), 60))
    return code == "BN003", "Refused: manual review required" if code == "BN003" else f"Got {code}"


@check("Medical safety", "The only unit expires in 2 hours", "Not offered: it may not survive the journey")
async def nearly_expired(b: Bench):
    await b.open(1)
    await b.stock(1, hours=2)
    out = await b.get()
    return out["reserved"] == 0, f"{out['reserved']} reserved; request marked {out['status'].lower()}"


@check("Medical safety", "Two equal units, one expires sooner", "The sooner one goes first, so less is wasted")
async def fefo(b: Bench):
    await b.open(1, 3)
    await b.stock(1, hours=480)
    (soon,) = await b.stock(1, bank=1, hours=72)
    return units(await b.get()) == [soon], "Chose the unit with 3 days left over the one with 20"


# ---------------- scarcity ----------------
@check("Scarcity and logistics", "Need 5 units, only 3 exist, then 2 are donated", "Hold 3, report the gap, then complete the request")
async def partial(b: Bench):
    await b.open(1)
    await b.stock(3)
    r = await b.ask(5)
    a, _ = await svc.reserve(b.ctx, r, 60)
    await b.stock(2)
    z, _ = await svc.reserve(b.ctx, r, 60)
    return (a["reserved"], a["status"], z["reserved"], z["status"]) == (3, "PARTIALLY_RESERVED", 5, "RESERVED"), f"First {a['reserved']} of 5, then {z['reserved']} of 5"


@check("Scarcity and logistics", "No single bank has enough", "Split across banks, one reservation each")
async def split(b: Bench):
    await b.open(1, 2, 3)
    for i in range(3):
        await b.stock(2, bank=i)
    out = await b.get(6)
    return out["reserved"] == 6 and len(out["reservations"]) == 3, f"{out['reserved']} units from {len(out['reservations'])} banks"


@check("Scarcity and logistics", "The nearest bank goes offline", "Skipped; the next bank serves the request")
async def offline(b: Bench):
    await b.open(1, 20)
    await b.stock(2)
    (other,) = await b.stock(1, bank=1)
    async with tx(b.bank()) as c:
        await c.execute(text("UPDATE bn.blood_bank SET is_operational=false WHERE id=:b"), {"b": b.banks[0]})
    out = await b.get()
    return units(out) == [other], f"Served from {out['reservations'][0]['distance_km'] if out['reservations'] else '?'} km away"


@check("Scarcity and logistics", "A bank never answers and the hold runs out", "Late confirmation refused; the unit returns to stock")
async def lapse(b: Bench):
    await b.open(1)
    await b.stock(1)
    r = await b.ask()
    async with tx(b.ctx) as c:
        rid = (await c.execute(text("SELECT reservation_id FROM bn.claim_units(:r,60000,interval '0.3 seconds')"), {"r": r})).scalar()
    await asyncio.sleep(0.4)
    late = await refused(svc.transition(b.bank(), rid, "CONFIRMED"))
    try:
        await svc.transition(Ctx(correlation_id=b.corr, reason="hold expired"), rid, "EXPIRED")
    except DBAPIError:
        pass  # the background sweeper got there first, which is just as good
    left = await b.on_shelf()
    return late in ("BN002", "BN001") and left == 1, f"Late confirmation refused; {left} unit back on the shelf"


# ---------------- failure ----------------
@check("Failure and recovery", "The server dies after taking blood, before saving", "Everything rolls back: no lost unit, no ghost reservation")
async def crash(b: Bench):
    await b.open(1)
    await b.stock(2)
    r = await b.ask(2)
    try:
        async with tx(b.ctx) as c:
            n = len((await c.execute(text("SELECT * FROM bn.claim_units(:r,60000,interval '30 minutes')"), {"r": r})).all())
            raise ConnectionAbortedError
    except ConnectionAbortedError:
        pass
    left, ghosts = await b.on_shelf(), await b.one("SELECT count(*) FROM bn.reservation WHERE request_id=:r", r=r)
    return (n, left, ghosts) == (2, 2, 0), f"{n} units were taken, {left} are back, {ghosts} ghost reservations"


@check("Failure and recovery", "The same event is delivered 5 times", "It counts once")
async def duplicate(b: Bench):
    e = Envelope(event_id=uuid.uuid4(), event_type="UnitDiscarded", timestamp="2026-01-01T00:00:00Z", entity_id=uuid.uuid4(), correlation_id=b.corr, schema_version=1, payload={"units": 0, "reason": "Duplicate-delivery check", "simulated": True})
    done = await asyncio.gather(*(project("blood.inventory.updated", e) for _ in range(5)))
    n = await b.one("SELECT count(*) FROM bn.activity_feed WHERE event_id=:e", e=e.event_id)
    return sum(done) == n == 1, f"{sum(done)} applied, {5 - sum(done)} ignored"


def _broadcast(b: Bench, message: str) -> Envelope:
    return Envelope(event_id=uuid.uuid4(), event_type="EmergencyBroadcast", timestamp=datetime.now(UTC).isoformat(), entity_id=uuid.uuid4(), correlation_id=b.corr, schema_version=1, payload={"region": "Proving ground", "group": "O-", "message": message, "simulated": True})


@check("Failure and recovery", "One emergency alert is announced 5 times at once", "Blood banks get one message, not five")
async def one_alert(b: Bench):
    e = _broadcast(b, "Duplicate-alert check. Not a real emergency.")
    await asyncio.gather(*(project("donor.notifications", e) for _ in range(5)))
    n = await b.one("SELECT count(*) FROM bn.notification WHERE event_id=:e", e=e.event_id)
    return n == 1, f"{n} message for 5 announcements"


@check("Failure and recovery", "Someone skips a step: dispatch before confirm", "Refused by the database")
async def skip_step(b: Bench):
    await b.open(1)
    await b.stock(1)
    code = await refused(svc.transition(b.bank(), uuid.UUID((await b.get())["reservations"][0]["reservation_id"]), "DISPATCHED"))
    return code == "BN001", "Refused: invalid state change" if code == "BN001" else f"Got {code}"


# ---------------- security ----------------
@check("Security", "A hospital tries to use another hospital's request", "It cannot even tell the request exists")
async def tenant(b: Bench):
    await b.open(1)
    await b.stock(1)
    r = await b.ask()
    spy = Ctx(role="HOSPITAL", org_id=str(uuid.uuid4()), correlation_id=b.corr)
    code = await refused(svc.reserve(spy, r, 60))
    async with tx(spy) as c:
        seen = (await c.execute(text("SELECT count(*) FROM bn.blood_request"))).scalar()
    return code == "BN404" and seen == 0, f"Answer: not found. Rows visible to the intruder: {seen}"


async def _raw(sql: str) -> str:
    async def go():
        async with await psycopg.AsyncConnection.connect(settings().dsn, connect_timeout=5) as c:
            await c.execute("SELECT set_config('bn.role','ADMIN',true)")
            await c.execute(sql)

    return await refused(go())


@check("Security", "The application itself tries to rewrite the audit log", "PostgreSQL denies permission")
async def tamper(_b: Bench):
    codes = [await _raw("UPDATE bn.audit_log SET reason='nothing happened'"), await _raw("DELETE FROM bn.audit_log")]
    return codes == ["42501", "42501"], f"{codes.count('42501')} of 2 attempts denied"


@check("Security", "Code writes a second claim straight into the table", "Denied, even with every application rule bypassed")
async def bypass(_b: Bench):
    code = await _raw("INSERT INTO bn.reservation_unit SELECT gen_random_uuid(),id,'IDENTICAL',1 FROM bn.blood_unit LIMIT 1")
    return code == "42501", "Permission denied" if code == "42501" else f"Got {code}"


@check("Security", "An emergency alert hides a script and a fake link", "The email shows it as harmless text")
async def hostile_message(b: Bench):
    e = _broadcast(b, "<script>steal()</script><a href='https://evil.example'>Urgent</a>")
    await project("donor.notifications", e)
    async with tx(b.admin) as c:
        html = email_html((await c.execute(text("SELECT * FROM bn.notification WHERE event_id=:e"), {"e": e.event_id})).one())
    bad = [t for t in ("<script", "<a ") if t in html]
    return not bad and "&lt;script&gt;" in html, "Script and link shown as text" if not bad else f"Live markup got through: {bad}"


@check("Whole system", "The forecast's data is compared with the live records", "Requests, units asked for and units supplied all agree")
async def warehouse(_b: Bench):
    await etl.run(wait=True)
    r = await etl.reconcile()
    return r["agrees"], f"{r['rows'][1]:,} requests in the warehouse, {r['rows'][0]:,} in the live database"


@check("Whole system", "Every record in the live database is re-checked", "No invariant broken after all of the above")
async def invariants(b: Bench):
    r = await simulation.integrity(b.admin)
    return not any(r.values()), f"{len(r)} integrity checks, {sum(r.values())} violations"


def catalogue() -> list[dict]:
    return [{"id": i, "group": g, "title": t, "expect": e} for i, (g, t, e, _) in enumerate(CHECKS)]


async def run_all(user_id: str) -> AsyncIterator[dict]:
    run, corr = uuid.uuid4(), f"check-{uuid.uuid4()}"
    async with tx(Ctx(role="ADMIN", correlation_id=corr)) as c:
        await c.execute(text("INSERT INTO bn.simulation_run (id,params,status,started_by) VALUES (:i,CAST(:p AS jsonb),'CHECKS',CAST(:u AS uuid))"), {"i": run, "p": json.dumps({"kind": "checks"}), "u": user_id or None})
    for i, (_, _, _, fn) in enumerate(CHECKS):
        yield {"id": i, "state": "running"}
        b, t0 = Bench(fn.__name__, i, run, corr), time.perf_counter()
        try:
            ok, saw = await asyncio.wait_for(fn(b), 30)
        except Exception as e:  # noqa: BLE001 - a crash is a failed check, never a silent one
            ok, saw = False, f"Unexpected {type(e).__name__}: {str(e)[:160]}"
        ms = round((time.perf_counter() - t0) * 1000)
        try:
            await b.close()
        except Exception as e:  # noqa: BLE001
            ok, saw = False, f"{saw}. Clean-up failed: {type(e).__name__}"
        yield {"id": i, "state": "passed" if ok else "failed", "saw": saw, "ms": ms}
