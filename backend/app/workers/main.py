"""Background worker: outbox relay, Kafka consumer and expiry sweeper.

    python -m app.workers.main

Run more than one for failover: an advisory lock keeps a single active relay, which preserves
per-key publish order. The lock dies with its connection, so a standby takes over on its own.
"""

import asyncio
import signal

from confluent_kafka import Consumer, KafkaException, Producer
from prometheus_client import start_http_server
from pydantic import ValidationError
from sqlalchemy import text

from app.analytics import etl, forecast
from app.config import settings
from app.db import dispose, engine, system_ctx, tx
from app.log import log
from app.metrics import OUTBOX_PENDING, OUTBOX_PUBLISHED, PROJECTED
from app.services import reservations as svc
from app.services.messages import dispatch_loop
from app.services.outbox import TOPICS, Envelope, emit
from app.workers.projector import project

LOCK_ID = 0x424E01
BATCH = 200


def envelope(r) -> Envelope:
    return Envelope(event_id=r.event_id, event_type=r.event_type, timestamp=r.occurred_at, entity_id=r.entity_id,
                    correlation_id=r.correlation_id, schema_version=r.schema_version, payload=r.payload)  # fmt: skip


class KafkaPublisher:
    def __init__(self, servers: str):
        self.p = Producer({"bootstrap.servers": servers, "enable.idempotence": True, "acks": "all", "compression.type": "lz4",
                           "linger.ms": 5, "delivery.timeout.ms": 10000, "socket.timeout.ms": 5000})  # fmt: skip

    async def publish(self, rows) -> set:
        """Return the ids the brokers acknowledged. Anything else stays pending and is retried."""
        acked: set = set()

        def on_delivery(i):
            return lambda err, _msg: acked.add(i) if err is None else log.warning("kafka_delivery_failed", outbox_id=i, error=str(err))

        for r in rows:
            self.p.produce(r.topic, key=r.partition_key, value=envelope(r).model_dump_json(), on_delivery=on_delivery(r.id), headers={"correlation_id": r.correlation_id})
        await asyncio.to_thread(self.p.flush, 12)
        return acked


class DirectPublisher:
    """Used only when BN_KAFKA_BOOTSTRAP is empty. Same outbox and projector, no broker."""

    async def publish(self, rows) -> set:
        for r in rows:
            await project(r.topic, envelope(r))
        return {r.id for r in rows}


async def relay_once(pub) -> int:
    async with tx(system_ctx("relay")) as conn:
        # FOR UPDATE: a second relay (e.g. after a paused leader resumes) cannot take the same rows.
        rows = (await conn.execute(text("SELECT * FROM bn.outbox_event WHERE published_at IS NULL ORDER BY id LIMIT :n FOR UPDATE"), {"n": BATCH})).all()
        if not rows:
            return 0
        acked = await pub.publish(rows)
        # A crash between the broker ack and this UPDATE republishes the batch: hence at-least-once.
        if acked:
            await conn.execute(text("UPDATE bn.outbox_event SET published_at=clock_timestamp(),attempts=attempts+1 WHERE id=ANY(:i)"), {"i": list(acked)})
        failed = [r.id for r in rows if r.id not in acked]
        if failed:
            await conn.execute(text("UPDATE bn.outbox_event SET attempts=attempts+1,last_error='not acknowledged' WHERE id=ANY(:i)"), {"i": failed})
    for r in rows:
        if r.id in acked:
            OUTBOX_PUBLISHED.labels(r.topic).inc()
    if failed:
        raise RuntimeError(f"{len(failed)} events not acknowledged")
    return len(rows)


async def relay_loop(stop: asyncio.Event, pub) -> None:
    backoff = 0.5
    while not stop.is_set():
        try:
            async with engine().connect() as leader:
                leader = await leader.execution_options(isolation_level="AUTOCOMMIT")
                while not stop.is_set() and not (await leader.execute(text("SELECT pg_try_advisory_lock(:l)"), {"l": LOCK_ID})).scalar():
                    await asyncio.sleep(1)
                try:
                    while not stop.is_set():
                        await leader.execute(text("SELECT 1"))  # still connected, therefore still leader
                        n = await relay_once(pub)
                        backoff = 0.5
                        OUTBOX_PENDING.set((await leader.execute(text("SELECT count(*) FROM bn.outbox_event WHERE published_at IS NULL"))).scalar())
                        if n < BATCH:
                            await asyncio.sleep(0.15)
                finally:
                    await leader.execute(text("SELECT pg_advisory_unlock(:l)"), {"l": LOCK_ID})
        except Exception as e:  # noqa: BLE001 - the loop must survive a database or broker outage
            log.error("relay_error", error=f"{type(e).__name__}: {e}"[:300], retry_in_s=backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15)


async def handle(topic: str, raw: bytes | None, dlq: Producer | None, attempts: int = 4) -> str:
    """applied | duplicate | dead. Bad data goes straight to the DLQ; an outage is retried first."""
    err = ""
    try:
        env = Envelope.model_validate_json(raw or b"")
        for n in range(attempts):
            try:
                return "applied" if await project(topic, env) else "duplicate"
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"[:500]
                await asyncio.sleep(0.2 * 2**n)
    except ValidationError as e:
        err = f"schema: {e.error_count()} errors"
    PROJECTED.labels("dead").inc()
    log.error("dead_letter", topic=topic, error=err)
    if dlq is not None:
        dlq.produce(f"{topic}.dlq", value=raw, headers={"error": err})
        if await asyncio.to_thread(dlq.flush, 10):
            raise RuntimeError("could not write to the DLQ; the offset is not committed")
    return "dead"


