"""Query-optimisation laboratory: the original and the revised form of three real queries, same
data, same session, with results checked for equality.   python -m labs.perf [--plans]"""

import argparse
import json
import statistics

import psycopg

from app.config import settings

MATCH_BEFORE = """
SELECT u.id FROM bn.blood_unit u JOIN bn.blood_bank b ON b.id=u.blood_bank_id JOIN bn.hospital h ON h.id=%(h)s
  JOIN bn.compatibility_rule r ON r.component=u.component AND r.unit_abo=u.abo AND r.unit_rhd=u.rhd AND r.recipient_abo='AB' AND r.recipient_rhd='POS' AND r.verdict<>'REVIEW'
 WHERE u.component='RED_CELLS' AND u.status='AVAILABLE' AND u.expires_at>now()+interval '24 hours' AND b.is_operational AND ST_Distance(b.location,h.location)<=120000
 ORDER BY width_bucket(ST_Distance(b.location,h.location),bn.distance_bands('CRITICAL')), array_position(enum_range(NULL::bn.compat_verdict),r.verdict), u.expires_at, ST_Distance(b.location,h.location), u.id LIMIT 3"""
MATCH_AFTER = "SELECT unit_id FROM bn.rank_units(%(h)s,'RED_CELLS','AB','POS','CRITICAL',120000,false,19) ORDER BY k1,k2,expires_at,distance_m,unit_id LIMIT 3"
EXPIRY = "SELECT id FROM bn.blood_unit WHERE status IN ('AVAILABLE','RESERVED') AND expires_at<=now()+interval '6 hours' ORDER BY expires_at,id"
MONTHLY_BEFORE = """
SELECT m, sum(quantity-fulfilled_quantity) FROM (SELECT to_char(created_at AT TIME ZONE 'Asia/Kolkata','YYYY-MM') m, quantity, fulfilled_quantity, status, created_at FROM bn.blood_request) x
 WHERE status='UNMET' AND to_char(created_at AT TIME ZONE 'Asia/Kolkata','YYYY-MM') = to_char((now()-interval '1 month') AT TIME ZONE 'Asia/Kolkata','YYYY-MM') GROUP BY m"""
MONTHLY_AFTER = """
SELECT to_char(min(created_at) AT TIME ZONE 'Asia/Kolkata','YYYY-MM'), sum(quantity-fulfilled_quantity) FROM bn.blood_request
 WHERE status='UNMET' AND created_at >= (date_trunc('month',(now()-interval '1 month') AT TIME ZONE 'Asia/Kolkata')) AT TIME ZONE 'Asia/Kolkata'
   AND created_at < (date_trunc('month',now() AT TIME ZONE 'Asia/Kolkata')) AT TIME ZONE 'Asia/Kolkata'"""
CASES = [
    ("nearby inventory", MATCH_BEFORE, MATCH_AFTER, None, "ST_DWithin uses the GiST index; each bank and group cell reads its first units from a partial FEFO index"),
    ("expiring inventory", EXPIRY, EXPIRY, "DROP INDEX bn.blood_unit_expiry_ix", "partial index on expires_at covering live stock only"),
    ("monthly unmet demand", MONTHLY_BEFORE, MONTHLY_AFTER, "DROP INDEX bn.blood_request_unmet_ix", "a range on the bare column plus a covering partial index gives an index-only scan; rewriting the SQL alone gained only 1.1x"),
]


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--plans", action="store_true")
    a.add_argument("--runs", type=int, default=30)
    o = a.parse_args()
    with psycopg.connect(settings().owner_dsn) as c:
        c.execute("SET jit=off")
        h = c.execute("SELECT id FROM bn.hospital WHERE district_id=1 ORDER BY id LIMIT 1").fetchone()[0]
        c.execute("SET max_parallel_workers_per_gather=0")  # compare algorithms, not core counts

        def measure(sql):
            ms, plan, rows = [], "", c.execute(sql, {"h": h}).fetchall()
            for _ in range(o.runs):
                plan = c.execute("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + sql, {"h": h}).fetchone()[0][0]
                ms.append(plan["Execution Time"])
            if o.plans:
                print("\n".join(r[0] for r in c.execute("EXPLAIN (ANALYZE,BUFFERS) " + sql, {"h": h})))
            return {"median_ms": round(statistics.median(ms), 2), "buffers": plan["Plan"]["Shared Hit Blocks"] + plan["Plan"]["Shared Read Blocks"]}, rows

        for name, before, after, setup, why in CASES:
            with c.transaction(force_rollback=True):  # dropping the index is undone afterwards
                if setup:
                    c.execute(setup)
                b, rb = measure(before)
            x, ra = measure(after)
            assert rb == ra, f"{name}: the two queries disagree"
            print(json.dumps({"query": name, "before": b, "after": x, "speedup": round(b["median_ms"] / x["median_ms"], 1), "rows": len(ra), "why": why}))


if __name__ == "__main__":
    main()
