"""Deadlock laboratory: occurrence -> detection -> recovery -> prevention.   python -m labs.deadlock"""

import argparse
import asyncio
import json
import random
import time
from uuid import uuid4

import asyncpg

from app.config import settings


async def _pair(dsn, run, ordered: bool, attempts: int) -> dict:
    """Two transactions each need units 1 and 2. A takes 1 then 2; B takes 2 then 1."""
    a, b = await asyncpg.connect(dsn), await asyncpg.connect(dsn)
    barrier = asyncio.Barrier(2)
    stats = {"deadlocks": 0, "detect_ms": [], "gave_up": 0, "committed": 0}

    async def worker(conn, order):
        order = sorted(order) if ordered else order
        for n in range(attempts):
            t0 = time.perf_counter()
            try:
                async with conn.transaction():
                    await conn.execute("SELECT 1 FROM lab.unit WHERE run=$1 AND id=$2 FOR UPDATE", run, order[0])
                    if n == 0 and not ordered:
                        await barrier.wait()  # guarantee the overlap on the first try
                    t0 = time.perf_counter()
                    await conn.execute("SELECT 1 FROM lab.unit WHERE run=$1 AND id=$2 FOR UPDATE", run, order[1])
                    await conn.execute("INSERT INTO lab.booking (run,unit_id,contender) SELECT $1,x,$2 FROM unnest($3::int[]) x", run, conn.get_server_pid(), order)
                stats["committed"] += 1
                return
            except asyncpg.DeadlockDetectedError as e:
                assert e.sqlstate == "40P01"
                stats["deadlocks"] += 1
                stats["detect_ms"].append((time.perf_counter() - t0) * 1000)
                await asyncio.sleep(random.uniform(0, 0.02 * 2**n))  # full jitter: rivals must not collide in step
        stats["gave_up"] += 1

    await asyncio.gather(worker(a, [1, 2]), worker(b, [2, 1]))
    await a.close()
    await b.close()
    return stats


async def experiment(name: str, rounds: int, ordered: bool, attempts: int) -> dict:
    dsn, run = settings().dsn, uuid4()
    c = await asyncpg.connect(dsn)
    await c.execute("INSERT INTO lab.unit (run,id) VALUES ($1,1),($1,2)", run)
    t0 = time.perf_counter()
    out = [await _pair(dsn, run, ordered, attempts) for _ in range(rounds)]
    wall = time.perf_counter() - t0
    rows = await c.fetchval("SELECT count(*) FROM lab.booking WHERE run=$1", run)
    await c.execute("DELETE FROM lab.booking WHERE run=$1", run)
    await c.execute("DELETE FROM lab.unit WHERE run=$1", run)
    await c.close()
    det = sorted(x for o in out for x in o["detect_ms"])
    committed = sum(o["committed"] for o in out)
    assert rows == committed * 2, "a rolled-back attempt left rows behind"  # retry is safe: nothing applied twice
    return {"experiment": name, "transactions": rounds * 2, "committed": committed, "deadlocks": sum(o["deadlocks"] for o in out),
            "gave_up": sum(o["gave_up"] for o in out), "median_detection_ms": round(det[len(det) // 2]) if det else None, "wall_s": round(wall, 2)}  # fmt: skip


async def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--rounds", type=int, default=5)
    r = a.parse_args().rounds
    for args in (("1 detection only, no retry", r, False, 1), ("2 detection + bounded retry with jitter", r, False, 5), ("3 prevention: ascending lock order", r, True, 1)):
        print(json.dumps(await experiment(*args)))


if __name__ == "__main__":
    asyncio.run(main())