async def consume_loop(stop: asyncio.Event, servers: str) -> None:
    while not stop.is_set():
        c = Consumer({"bootstrap.servers": servers, "group.id": "bn-activity-feed", "enable.auto.commit": False, "auto.offset.reset": "earliest",
                      "allow.auto.create.topics": True, "topic.metadata.refresh.interval.ms": 5000})  # fmt: skip
        dlq = Producer({"bootstrap.servers": servers, "enable.idempotence": True})
        try:
            c.subscribe(sorted(set(TOPICS.values())))
            while not stop.is_set():
                m = await asyncio.to_thread(c.poll, 0.5)
                if m is None:
                    continue
                if m.error():
                    log.warning("kafka_consume", error=str(m.error()))
                    continue
                await handle(m.topic(), m.value(), dlq)
                await asyncio.to_thread(c.commit, m, None, False)  # commit AFTER the effect: at-least-once
        except (KafkaException, RuntimeError) as e:
            log.error("consumer_error", error=str(e)[:300])
            await asyncio.sleep(2)
        finally:
            await asyncio.to_thread(c.close)


async def sweep_once() -> dict:
    """Return lapsed holds to stock and retire expired units. Correctness never depends on this
    running: every claim checks expiry itself. It only keeps the shelves tidy."""
    ctx = system_ctx("hold expired")
    async with tx(ctx) as conn:
        lapsed = (await conn.execute(text("SELECT id FROM bn.reservation WHERE status='HELD' AND hold_expires_at<=clock_timestamp() ORDER BY hold_expires_at LIMIT 200"))).scalars().all()
    released = 0
    for rid in lapsed:
        try:
            await svc.transition(ctx, rid, "EXPIRED")
            released += 1
        except Exception as e:  # noqa: BLE001 - e.g. confirmed a moment ago; that is a valid outcome
            log.info("sweep_skip", reservation_id=str(rid), error=type(e).__name__)
    ctx = system_ctx("shelf life ended")
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""WITH due AS (SELECT id FROM bn.blood_unit WHERE status='AVAILABLE' AND expires_at<=clock_timestamp() ORDER BY id LIMIT 1000 FOR UPDATE SKIP LOCKED),
              upd AS (UPDATE bn.blood_unit u SET status='EXPIRED' FROM due WHERE u.id=due.id RETURNING u.blood_bank_id)
              SELECT x.blood_bank_id,x.n,b.name,ST_Y(b.location::geometry) lat,ST_X(b.location::geometry) lon
                FROM (SELECT blood_bank_id,count(*) n FROM upd GROUP BY 1) x JOIN bn.blood_bank b ON b.id=x.blood_bank_id"""))).all()  # fmt: skip
        for r in rows:
            await emit(conn, ctx, "UnitsExpired", r.blood_bank_id, r.blood_bank_id, {"bank": r.name, "bank_lat": r.lat, "bank_lon": r.lon, "units": r.n, "simulated": False})
    return {"holds_released": released, "units_expired": sum(r.n for r in rows)}


async def sweep_loop(stop: asyncio.Event) -> None:
    ticks = 0
    while not stop.is_set():
        try:
            out = await sweep_once()
            if any(out.values()):
                log.info("sweep", **out)
            if ticks % 720 == 0:
                async with tx(system_ctx("maintenance")) as conn:
                    await conn.execute(text("SELECT bn.ensure_audit_partitions(3)"))
            ticks += 1
        except Exception as e:  # noqa: BLE001
            log.error("sweep_error", error=f"{type(e).__name__}: {e}"[:300])
        await asyncio.sleep(settings().sweep_interval_s)


async def analytics_loop(stop: asyncio.Event) -> None:
    """Warehouse load every minute, forecast every few hours. Failure here never touches reservations."""
    while not stop.is_set():
        try:
            r = await etl.run()
            if r["rows"]:
                log.info("etl", **r)
            async with tx(system_ctx("forecast due")) as conn:
                due = (await conn.execute(text("SELECT coalesce(max(created_at)<now()-make_interval(secs=>:s),true) FROM dw.forecast_run"), {"s": settings().forecast_interval_s})).scalar()
            if due:
                log.info("forecast", **{k: str(v) for k, v in (await forecast.run()).items()})
        except Exception as e:  # noqa: BLE001
            log.error("analytics_error", error=f"{type(e).__name__}: {e}"[:300])
        try:
            await asyncio.wait_for(stop.wait(), settings().etl_interval_s)
        except TimeoutError:
            pass


async def main() -> None:
    stop = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        try:
            asyncio.get_running_loop().add_signal_handler(s, stop.set)
        except NotImplementedError:  # Windows
            signal.signal(s, lambda *_: stop.set())
    try:
        start_http_server(settings().worker_metrics_port)
    except OSError as e:  # losing metrics is bad; losing the event pipeline over it is worse
        log.error("metrics_port_unavailable", port=settings().worker_metrics_port, error=str(e))
    servers = settings().kafka_bootstrap
    log.info("worker_started", transport="kafka" if servers else "direct")
    jobs = [sweep_loop(stop), analytics_loop(stop), relay_loop(stop, KafkaPublisher(servers) if servers else DirectPublisher())]
    if settings().n8n_webhook:
        jobs.append(dispatch_loop(stop))
    if servers:
        jobs.append(consume_loop(stop, servers))
    await asyncio.gather(*jobs)
    await dispose()


if __name__ == "__main__":
    asyncio.run(main())
