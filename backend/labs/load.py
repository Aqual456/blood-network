"""HTTP load test of the critical path: create request, then reserve.  python -m labs.load
Closed loop: every virtual hospital waits for its answer before sending the next request."""

import argparse
import asyncio
import json
import random
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from uuid import uuid4

import httpx

from app.seed import COMPONENTS, DEMO_PASSWORD, GROUPS


async def client(o: argparse.Namespace, users: int) -> tuple:
    lat: dict[str, list[float]] = {"create": [], "reserve": []}
    codes, failures, end = Counter(), Counter(), time.monotonic() + o.seconds
    async with httpx.AsyncClient(base_url=o.url + "/api/v1", timeout=30, limits=httpx.Limits(max_connections=users)) as c:
        tok = (await c.post("/auth/login", json={"email": "hospital@bloodnet.example", "password": DEMO_PASSWORD})).json()["access_token"]
        c.headers["Authorization"] = f"Bearer {tok}"

        async def call(kind, *args, **kw):
            t = time.perf_counter()
            try:
                r = await c.post(*args, **kw)
            except httpx.TransportError as e:
                codes[599] += 1  # connection-level failure: counts as an error, never hidden
                failures[type(e).__name__] += 1
                return httpx.Response(599)
            lat[kind].append((time.perf_counter() - t) * 1000)
            codes[r.status_code] += 1
            return r

        async def user():
            while time.monotonic() < end:
                g = random.choices(GROUPS, [x[-1] for x in GROUPS])[0]
                comp = random.choices(COMPONENTS, [x[-1] for x in COMPONENTS])[0][0]
                r = await call("create", "/requests", json={"patient_ref": "LOAD", "abo": g[0], "rhd": g[1], "component": comp, "quantity": random.randint(1, 3), "severity": "CRITICAL"})
                if r.status_code == 201:
                    await call("reserve", f"/requests/{r.json()['id']}/reserve", headers={"Idempotency-Key": uuid4().hex})

        await asyncio.gather(*(user() for _ in range(users)))
    return lat, codes, failures


def run(o, users):
    return asyncio.run(client(o, users))


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--url", default="http://localhost:8000")
    a.add_argument("--users", type=int, default=50)
    a.add_argument("--seconds", type=int, default=20)
    o = a.parse_args()
    # At most 25 users per process: one Python client saturates a core long before the API does,
    # and would then report its own queueing as server latency.
    procs = -(-o.users // 25)
    share = [o.users // procs + (i < o.users % procs) for i in range(procs)]
    with ProcessPoolExecutor(procs) as pool:
        parts = list(pool.map(run, [o] * procs, share))
    codes, failures = sum((p[1] for p in parts), Counter()), sum((p[2] for p in parts), Counter())
    n = sum(codes.values())
    out = {"users": o.users, "client_processes": procs, "seconds": o.seconds, "requests": n, "per_s": round(n / o.seconds), "status": dict(codes), "transport_failures": dict(failures),
           "error_rate": round(sum(v for k, v in codes.items() if k >= 500) / n, 4)}  # fmt: skip
    for k in ("create", "reserve"):
        v = sorted(x for p in parts for x in p[0][k])
        out[k + "_ms"] = {f"p{q}": round(v[min(len(v) - 1, len(v) * q // 100)], 1) for q in (50, 95, 99)}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
