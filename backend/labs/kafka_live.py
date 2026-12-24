"""End-to-end check against a REAL broker, in three phases around a broker outage.

    python -m labs.kafka_live before    # broker up
    (stop the broker)
    python -m labs.kafka_live outage    # reservations must keep working
    (start the broker)
    python -m labs.kafka_live after     # everything must arrive, exactly once in the read model
"""

import asyncio
import json
import random
import sys
import tempfile
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from confluent_kafka import Consumer, Producer, TopicPartition
from sqlalchemy import text

from app.config import settings
from app.db import Ctx, dispose, tx
from app.services import reservations as svc
from app.services.outbox import TOPICS

STATE = Path(tempfile.gettempdir()) / "bn-kafka-live.json"
ADMIN = Ctx(role="ADMIN", correlation_id=f"kafka-{uuid.uuid4()}", reason="kafka check")
failures: list[str] = []


def report(name: str, ok: bool, detail: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)
    if not ok:
        failures.append(name)


async def one(sql: str, **p):
    async with tx(ADMIN) as c:
        return (await c.execute(text(sql), p)).scalar()


async def work(n: int) -> tuple[int, int, float]:
    """n real requests and reservations. Returns (first outbox id, requests answered, seconds)."""
    start, run = await one("SELECT coalesce(max(id),0) FROM bn.outbox_event"), uuid.uuid4()
    async with tx(ADMIN) as c:
        await c.execute(text("INSERT INTO bn.simulation_run (id,params,status) VALUES (:i,'{\"kind\":\"kafka-check\"}','CHECKS')"), {"i": run})
        hosp = (await c.execute(text("SELECT id FROM bn.hospital WHERE is_verified AND NOT is_test ORDER BY random() LIMIT 100"))).scalars().all()
    sem = asyncio.Semaphore(10)

    async def job() -> bool:
        async with sem:
            body = {"patient_ref": "KAFKA", "abo": random.choice(["O", "A", "B"]), "rhd": "POS", "component": "RED_CELLS", "quantity": 1, "severity": "URGENT", "special_phenotype": False}
            r = await svc.create_request(ADMIN, random.choice(hosp), body, run)
            await svc.reserve(ADMIN, r, 120)
            return True

    t0 = time.perf_counter()
    done = await asyncio.gather(*(job() for _ in range(n)), return_exceptions=True)
    return start, sum(d is True for d in done), time.perf_counter() - t0


async def drained(limit_s: float = 90) -> float | None:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit_s:
        if not await one("SELECT count(*) FROM bn.outbox_event WHERE published_at IS NULL"):
            return time.perf_counter() - t0
        await asyncio.sleep(0.2)
    return None


def read_all(topics: list[str], quiet_s: float = 4, limit_s: float = 90) -> list:
    """Everything on the topics, read by an independent consumer group."""
    c = Consumer({"bootstrap.servers": settings().kafka_bootstrap, "group.id": f"audit-{uuid.uuid4()}", "auto.offset.reset": "earliest", "enable.auto.commit": False})
    c.subscribe(topics)
    out, t0, last = [], time.time(), time.time() + 8
    while time.time() < min(last + quiet_s, t0 + limit_s):
        m = c.poll(0.3)
        if m and not m.error():
            out.append(m)
            last = time.time()
    c.close()
    return out


async def verify(start: int, label: str) -> None:
    async with tx(ADMIN) as c:
        ours = {str(e): str(k) for e, k in (await c.execute(text("SELECT event_id,partition_key FROM bn.outbox_event WHERE id>:s"), {"s": start})).all()}
    seen, parts, order = Counter(), defaultdict(set), defaultdict(list)
    for m in await asyncio.to_thread(read_all, sorted(set(TOPICS.values()))):
        try:
            e = json.loads(m.value())
        except ValueError:
            continue
        if e.get("event_id") in ours:
            seen[e["event_id"]] += 1
            parts[(m.topic(), m.key())].add(m.partition())
            order[(m.topic(), m.key())].append((m.offset(), e["timestamp"]))
    missing = len(ours) - len(seen)
    report(f"{label}: every event reached Kafka", missing == 0, f"{len(seen)} of {len(ours)} events, {sum(seen.values()) - len(seen)} repeated by at-least-once delivery")
    report(f"{label}: one key, one partition, in order", all(len(p) == 1 for p in parts.values()) and all([t for _, t in sorted(o)] == sorted(t for _, t in o) for o in order.values()),
           f"{len(parts)} keys over {len({p for v in parts.values() for p in v})} partitions")  # fmt: skip
    for _ in range(100):
        n = await one("SELECT count(*) FROM bn.activity_feed WHERE event_id::text=ANY(:e)", e=list(ours))
        if n >= len(ours):
            break
        await asyncio.sleep(0.2)
    report(f"{label}: read model has each event once", n == len(ours), f"{n} rows for {len(ours)} events")


