"""Who is told what, and reliable delivery through n8n.

  event -> projector -> bn.notification (same transaction as the read model)
        -> dispatcher -> n8n webhook -> email

Reservations never wait for any of this. If n8n is down, messages queue and go out when it returns."""

import asyncio
import html
import time

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings
from app.db import system_ctx, tx
from app.log import log
from app.metrics import MESSAGES

NATIONAL = ("National desk", "national.desk@bloodnet.example")
MAX_ATTEMPTS = 6
RANK = "CASE priority WHEN 'EMERGENCY' THEN 0 WHEN 'HIGH' THEN 1 ELSE 2 END"


async def _org(conn: AsyncConnection, table: str, org_id):
    """The organisation's own sign-in email, or an obviously fake desk address for demo organisations."""
    col = "hospital_id" if table == "hospital" else "blood_bank_id"
    r = (await conn.execute(text(f"SELECT o.name,o.is_test,(SELECT u.email FROM bn.app_user u WHERE u.{col}=o.id AND u.status='ACTIVE' ORDER BY u.created_at LIMIT 1) email FROM bn.{table} o WHERE o.id=:i"), {"i": org_id})).one()  # noqa: S608 - two literals
    return r.name, r.email or f"desk.{str(org_id)[:8]}@{table.replace('_', '')}.example", r.is_test


def _need(p: dict) -> str:
    return f"{p.get('quantity')} x {p.get('group')} {str(p.get('component', '')).replace('_', ' ').lower()}"


async def compose(conn: AsyncConnection, env) -> list[dict]:
    """Decide the messages for one event. An empty list means nobody needs to be interrupted."""
    p, t, out = env.payload, env.event_type, []
    sim, critical = bool(p.get("simulated")), p.get("severity") == "CRITICAL"

    def add(audience, who, priority, subject, body):
        out.append({"audience": audience, "name": who[0], "email": who[1], "priority": priority, "subject": subject, "body": body})

    if t in ("RequestUnmet", "RequestNeedsReview"):
        hid = (await conn.execute(text("SELECT hospital_id FROM bn.blood_request WHERE id=:i"), {"i": env.entity_id})).scalar()
        if hid is None:
            return []
        *hosp, test = await _org(conn, "hospital", hid)
        if test:
            return []
        if t == "RequestUnmet":
            pr, short = "EMERGENCY" if critical else "HIGH", p["short_by"]
            add("NATIONAL", NATIONAL, pr, f"{short} unit{'s' if short != 1 else ''} of {p['group']} missing in {p['district']}", f"{p['hospital']} needs {_need(p)}. No eligible stock is left within range for {short} of them. Ask neighbouring regions and voluntary donors.")
            add("HOSPITAL", hosp, pr, f"We are {short} short on your {p['group']} request", f"You asked for {_need(p)}. {p['quantity'] - short} found, {short} still missing. The national desk has been alerted. You can try again at any time; new stock is matched at once.")
        else:
            add("NATIONAL", NATIONAL, "EMERGENCY" if critical else "HIGH", f"Special phenotype at {p['hospital']}", f"{_need(p)} for a patient with a rare phenotype or known antibody. Automatic matching is off. A transfusion specialist must take this case.")
    elif t in ("UnitsReserved", "ReservationDispatched", "ReservationExpired", "ReservationCancelled"):
        if sim and t == "UnitsReserved" and not critical:
            return []  # drills and live traffic: only what a person would act on
        if sim and t in ("ReservationCancelled", "ReservationExpired"):
            return []
        r = (await conn.execute(text("SELECT s.hospital_id,s.blood_bank_id,q.severity='CRITICAL' critical FROM bn.reservation s JOIN bn.blood_request q ON q.id=s.request_id WHERE s.id=:i"), {"i": env.entity_id})).one_or_none()
        if r is None or (sim and not r.critical):
            return []
        *hosp, test = await _org(conn, "hospital", r.hospital_id)
        *bank, _ = await _org(conn, "blood_bank", r.blood_bank_id)
        if test:
            return []
        n = f"{p['units']} unit{'s' if p['units'] != 1 else ''}"
        if t == "UnitsReserved":
            add("BLOOD_BANK", bank, "HIGH" if critical else "NORMAL", f"Prepare {n} of {p['group']} for {p['hospital']}", f"{p['severity'].capitalize()} request, {p['distance_km']} km away. Confirm within {settings().hold_minutes} minutes or the units return to stock.")
        elif t == "ReservationDispatched":
            add("HOSPITAL", hosp, "HIGH" if r.critical else "NORMAL", f"{n} on the way from {p['bank']}", "Crossmatch and verify on arrival, then mark the delivery as received.")
        elif t == "ReservationExpired":
            add("HOSPITAL", hosp, "HIGH", f"{p['bank']} did not confirm in time", f"{n} returned to stock. Open your request and reserve again to get the next best match.")
        else:
            add("BLOOD_BANK", bank, "NORMAL", f"Reservation for {p['hospital']} cancelled", f"{n} back on your shelf. Nothing more to do.")
            add("HOSPITAL", hosp, "HIGH" if r.critical else "NORMAL", f"Reservation at {p['bank']} cancelled", f"{n} released. If you still need them, open the request and reserve again.")
    elif t == "BankAvailabilityChanged" and not p["operational"]:
        add("NATIONAL", NATIONAL, "HIGH", f"{p['bank']} is not taking reservations", "Its stock is hidden from matching until it reopens.")
    elif t == "EmergencyBroadcast":
        add("REGION", (f"All blood banks, {p['region']}", f"blood-banks.{p['region'].lower().replace(' ', '-')}@alerts.example"), "EMERGENCY", f"{p['group']} needed now in {p['region']}", p["message"])
    elif t == "AccountDecided":
        u = (await conn.execute(text("SELECT coalesce(contact_name,email) n,email,status,review_note FROM bn.app_user WHERE id=:i"), {"i": env.entity_id})).one_or_none()
        if u:
            word = {"ACTIVE": "Your account is approved", "REJECTED": "Your registration was not approved", "SUSPENDED": "Your account is suspended"}.get(p["status"])
            if word:
                add("USER", (u.n, u.email), "NORMAL", word, "You can sign in now." if p["status"] == "ACTIVE" else f"Reason: {u.review_note or 'not given'}.")
    return out


