"""Double-booking laboratory. Same workload, two reservation algorithms, isolated tables.

naive  SELECT a free unit, think, INSERT booking, UPDATE unit. Each request IS one transaction,
       which shows that "using a transaction" alone does not prevent the race.
safe   the same steps, but the SELECT takes the row lock with FOR UPDATE SKIP LOCKED.

`think_ms` stands for work between read and write (validation, a slow network). It widens the
race window; it is applied equally to both strategies and reported with the result.
"""

import argparse
import asyncio
import json
import random
import time
from uuid import uuid4

from sqlalchemy import text

from app.db import dispose, engine


async def race(strategy: str, contenders: int, units: int, think_ms: float = 3) -> dict:
    run, lat, won = uuid4(), [], 0
    lock = " FOR UPDATE SKIP LOCKED" if strategy == "safe" else ""
    pick = text(f"SELECT id FROM lab.unit WHERE run=:r AND status='AVAILABLE' ORDER BY id LIMIT 1{lock}")  # noqa: S608 - constant suffix
    async with engine().begin() as c:
        await c.execute(text("INSERT INTO lab.unit (run,id) SELECT :r,g FROM generate_series(1,:n) g"), {"r": run, "n": units})

    async def contender(i: int) -> None:
        nonlocal won
        async with engine().begin() as c:
            t0 = time.perf_counter()  # after checkout: measures the transaction, not the queue
            uid = (await c.execute(pick, {"r": run})).scalar()
            if uid is not None:
                await asyncio.sleep(random.uniform(0, think_ms) / 1000)
                await c.execute(text("INSERT INTO lab.booking (run,unit_id,contender) VALUES (:r,:u,:c)"), {"r": run, "u": uid, "c": i})
                await c.execute(text("UPDATE lab.unit SET status='RESERVED' WHERE run=:r AND id=:u"), {"r": run, "u": uid})
                won += 1
        lat.append((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    await asyncio.gather(*(contender(i) for i in range(contenders)))
    wall = time.perf_counter() - t0
    async with engine().begin() as c:
        dbl, extra, sold = (await c.execute(text("""SELECT count(*) FILTER (WHERE n>1), coalesce(sum(n-1),0), count(*)
              FROM (SELECT count(*) n FROM lab.booking WHERE run=:r GROUP BY unit_id) x"""), {"r": run})).one()  # fmt: skip
        await c.execute(text("DELETE FROM lab.booking WHERE run=:r"), {"r": run})
        await c.execute(text("DELETE FROM lab.unit WHERE run=:r"), {"r": run})
    lat.sort()
    return {"strategy": strategy, "contenders": contenders, "units": units, "think_ms": think_ms, "told_success": won, "distinct_units": sold,
            "double_booked_units": dbl, "patients_without_blood": int(extra), "throughput_per_s": round(contenders / wall),
            "tx_ms": {f"p{q}": round(lat[min(len(lat) - 1, len(lat) * q // 100)], 1) for q in (50, 95, 99)}}  # fmt: skip


async def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--contenders", type=int, default=1000)
    a.add_argument("--units", type=int, default=200)
    o = a.parse_args()
    for s in ("naive", "safe"):
        print(json.dumps(await race(s, o.contenders, o.units), indent=2))
    await dispose()


if __name__ == "__main__":
    asyncio.run(main())
