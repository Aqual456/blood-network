"""Speaks the real Kafka protocol. By default to librdkafka's built-in MOCK cluster, which is not
Apache Kafka. Set BN_TEST_KAFKA=localhost:9092 to run the same tests against a real broker."""

import asyncio
import os
from uuid import uuid4

import pytest
from confluent_kafka import Consumer, Producer

from app.services import reservations as svc
from app.services.outbox import TOPICS
from app.workers.main import KafkaPublisher, consume_loop, relay_once


@pytest.fixture(scope="module")
def broker():
    if real := os.environ.get("BN_TEST_KAFKA"):
        yield real
        return
    host = Producer({"bootstrap.servers": "mock", "test.mock.num.brokers": 3})
    meta = host.list_topics(timeout=10)
    yield ",".join(f"{b.host}:{b.port}" for b in meta.brokers.values())


async def test_outbox_to_kafka_to_read_model_with_duplicates_and_poison(broker, world, db):
    w = world()
    w.units(1)
    p = Producer({"bootstrap.servers": broker})
    for t in sorted(set(TOPICS.values())):
        p.list_topics(t, timeout=5)
    out, _ = await svc.reserve(w.ctx, w.request(), 50)
    res = out["reservations"][0]["reservation_id"]
    pub, stop = KafkaPublisher(broker), asyncio.Event()
    while await relay_once(pub):
        pass
    ev = db.execute("SELECT * FROM bn.outbox_event WHERE entity_id=%s", (res,)).fetchone()
    assert ev.published_at is not None
    db.execute("UPDATE bn.outbox_event SET published_at=NULL WHERE id=%s", (ev.id,))
    await relay_once(pub)  # the same event is now on the topic twice
    marker = f"poison-{uuid4()}"
    p.produce("blood.requests", value=marker)
    p.flush(5)

    task = asyncio.create_task(consume_loop(stop, broker))
    try:
        for _ in range(200):
            if db.execute("SELECT 1 FROM bn.activity_feed WHERE event_id=%s", (ev.event_id,)).fetchone():
                break
            await asyncio.sleep(0.1)
        c = Consumer({"bootstrap.servers": broker, "group.id": f"t-{uuid4()}", "auto.offset.reset": "earliest", "topic.metadata.refresh.interval.ms": 500})
        c.subscribe(["blood.requests.dlq"])
        dead = None
        for _ in range(60):
            m = await asyncio.to_thread(c.poll, 0.5)
            if m and not m.error() and m.value() == marker.encode():
                dead = m
                break
        c.close()
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
    assert dead is not None
    assert dict(dead.headers())["error"].startswith(b"schema")
    assert db.execute("SELECT count(*) n FROM bn.activity_feed WHERE event_id=%s", (ev.event_id,)).fetchone().n == 1
