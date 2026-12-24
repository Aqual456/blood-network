"""Idempotent consumer. The dedup row and the read-model row commit together, so a redelivered
event has no second effect: at-least-once delivery, exactly-once EFFECT on this one table."""

import json

from sqlalchemy import text

from app.db import system_ctx, tx
from app.metrics import PROJECTED
from app.services import messages
from app.services.outbox import Envelope

CONSUMER = "activity-feed"


async def project(topic: str, env: Envelope) -> bool:
    async with tx(system_ctx("projection")) as conn:
        fresh = (await conn.execute(text("INSERT INTO bn.processed_event (consumer,event_id) VALUES (:c,:e) ON CONFLICT DO NOTHING RETURNING 1"),
                                    {"c": CONSUMER, "e": env.event_id})).scalar()  # fmt: skip
        if not fresh:
            PROJECTED.labels("duplicate").inc()
            return False
        fid = (await conn.execute(text("""INSERT INTO bn.activity_feed (event_id,topic,event_type,entity_id,correlation_id,payload,is_simulated,occurred_at)
              VALUES (:e,:t,:ty,:id,:c,CAST(:p AS jsonb),:s,:at) RETURNING id"""),
              {"e": env.event_id, "t": topic, "ty": env.event_type, "id": env.entity_id, "c": env.correlation_id, "p": json.dumps(env.payload), "s": bool(env.payload.get("simulated")), "at": env.timestamp})).scalar()  # fmt: skip
        await messages.store(conn, env)
        await conn.execute(text("SELECT pg_notify('bn_feed',:i)"), {"i": str(fid)})  # delivered on commit
    PROJECTED.labels("applied").inc()
    return True
