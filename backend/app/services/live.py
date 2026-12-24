"""Fan-out of the activity feed to browsers. PostgreSQL NOTIFY reaches every API instance, so
the API can scale out without sticky sessions."""

import asyncio
import json

import asyncpg
from sqlalchemy import text

from app.config import settings
from app.db import system_ctx, tx
from app.log import log

_subs: set[asyncio.Queue] = set()

FEED_COLS = "id,event_type,topic,entity_id,correlation_id,payload,is_simulated,occurred_at,projected_at"


def feed_dict(r) -> dict:
    return dict(r._mapping)


async def rows_after(after: int, limit: int = 200) -> list[dict]:
    async with tx(system_ctx("feed")) as conn:
        rows = (await conn.execute(text(f"SELECT {FEED_COLS} FROM bn.activity_feed WHERE id>:a ORDER BY id LIMIT :n"), {"a": after, "n": limit})).all()  # noqa: S608 - constant
    return [feed_dict(r) for r in rows]


def subscribe() -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _subs.add(q)
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _subs.discard(q)


async def listen_loop() -> None:
    last, wake = None, asyncio.Event()
    while True:
        conn = None
        try:
            conn = await asyncpg.connect(settings().dsn, timeout=5, server_settings={"application_name": "bn-feed"})
            await conn.add_listener("bn_feed", lambda *_: wake.set())
            if last is None:
                last = await conn.fetchval("SELECT coalesce(max(id),0) FROM bn.activity_feed")
            while True:
                wake.clear()
                while batch := await rows_after(last):  # read by position: a missed NOTIFY loses nothing
                    last = batch[-1]["id"]
                    for q in list(_subs):
                        try:
                            for e in batch:
                                q.put_nowait(e)
                        except asyncio.QueueFull:  # slow browser: drop it, it reconnects with Last-Event-ID
                            _subs.discard(q)
                            while not q.empty():
                                q.get_nowait()
                            q.put_nowait(None)
                try:
                    await asyncio.wait_for(wake.wait(), 5)
                except TimeoutError:
                    await conn.execute("SELECT 1")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("feed_listener_reconnect", error=type(e).__name__)
            await asyncio.sleep(1)
        finally:
            if conn and not conn.is_closed():
                conn.terminate()


def sse(e: dict) -> str:
    return f"id: {e['id']}\nevent: activity\ndata: {json.dumps(e, default=str)}\n\n"
