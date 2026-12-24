"""Integration tests need a real PostgreSQL with PostGIS: locks, RLS and constraints cannot be mocked."""

import os
import sys
from uuid import uuid4

HOST = os.environ.get("BN_TEST_HOST", "localhost:5432")
os.environ |= {
    "BN_DSN": f"postgresql://bn_app:bn_app_dev@{HOST}/bloodnet_test", "BN_OWNER_DSN": f"postgresql://bn_owner:bn_owner_dev@{HOST}/bloodnet_test",
    "BN_ENV": "development", "BN_LOGIN_LIMIT_PER_MINUTE": "8", "BN_KAFKA_BOOTSTRAP": "", "BN_REDIS_URL": "",
}  # fmt: skip

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app import seed
from app.config import settings
from app.db import Ctx, dispose
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def database():
    command.upgrade(Config("alembic.ini"), "head")
    sys.argv = ["seed", "--reset", "--scale", "0.05"]
    seed.main()


@pytest.fixture
def db():
    """Owner connection: arrange and assert without RLS in the way."""
    with psycopg.connect(settings().owner_dsn, autocommit=True, row_factory=psycopg.rows.namedtuple_row) as c:
        yield c


@pytest.fixture(scope="session")
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test/api/v1") as c:
        yield c
    await dispose()


async def _login(client, who):
    r = await client.post("/auth/login", json={"email": f"{who}@bloodnet.example", "password": seed.DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
async def admin(client):
    return await _login(client, "admin")


@pytest.fixture(scope="session")
async def hospital(client):
    return await _login(client, "hospital")


@pytest.fixture(scope="session")
async def bank(client):
    return await _login(client, "bank")


class World:
    """An isolated island: its own hospital and banks far out at sea, so tests cannot share stock."""

    n = 0

    def __init__(self, db, bank_offsets_km=(1.0,)):
        World.n += 1
        self.db, self.lat, self.lon = db, -40.0 + World.n % 60, -150.0 + (World.n * 7) % 100
        self.hospital = db.execute("INSERT INTO bn.hospital (name,district_id,location) VALUES ('T',1,ST_MakePoint(%s,%s)::geography) RETURNING id", (self.lon, self.lat)).fetchone().id
        self.banks = [db.execute("INSERT INTO bn.blood_bank (name,district_id,location) VALUES ('T',1,ST_Project(ST_MakePoint(%s,%s)::geography,%s,0.5)) RETURNING id", (self.lon, self.lat, km * 1000)).fetchone().id for km in bank_offsets_km]
        self.ctx = Ctx(role="HOSPITAL", org_id=str(self.hospital), user_id=str(uuid4()), correlation_id="test-corr")
        self.bank_ctx = Ctx(role="BLOOD_BANK", org_id=str(self.banks[0]), user_id=str(uuid4()), correlation_id="test-corr")

    def units(self, n=1, abo="O", rhd="POS", component="RED_CELLS", bank=0, expires="20 days"):
        return [self.db.execute("INSERT INTO bn.blood_unit (blood_bank_id,unit_no,batch_no,abo,rhd,component,collected_at,expires_at) VALUES (%s,%s,'B',%s,%s,%s,now()-interval '1 day',clock_timestamp()+%s::interval) RETURNING id",
                                (self.banks[bank], uuid4().hex, abo, rhd, component, expires)).fetchone().id for _ in range(n)]  # fmt: skip

    def request(self, qty=1, abo="O", rhd="POS", component="RED_CELLS", severity="CRITICAL"):
        return self.db.execute("INSERT INTO bn.blood_request (hospital_id,patient_ref,abo,rhd,component,quantity,severity) VALUES (%s,'P',%s,%s,%s,%s,%s) RETURNING id",
                               (self.hospital, abo, rhd, component, qty, severity)).fetchone().id  # fmt: skip

    def status(self, unit):
        return self.db.execute("SELECT status FROM bn.blood_unit WHERE id=%s", (unit,)).fetchone().status


@pytest.fixture
def world(db):
    return lambda *a, **k: World(db, *a, **k)


@pytest.fixture(autouse=True)
def invariants_hold_after_every_test(request, database):
    yield
    if "expect_corruption" in request.keywords:
        return
    with psycopg.connect(settings().owner_dsn) as c:
        bad = [r for r in c.execute("SELECT * FROM bn.integrity_report()").fetchall() if r[1]]
        assert not bad, f"invariant broken by {request.node.name}: {bad}"
