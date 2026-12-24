"""Incremental load from the transactional tables into the star schema.

Re-running is harmless: rows are upserted by request_id. The window starts 10 minutes BEFORE the
last watermark, because a transaction can commit after a later-stamped one; a strict
"updated_at > watermark" would skip it for ever."""

import time

from sqlalchemy import text

from app.db import system_ctx, tx

OVERLAP = "10 minutes"
TZ = "Asia/Kolkata"  # a "day" is an Indian calendar day, not a UTC one


async def run(wait: bool = False) -> dict:
    t0 = time.perf_counter()
    async with tx(system_ctx("etl")) as c:
        await c.execute(text("SET LOCAL statement_timeout='180s'"))
        if wait:  # a person asked: queue behind a load in progress instead of skipping
            await c.execute(text("SET LOCAL lock_timeout='120s'"))
            await c.execute(text("SELECT pg_advisory_xact_lock(4343002)"))
        elif not (await c.execute(text("SELECT pg_try_advisory_xact_lock(4343002)"))).scalar():
            return {"rows": 0, "skipped": "another load is running"}
        mark = (await c.execute(text("SELECT max(watermark) FROM dw.etl_run"))).scalar()
        high = (await c.execute(text("SELECT clock_timestamp()"))).scalar()
        await c.execute(text("INSERT INTO dw.dim_district (district_id,name,state_name) SELECT id,name,state_name FROM bn.district ON CONFLICT (district_id) DO UPDATE SET name=excluded.name,state_name=excluded.state_name"
                             " WHERE (dim_district.name,dim_district.state_name) IS DISTINCT FROM (excluded.name,excluded.state_name)"))  # fmt: skip
        await c.execute(text("""INSERT INTO dw.dim_hospital (hospital_id,name,district_key) SELECT h.id,h.name,d.district_key FROM bn.hospital h JOIN dw.dim_district d ON d.district_id=h.district_id WHERE NOT h.is_test
              ON CONFLICT (hospital_id) DO UPDATE SET name=excluded.name,district_key=excluded.district_key WHERE (dim_hospital.name,dim_hospital.district_key) IS DISTINCT FROM (excluded.name,excluded.district_key)"""))  # fmt: skip
        # Drills, checks and live traffic are not demand, so they never enter the warehouse.
        n = (await c.execute(text(f"""INSERT INTO dw.fact_requests SELECT q.id,to_char(q.created_at AT TIME ZONE '{TZ}','YYYYMMDD')::int,g.blood_group_key,h.district_key,h.hospital_key,q.component::text,
                q.quantity,q.fulfilled_quantity,q.quantity-q.fulfilled_quantity,extract(epoch FROM q.first_reserved_at-q.created_at),q.status::text
              FROM bn.blood_request q JOIN dw.dim_hospital h ON h.hospital_id=q.hospital_id JOIN dw.dim_blood_group g ON g.label=q.abo||CASE q.rhd WHEN 'POS' THEN '+' ELSE '-' END
              WHERE q.simulation_id IS NULL AND (CAST(:m AS timestamptz) IS NULL OR q.updated_at>=CAST(:m AS timestamptz)-interval '{OVERLAP}')
              ON CONFLICT (request_id) DO UPDATE SET fulfilled_quantity=excluded.fulfilled_quantity,unfulfilled_quantity=excluded.unfulfilled_quantity,response_time_seconds=excluded.response_time_seconds,request_status=excluded.request_status
              WHERE (fact_requests.fulfilled_quantity,fact_requests.response_time_seconds,fact_requests.request_status) IS DISTINCT FROM (excluded.fulfilled_quantity,excluded.response_time_seconds,excluded.request_status)"""), {"m": mark})).rowcount  # noqa: S608 - constants  # fmt: skip
        ms = round((time.perf_counter() - t0) * 1000)
        await c.execute(text("INSERT INTO dw.etl_run (watermark,rows_upserted,duration_ms) VALUES (:w,:n,:ms)"), {"w": high, "n": n, "ms": ms})
    return {"rows": n, "ms": ms}


async def reconcile() -> dict:
    """The warehouse must agree with the source. Differences are allowed only for the last minutes."""
    async with tx(system_ctx("reconcile")) as c:
        r = (await c.execute(text("""WITH w AS (SELECT max(watermark) m FROM dw.etl_run),
              s AS (SELECT count(*) n,coalesce(sum(quantity),0) q,coalesce(sum(fulfilled_quantity),0) f FROM bn.blood_request WHERE simulation_id IS NULL AND updated_at<(SELECT m FROM w)),
              d AS (SELECT count(*) n,coalesce(sum(requested_quantity),0) q,coalesce(sum(fulfilled_quantity),0) f FROM dw.fact_requests)
              SELECT s.n sn,d.n dn,s.q sq,d.q dq,s.f sf,d.f df FROM s,d"""))).one()  # fmt: skip
    return {"rows": [r.sn, r.dn], "requested": [r.sq, r.dq], "fulfilled": [r.sf, r.df], "agrees": (r.sn, r.sq, r.sf) == (r.dn, r.dq, r.df)}