async def before() -> None:
    p = Producer({"bootstrap.servers": settings().kafka_bootstrap, "enable.idempotence": True})
    md = await asyncio.to_thread(p.list_topics, None, 20)
    report("connected to a real broker", len(md.brokers) > 0, f"cluster {md.cluster_id}, {len(md.brokers)} broker")
    start, n, s = await work(150)
    t = await drained()
    report("outbox drained", t is not None, f"{n} requests in {s:.1f} s, outbox empty {t or -1:.1f} s later")
    await verify(start, "normal")

    async with tx(ADMIN) as c:
        e = (await c.execute(text("SELECT event_id,topic,event_type,entity_id,partition_key,correlation_id,occurred_at,payload FROM bn.outbox_event WHERE id>:s LIMIT 1"), {"s": start})).one()
    dup = json.dumps({"event_id": str(e.event_id), "event_type": e.event_type, "timestamp": e.occurred_at.isoformat(), "entity_id": str(e.entity_id), "correlation_id": e.correlation_id, "schema_version": 1, "payload": e.payload})
    marker = f"poison-{uuid.uuid4()}"
    for _ in range(5):
        p.produce(e.topic, key=e.partition_key, value=dup)
    p.produce("blood.requests", value=marker)
    p.flush(20)
    dead = [m for m in await asyncio.to_thread(read_all, ["blood.requests.dlq"], 6, 40) if m.value() == marker.encode()]
    n = await one("SELECT count(*) FROM bn.activity_feed WHERE event_id=:e", e=e.event_id)
    report("5 duplicate deliveries count once", n == 1, f"{n} row")
    report("malformed message goes to the dead-letter topic", len(dead) == 1, f"{len(dead)} found, reason: {dict(dead[0].headers())['error'].decode() if dead else '-'}")

    N, topic = 50_000, f"bn.bench.{uuid.uuid4().hex[:6]}"
    # Every message differs: identical ones compress to almost nothing and flatter the result.
    base = json.loads(dup)
    values = [json.dumps({**base, "event_id": str(uuid.uuid4()), "entity_id": str(uuid.uuid4()), "correlation_id": str(uuid.uuid4())}) for _ in range(N)]
    bench = Producer({"bootstrap.servers": settings().kafka_bootstrap, "enable.idempotence": True, "acks": "all", "linger.ms": 5, "compression.type": "lz4", "queue.buffering.max.messages": 200_000})
    t0 = time.perf_counter()
    for i in range(N):
        bench.produce(topic, key=str(i % 500), value=values[i])
        if i % 1000 == 0:
            bench.poll(0)
    left = bench.flush(60)
    w = time.perf_counter() - t0
    c = Consumer({"bootstrap.servers": settings().kafka_bootstrap, "group.id": topic, "auto.offset.reset": "earliest"})
    parts = c.list_topics(topic, 10).topics[topic].partitions
    got, t1 = 0, time.perf_counter()  # before the first fetch, so prefetched data is not free
    c.assign([TopicPartition(topic, k, 0) for k in parts])
    end = time.time() + 60
    while got < N and time.time() < end:
        ms = c.consume(1000, 1)
        got += sum(not m.error() for m in ms)
    r = time.perf_counter() - t1
    c.close()
    report("throughput", left == 0 and got == N, f"{N} events of {len(values[0])} bytes, all different: written at {N / w:,.0f}/s (acks=all, one broker), read at {got / r:,.0f}/s")
    print("NOTE  the broker is about to be stopped", flush=True)


async def outage() -> None:
    p = Producer({"bootstrap.servers": settings().kafka_bootstrap, "socket.timeout.ms": 2000})
    try:
        await asyncio.to_thread(p.list_topics, None, 4)
        report("broker is really down", False, "it still answers")
    except Exception:  # noqa: BLE001
        report("broker is really down", True, "no answer")
    start, n, s = await work(100)
    pending = await one("SELECT count(*) FROM bn.outbox_event WHERE published_at IS NULL AND id>:s", s=start)
    report("reservations keep working without Kafka", n == 100, f"{n} of 100 requests answered in {s:.1f} s")
    report("events wait safely in the outbox", pending > 100, f"{pending} waiting")
    STATE.write_text(json.dumps({"start": start}))


async def after() -> None:
    t = await drained(120)
    report("backlog delivered after the broker returned", t is not None, f"outbox empty {t or -1:.1f} s after this check began")
    await verify(json.loads(STATE.read_text())["start"], "outage")
    async with tx(ADMIN) as c:
        bad = {r.check_name: r.violations for r in (await c.execute(text("SELECT * FROM bn.integrity_report()"))).all() if r.violations}
    report("database invariants", not bad, "0 violations" if not bad else str(bad))


async def main() -> None:
    if not settings().kafka_bootstrap:
        sys.exit("BN_KAFKA_BOOTSTRAP is empty: start with the Kafka compose file")
    try:
        await {"before": before, "outage": outage, "after": after}[sys.argv[1]]()
    finally:
        await dispose()
    print(f"PHASE {sys.argv[1]}: {'OK' if not failures else 'FAILED ' + ', '.join(failures)}", flush=True)
    sys.exit(bool(failures))


if __name__ == "__main__":
    asyncio.run(main())