async def store(conn: AsyncConnection, env) -> int:
    msgs, state = await compose(conn, env), "QUEUED" if settings().n8n_webhook else "IN_APP"
    for m in msgs:
        await conn.execute(text("""INSERT INTO bn.notification (event_id,audience,priority,kind,recipient_name,recipient_email,subject,body,is_simulated,status)
              VALUES (:e,:audience,:priority,:k,:name,:email,:subject,:body,:s,:st) ON CONFLICT DO NOTHING"""),
              {**m, "subject": " ".join(m["subject"].split())[:200], "body": m["body"][:2000], "e": env.event_id, "k": env.event_type, "s": bool(env.payload.get("simulated")), "st": state})  # fmt: skip
    return len(msgs)


def email_html(m) -> str:
    """Names come from sign-up forms, so everything is escaped."""
    tone = {"EMERGENCY": "#c9343a", "HIGH": "#8a5a00", "NORMAL": "#050505"}[m.priority]
    e = html.escape
    drill = "<p style='margin:0 0 16px;padding:8px 12px;background:#fff4d6'>This is a drill. No patient is involved.</p>" if m.is_simulated else ""
    return (f"<div style='font-family:Inter,Arial,sans-serif;max-width:560px;margin:auto;background:#f4f0e8;color:#050505;padding:32px'>{drill}<p style='margin:0;font-weight:700;color:{tone}'>{m.priority.capitalize()}</p>"
            f"<h1 style='font-size:24px;margin:8px 0 16px;letter-spacing:-.02em'>{e(m.subject)}</h1><p style='font-size:16px;line-height:1.5'>{e(m.body)}</p><p style='margin-top:28px;font-size:13px;color:#4b4842'>For {e(m.recipient_name)}. Blood Network, synthetic demonstration data.</p></div>")  # fmt: skip


