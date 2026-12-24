"""Real n8n and a real mail server, in three phases around an n8n outage.
   python -m labs.messages_live before | outage | after"""

import asyncio
import json
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
from sqlalchemy import text

from app.config import settings
from app.db import Ctx, dispose, tx
from app.services.outbox import emit

STATE = Path(tempfile.gettempdir()) / "bn-messages-live.json"
MAIL = "http://mailpit:8025/api/v1"
ADMIN = Ctx(role="ADMIN", correlation_id=f"mail-{uuid.uuid4()}")
failures = []


def report(name, ok, detail):
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)
    if not ok:
        failures.append(name)


async def send(tag: str, n: int) -> None:
    async with tx(ADMIN) as c:
        for i in range(n):
            e = uuid.uuid4()
            await emit(c, ADMIN, "EmergencyBroadcast", e, e, {"region": "Karnataka", "group": "O-", "message": f"Live check {tag} number {i}. <b>Not a real emergency.</b>", "simulated": True})


async def states(tag: str) -> dict:
    async with tx(ADMIN) as c:
        return dict((await c.execute(text("SELECT status,count(*) FROM bn.notification WHERE body LIKE :t GROUP BY 1"), {"t": f"Live check {tag} %"})).all())


async def until(tag: str, n: int, limit: float) -> float | None:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit:
        if (await states(tag)).get("DELIVERED", 0) == n:
            return time.perf_counter() - t0
        await asyncio.sleep(0.2)
    return None


async def inbox(tag: str) -> list:
    async with httpx.AsyncClient(timeout=10) as c:
        return (await c.get(f"{MAIL}/search", params={"query": f'"Live check {tag}"', "limit": 200})).json()["messages"]


async def main() -> None:
    phase = sys.argv[1]
    if phase == "before":
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(settings().n8n_webhook, json={}, headers={"X-BN-Key": "wrong"})
        report("n8n refuses a caller without the key", r.status_code == 403, f"answered {r.status_code}")
        tag = uuid.uuid4().hex[:8]
        await send(tag, 20)
        t = await until(tag, 20, 90)
        mails = await inbox(tag)
        report("20 emergencies through real n8n into a real inbox", t is not None and len(mails) == 20, f"{len(mails)} emails, all delivered {t or -1:.1f} s after sending; states {await states(tag)}")
        report("subject marks an emergency", bool(mails) and all(m["Subject"].startswith("EMERGENCY:") for m in mails), mails[0]["Subject"] if mails else "-")
        async with httpx.AsyncClient(timeout=10) as c:
            full = (await c.get(f"{MAIL}/message/{mails[0]['ID']}")).json() if mails else {"HTML": ""}
        report("markup in a message is shown as text", "&lt;b&gt;" in full["HTML"] and "<b>" not in full["HTML"], "escaped")
    elif phase == "outage":
        tag = uuid.uuid4().hex[:8]
        await send(tag, 15)
        await asyncio.sleep(8)
        s = await states(tag)
        report("messages wait while n8n is down", sum(s.get(k, 0) for k in ("QUEUED", "SENDING")) == 15, str(s))
        STATE.write_text(json.dumps({"tag": tag}))
    else:
        tag = json.loads(STATE.read_text())["tag"]
        t = await until(tag, 15, 150)
        n = len(await inbox(tag))
        report("everything arrives once n8n is back", t is not None and n == 15, f"{n} of 15 emails, {t or -1:.1f} s after this check began")
    await dispose()
    print(f"PHASE messages {phase}: {'OK' if not failures else 'FAILED ' + ', '.join(failures)}", flush=True)
    sys.exit(bool(failures))


if __name__ == "__main__":
    asyncio.run(main())
