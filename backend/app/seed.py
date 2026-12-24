"""Reproducible synthetic data.   python -m app.seed [--reset] [--scale 1.0] [--seed 42]

District coordinates are real (approximate headquarters). Every hospital, blood bank, donor,
unit and request is invented."""

import argparse
import math
import random
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg

from app.config import settings
from app.domain.compatibility import SHELF_LIFE_DAYS
from app.security import encrypt_field, hash_password

DEMO_PASSWORD = "Demo-Bl00d-Network"  # noqa: S105 - development only, refused elsewhere
STATES = {
    ("KA", "Karnataka"): "Bengaluru Urban,12.97,77.59,9;Mysuru,12.30,76.64,4;Belagavi,15.85,74.50,3;Dakshina Kannada,12.87,74.88,3;Kalaburagi,17.33,76.83,2;Dharwad,15.46,75.01,3;Shivamogga,13.93,75.57,2;Ballari,15.14,76.92,2",
    ("MH", "Maharashtra"): "Mumbai,19.02,72.86,10;Pune,18.52,73.86,8;Nagpur,21.15,79.09,5;Nashik,20.00,73.79,4;Chhatrapati Sambhajinagar,19.88,75.34,3;Kolhapur,16.70,74.24,3;Solapur,17.66,75.91,3;Amravati,20.93,77.78,2",
    ("TN", "Tamil Nadu"): "Chennai,13.08,80.27,9;Coimbatore,11.02,76.96,5;Madurai,9.93,78.12,4;Tiruchirappalli,10.79,78.70,3;Salem,11.66,78.15,3;Tirunelveli,8.71,77.76,2;Vellore,12.92,79.13,2;Thanjavur,10.79,79.14,2",
    ("KL", "Kerala"): "Thiruvananthapuram,8.52,76.94,4;Ernakulam,9.98,76.28,5;Kozhikode,11.26,75.78,4;Thrissur,10.53,76.21,3;Kollam,8.89,76.61,2;Kannur,11.87,75.37,2;Kottayam,9.59,76.52,2;Palakkad,10.79,76.65,2",
    ("DL", "Delhi"): "New Delhi,28.61,77.21,5;South Delhi,28.53,77.22,4;North Delhi,28.70,77.20,3;East Delhi,28.63,77.30,3;West Delhi,28.66,77.10,3",
}
GROUPS = [("O", "POS", 35), ("B", "POS", 30.5), ("A", "POS", 21), ("AB", "POS", 8), ("O", "NEG", 2), ("B", "NEG", 1.7), ("A", "NEG", 1.3), ("AB", "NEG", 0.5)]
CODES = {"RED_CELLS": "RBC", "PLATELETS": "PLT", "PLASMA": "FFP", "WHOLE_BLOOD": "WB", "CRYO": "CRYO"}
COMPONENTS = [("RED_CELLS", 58), ("PLATELETS", 14), ("PLASMA", 18), ("WHOLE_BLOOD", 6), ("CRYO", 4)]
H1 = "Sunrise,Lakeview,Green Valley,Unity,Silver Oak,Riverbend,New Dawn,Hillcrest,Lotus Grove,Banyan,Meridian,Harbour,Starlight,Evergreen,Neem Tree,Coral".split(",")
H2 = "General Hospital,Multispeciality Hospital,Trauma Centre,Maternity Hospital,Children's Hospital,Medical Centre".split(",")


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--reset", action="store_true", help="delete ALL application data first")
    a.add_argument("--if-empty", action="store_true", help="do nothing when data is already present")
    a.add_argument("--scale", type=float, default=1.0)
    a.add_argument("--seed", type=int, default=42)
    o = a.parse_args()
    if settings().env != "development":
        sys.exit("refusing to seed: BN_ENV is not 'development'")
    rng, t0 = random.Random(o.seed), time.time()
    uid = lambda: str(uuid.UUID(int=rng.getrandbits(128), version=4))  # noqa: E731
    now = datetime.now(UTC).replace(microsecond=0)
    weigh = lambda t: rng.choices(t, [x[-1] for x in t])[0]  # noqa: E731

    with psycopg.connect(settings().owner_dsn) as db, db.cursor() as cur:
        cur.execute("SET bn.seeding='on'")
        if cur.execute("SELECT 1 FROM bn.hospital LIMIT 1").fetchone():
            if o.if_empty:
                return print("data already present, nothing to do")
            if not o.reset:
                sys.exit("data already present; use --reset to replace it")
            cur.execute("TRUNCATE dw.fact_requests,dw.dim_hospital,dw.dim_district,dw.etl_run,dw.forecast,dw.forecast_run RESTART IDENTITY")
            cur.execute("TRUNCATE bn.notification,bn.admin_invite,bn.district,bn.hospital,bn.blood_bank,bn.app_user,bn.refresh_token,bn.donor,bn.blood_unit,bn.simulation_run,bn.blood_request,bn.reservation,"
                        "bn.reservation_unit,bn.idempotency_key,bn.outbox_event,bn.processed_event,bn.activity_feed,bn.audit_log RESTART IDENTITY")  # fmt: skip

        def copy(cols: str, rows) -> int:
            n = 0
            with cur.copy(f"COPY bn.{cols} FROM STDIN") as c:
                for r in rows:
                    c.write_row(r)
                    n += 1
            return n

        def near(d, km):
            r, t = km * math.sqrt(rng.random()), rng.random() * 2 * math.pi
            return f"SRID=4326;POINT({d['lon'] + r * math.cos(t) / (111 * math.cos(math.radians(d['lat']))):.5f} {d['lat'] + r * math.sin(t) / 111:.5f})"

        ds = []
        for (code, state), spec in STATES.items():
            for part in spec.split(";"):
                n, lat, lon, w = part.split(",")
                ds.append({"id": len(ds) + 1, "name": n, "code": code, "state": state, "lat": float(lat), "lon": float(lon), "w": int(w)})
        copy("district (id,name,state_code,state_name,centroid)", ((d["id"], d["name"], d["code"], d["state"], f"SRID=4326;POINT({d['lon']} {d['lat']})") for d in ds))

        nh, nb = max(20, round(1000 * o.scale)), max(len(ds), round(160 * o.scale))
        spread = lambda n: [*ds, *rng.choices(ds, [d["w"] for d in ds], k=n - len(ds))] if n >= len(ds) else rng.sample(ds, n)  # noqa: E731
        hosp = [(uid(), d) for d in spread(nh)]
        copy("hospital (id,name,district_id,location)", ((h, f"{rng.choice(H1)} {rng.choice(H2)} {i + 1}, {d['name']}", d["id"], near(d, 14 if d["code"] != "DL" else 5)) for i, (h, d) in enumerate(hosp)))
        banks = [(uid(), d) for d in spread(nb)]
        copy("blood_bank (id,name,district_id,location)", ((b, f"{rng.choice(H1)} Blood Centre {i + 1}, {d['name']}", d["id"], near(d, 11 if d["code"] != "DL" else 5)) for i, (b, d) in enumerate(banks)))

        # Uneven stock per district and group, so shortages are real rather than drawn on.
        luck = {(d["id"], g[0], g[1]): rng.lognormvariate(-0.15, 0.75) for d in ds for g in GROUPS}

        def units():
            for bi, (b, d) in enumerate(banks):
                for g in GROUPS:
                    for c, cw in COMPONENTS:
                        lam = 200 * g[2] / 100 * cw / 100 * luck[(d["id"], g[0], g[1])]
                        k = int(lam) + (rng.random() < lam % 1)
                        life = SHELF_LIFE_DAYS[c]
                        for j in range(k * 2):  # half on the shelf, half history
                            live = j < k
                            col = now - timedelta(days=rng.uniform(0.1, life * 0.97) if live else life + rng.uniform(1, 60))
                            st = "AVAILABLE" if live else rng.choices(["DISPATCHED", "EXPIRED"], [88, 12])[0]
                            yield uid(), b, f"BN{bi:03d}-{CODES[c]}-{g[0]}{g[1][0]}-{j:04d}", f"B{col:%y%m%d}", g[0], g[1], c, col, col + timedelta(days=life), f'{{"location":"R{rng.randint(1, 9)}"}}', st

        nu = copy("blood_unit (id,blood_bank_id,unit_no,batch_no,abo,rhd,component,collected_at,expires_at,storage,status)", units())

        days = 180
        hw = [d["w"] * rng.lognormvariate(0, 0.5) for _, d in hosp]

        def requests():
            for day in range(days, 0, -1):
                at = now - timedelta(days=day)
                # weekly rhythm (quieter Sundays) and a yearly one that peaks around September
                level = 1100 * o.scale * (0.72 if at.weekday() == 6 else 1.06) * (1 + 0.18 * math.cos(2 * math.pi * (at.timetuple().tm_yday - 258) / 365)) * rng.uniform(0.92, 1.08)
                for h, _d in rng.choices(hosp, hw, k=max(1, int(level))):
                    g, c = weigh(GROUPS), weigh(COMPONENTS)[0]
                    q = rng.choice([1, 1, 2, 2, 2, 3, 4])
                    got = q if rng.random() < (0.93 if g[1] == "POS" else 0.78) else rng.randint(0, q - 1)
                    ts = at + timedelta(seconds=rng.uniform(0, 86399))
                    if ts >= now - timedelta(hours=25):
                        continue  # keep the last day clear for live requests
                    yield uid(), h, f"HIST-{rng.getrandbits(36):09x}", g[0], g[1], c, q, got, rng.choices(["ROUTINE", "URGENT", "CRITICAL"], [70, 23, 7])[0], "FULFILLED" if got == q else "UNMET", ts, ts, ts + timedelta(seconds=rng.lognormvariate(5, 0.8)) if got else None

        nr = copy("blood_request (id,hospital_id,patient_ref,abo,rhd,component,quantity,fulfilled_quantity,severity,status,created_at,updated_at,first_reserved_at)", requests())

        def donors():
            for b, _ in banks:
                for _i in range(8):
                    did, g, phone = uid(), weigh(GROUPS), f"+9100000{rng.randint(0, 99999):05d}"  # not a dialable Indian mobile range
                    ct, nonce, kid = encrypt_field(phone, aad=did)
                    yield did, b, f"Donor {did[:4].upper()}", g[0], g[1], ct, nonce, kid, phone[-2:]

        nd = copy("donor (id,blood_bank_id,display_name,abo,rhd,phone_ciphertext,phone_nonce,phone_key_id,phone_last2)", donors())

        pw = hash_password(DEMO_PASSWORD)
        h0 = next(h for h, d in hosp if d["name"] == "Bengaluru Urban")
        b0 = next(b for b, d in banks if d["name"] == "Bengaluru Urban")
        copy("app_user (email,password_hash,role,hospital_id,blood_bank_id,status)", [("admin@bloodnet.example", pw, "ADMIN", None, None, "ACTIVE"), ("hospital@bloodnet.example", pw, "HOSPITAL", h0, None, "ACTIVE"), ("bank@bloodnet.example", pw, "BLOOD_BANK", None, b0, "ACTIVE")])
        db.commit()
        db.autocommit = True
        cur.execute("VACUUM ANALYZE")
    print(f"districts={len(ds)} hospitals={nh} blood_banks={nb} units={nu} requests={nr} donors={nd} in {time.time() - t0:.1f}s")
    print(f"sign in as admin@ / hospital@ / bank@bloodnet.example with password: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