class Breaker:
    """Stop calling a service that is down; try one call again after a pause."""

    def __init__(self, threshold: int = 3, pause_s: float = 10):
        self.threshold, self.pause, self.fails, self.until = threshold, pause_s, 0, 0.0

    def closed(self) -> bool:
        return time.monotonic() >= self.until

    def record(self, ok: bool) -> None:
        self.fails = 0 if ok else self.fails + 1
        if self.fails >= self.threshold:
            self.until = time.monotonic() + self.pause


async def dispatch_once(client: httpx.AsyncClient, breaker: Breaker, batch: int = 10) -> int:
    if not breaker.closed():
        return 0
    async with tx(system_ctx("messages")) as conn:
        # Lease the rows, commit, and only then call n8n: never hold a transaction open over HTTP.
        rows = (await conn.execute(text(f"""UPDATE bn.notification n SET status='SENDING',attempts=attempts+1,next_attempt_at=now()+interval '30 seconds'
              FROM (SELECT seq FROM bn.notification WHERE status IN ('QUEUED','SENDING') AND next_attempt_at<=now() ORDER BY {RANK},seq LIMIT :b FOR UPDATE SKIP LOCKED) d
              WHERE n.seq=d.seq RETURNING n.*"""), {"b": 1 if breaker.fails else batch})).all()  # noqa: S608 - constant  # fmt: skip

    async def send(m) -> None:
        reached, ok, err = False, False, None
        try:
            r = await client.post(settings().n8n_webhook, headers={"X-BN-Key": settings().n8n_key}, json={"id": str(m.id), "priority": m.priority, "to": m.recipient_email, "subject": ("[DRILL] " if m.is_simulated else "") + m.subject, "html": email_html(m), "text": m.body})
            reached = r.status_code not in (404, 502, 503, 504)  # 404: n8n is up but the workflow is not registered yet
            ok = r.status_code == 200 and r.json().get("ok") is True
            err = None if ok else f"n8n answered {r.status_code}"
        except (httpx.HTTPError, ValueError) as e:
            err = f"n8n not reachable ({type(e).__name__})" if isinstance(e, httpx.HTTPError) else "n8n sent an unreadable answer"
        breaker.record(reached)
        # An outage is not the message's fault: it does not use up an attempt.
        attempts = m.attempts if reached else m.attempts - 1
        status = "DELIVERED" if ok else "FAILED" if attempts >= MAX_ATTEMPTS else "QUEUED"
        async with tx(system_ctx("messages")) as conn:
            await conn.execute(text("""UPDATE bn.notification SET status=:s,attempts=:a,last_error=:e,delivered_at=CASE WHEN :s='DELIVERED' THEN clock_timestamp() END,
                  next_attempt_at=now()+make_interval(secs=>:w) WHERE seq=:q AND status='SENDING'"""), {"s": status, "a": attempts, "e": err, "w": min(2.0 ** max(attempts, 1), 60) if reached else 3, "q": m.seq})  # fmt: skip
        MESSAGES.labels(status.lower()).inc()
        if err:
            log.warning("message_not_delivered", id=str(m.id), attempts=attempts, error=err)

    await asyncio.gather(*(send(m) for m in rows))
    return len(rows)


async def dispatch_loop(stop: asyncio.Event) -> None:
    breaker = Breaker()
    async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=3)) as client:
        while not stop.is_set():
            n = 0
            try:
                n = await dispatch_once(client, breaker)
            except Exception as e:  # noqa: BLE001
                log.error("dispatch_error", error=f"{type(e).__name__}: {e}"[:300])
                await asyncio.sleep(2)
            if n == 0:
                await asyncio.sleep(0.3)
