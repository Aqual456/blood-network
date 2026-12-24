from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Cookie, Query, Request, Response
from pydantic import AfterValidator, BaseModel, EmailStr, Field, StringConstraints, model_validator
from sqlalchemy import text

from app import security as sec
from app.config import settings
from app.db import Ctx, tx
from app.deps import Admin, AnyUser, forget
from app.errors import Problem
from app.metrics import AUTH_FAIL
from app.services.outbox import emit

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE = "bn_refresh"
NOT_ACTIVE = {
    "PENDING": ("account_pending", "Your account is waiting for an administrator to approve it."),
    "REJECTED": ("account_rejected", "Your registration was not approved."),
    "SUSPENDED": ("account_suspended", "This account is suspended."),
}


class Login(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


def _check_password(v: str) -> str:
    if len(set(v)) < 6:
        raise ValueError("use a less repetitive password")
    return v


Password = Annotated[str, Field(min_length=12, max_length=128), AfterValidator(_check_password)]


class Register(BaseModel):
    """Self-registration creates a PENDING account. An administrator checks the licence and
    approves it, so nobody becomes a hospital (and reserves blood) just by filling in a form.
    ADMIN is not a choice here: administrators join by invitation only."""

    kind: Literal["HOSPITAL", "BLOOD_BANK"]
    organisation: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
    licence_no: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=60, pattern=r"^[A-Za-z0-9 ./\-]+$")]
    contact_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    district_id: int
    lat: float = Field(ge=6, le=38)
    lon: float = Field(ge=68, le=98)
    email: EmailStr
    password: Password

    @model_validator(mode="after")
    def not_email(self):
        if self.email.split("@")[0].lower() in self.password.lower():
            raise ValueError("the password must not contain your email name")
        return self


def _set_cookie(resp: Response, raw: str) -> None:
    resp.set_cookie(COOKIE, raw, max_age=settings().refresh_ttl_s, httponly=True, samesite="strict", secure=settings().cookie_secure, path="/api/v1/auth")


async def _store(conn, user_id, family, raw_hash) -> None:
    await conn.execute(text("INSERT INTO bn.refresh_token (user_id,family_id,token_hash,expires_at) VALUES (:u,:f,:h,:e)"),
                       {"u": user_id, "f": family, "h": raw_hash, "e": datetime.now(UTC) + timedelta(seconds=settings().refresh_ttl_s)})  # fmt: skip


_USER = """SELECT u.*, coalesce(u.hospital_id,u.blood_bank_id) AS org_id, coalesce(h.name,b.name,'National operations') AS org_name
  FROM bn.app_user u LEFT JOIN bn.hospital h ON h.id=u.hospital_id LEFT JOIN bn.blood_bank b ON b.id=u.blood_bank_id"""


def _session(u, sid) -> dict:
    org = str(u.org_id or "")
    return {"access_token": sec.issue_access(str(u.id), u.role, org, str(sid)), "token_type": "bearer", "expires_in": settings().access_ttl_s,
            "user": {"id": u.id, "email": u.email, "role": u.role, "org_id": u.org_id, "org_name": u.org_name}}  # fmt: skip


@router.post("/login")
async def login(body: Login, request: Request, resp: Response):
    ip = request.client.host if request.client else "?"
    limit = settings().login_limit_per_minute
    # Per account AND per address: one guards against guessing, the other against spraying.
    if not (await sec.allow(f"login:acct:{body.email.lower()}", limit) and await sec.allow(f"login:ip:{ip}", limit * 5)):
        raise Problem(429, "rate_limited", "Too many attempts. Wait a minute and try again.", {"Retry-After": "60"})
    async with tx(Ctx()) as conn:
        u = (await conn.execute(text(_USER + " WHERE lower(u.email)=lower(:e)"), {"e": body.email})).one_or_none()
    ok = sec.verify_password(u.password_hash if u else None, body.password)
    if not ok:
        AUTH_FAIL.inc()
        raise Problem(401, "invalid_credentials", "Wrong email or password.")
    if u.status != "ACTIVE":  # safe to be specific: only the owner knows the password
        code, detail = NOT_ACTIVE[u.status]
        raise Problem(403, code, detail + (f" Reason: {u.review_note}" if u.review_note and u.status != "PENDING" else ""))
    raw, digest = sec.new_refresh()
    family = uuid4()
    async with tx(Ctx()) as conn:
        await _store(conn, u.id, family, digest)
    _set_cookie(resp, raw)
    return _session(u, family)


@router.post("/refresh")
async def refresh(resp: Response, bn_refresh: Annotated[str | None, Cookie()] = None):
    """Rotate on every use. Replaying a used token means it was copied: revoke the whole family."""
    if not bn_refresh:
        raise Problem(401, "unauthenticated", "Sign in to continue.")
    raw, digest = sec.new_refresh()
    async with tx(Ctx()) as conn:
        t = (await conn.execute(text("SELECT * FROM bn.refresh_token WHERE token_hash=:h FOR UPDATE"), {"h": sec.refresh_digest(bn_refresh)})).one_or_none()
        u = None
        if t and t.used_at is not None:
            await conn.execute(text("UPDATE bn.refresh_token SET revoked_at=now() WHERE family_id=:f AND revoked_at IS NULL"), {"f": t.family_id})
        elif t and t.revoked_at is None and t.expires_at > datetime.now(UTC):
            u = (await conn.execute(text(_USER + " WHERE u.id=:id AND u.status='ACTIVE'"), {"id": t.user_id})).one_or_none()
            if u:
                await conn.execute(text("UPDATE bn.refresh_token SET used_at=now() WHERE id=:id"), {"id": t.id})
                await _store(conn, u.id, t.family_id, digest)
    if u is None:  # raised after commit, so a family revocation is kept
        raise Problem(401, "invalid_token", "Your session has ended. Sign in again.")
    _set_cookie(resp, raw)
    return _session(u, t.family_id)


@router.post("/logout", status_code=204)
async def logout(resp: Response, bn_refresh: Annotated[str | None, Cookie()] = None):
    if bn_refresh:
        async with tx(Ctx()) as conn:
            await conn.execute(text("UPDATE bn.refresh_token SET revoked_at=now() WHERE revoked_at IS NULL AND family_id=(SELECT family_id FROM bn.refresh_token WHERE token_hash=:h)"),
                               {"h": sec.refresh_digest(bn_refresh)})  # fmt: skip
    resp.delete_cookie(COOKIE, path="/api/v1/auth")


@router.get("/districts")
async def districts():
    """Public: the sign-up form needs it before anybody is signed in."""
    async with tx(Ctx()) as conn:
        rows = (await conn.execute(text("SELECT id,name,state_name,ST_Y(centroid::geometry) lat,ST_X(centroid::geometry) lon FROM bn.district ORDER BY state_name,name"))).all()
    return [dict(r._mapping) for r in rows]


@router.post("/register", status_code=202)
async def register(body: Register, request: Request):
    ip = request.client.host if request.client else "?"
    if not await sec.allow(f"register:{ip}", 10):
        raise Problem(429, "rate_limited", "Too many attempts. Wait a minute and try again.", {"Retry-After": "60"})
    table, col = ("hospital", "hospital_id") if body.kind == "HOSPITAL" else ("blood_bank", "blood_bank_id")
    pw = sec.hash_password(body.password)  # before the lookup, so timing does not reveal existing emails
    async with tx(Ctx()) as conn:
        near = (await conn.execute(text("SELECT ST_Distance(centroid,ST_MakePoint(:lon,:lat)::geography)/1000 FROM bn.district WHERE id=:d"), {"d": body.district_id, "lat": body.lat, "lon": body.lon})).scalar()
        if near is None:
            raise Problem(422, "unknown_district", "Choose a district from the list.")
        if near > 200:  # distance decides who gets blood first, so catch a wrong or swapped position now
            raise Problem(422, "location_mismatch", f"That position is {near:.0f} km from the chosen district. Check the latitude and longitude.")
        await conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(lower(:e),0))"), {"e": body.email})  # same email twice at once
        exists = (await conn.execute(text("SELECT 1 FROM bn.app_user WHERE lower(email)=lower(:e)"), {"e": body.email})).scalar()
        if not exists:  # same answer either way: the endpoint must not reveal who has an account
            org, uid = uuid4(), uuid4()
            await conn.execute(text(f"INSERT INTO bn.{table} (id,name,district_id,location,is_verified) VALUES (:i,:n,:d,ST_MakePoint(:lon,:lat)::geography,false)"),  # noqa: S608 - table is one of two literals
                               {"i": org, "n": body.organisation, "d": body.district_id, "lon": body.lon, "lat": body.lat})  # fmt: skip
            if table == "blood_bank":
                await conn.execute(text("UPDATE bn.blood_bank SET is_operational=false WHERE id=:i"), {"i": org})
            await conn.execute(text(f"INSERT INTO bn.app_user (id,email,password_hash,role,{col},status,contact_name,licence_no) VALUES (:u,:e,:p,CAST(:r AS bn.user_role),:o,'PENDING',:c,:l)"),  # noqa: S608
                               {"u": uid, "e": body.email, "p": pw, "r": body.kind, "o": org, "c": body.contact_name, "l": body.licence_no})  # fmt: skip
            await conn.execute(text("SELECT bn.audit_access('app_user.registered','app_user',:i)"), {"i": uid})
    return {"status": "pending_approval"}


@router.get("/me")
async def me(ctx: AnyUser):
    async with tx(ctx) as conn:
        u = (await conn.execute(text(_USER + " WHERE u.id=:id"), {"id": ctx.user_id})).one()
    return {"id": u.id, "email": u.email, "role": u.role, "org_id": u.org_id, "org_name": u.org_name}


@router.get("/users")
async def users(ctx: Admin, status: Literal["PENDING", "ACTIVE", "REJECTED", "SUSPENDED"] | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 100):
    async with tx(ctx) as conn:
        rows = (await conn.execute(text("""SELECT u.id,u.email,u.role,u.status,u.contact_name,u.licence_no,u.created_at,u.reviewed_at,u.review_note,r.email AS reviewed_by,
                coalesce(o.name,'National operations') AS org_name,d.name AS district,d.state_name AS state,ST_Distance(o.location,d.centroid)/1000 AS km_from_centre,
                (SELECT count(*) FROM bn.app_user x WHERE x.id<>u.id AND x.licence_no IS NOT NULL AND lower(x.licence_no)=lower(u.licence_no)) AS same_licence
              FROM bn.app_user u LEFT JOIN bn.app_user r ON r.id=u.reviewed_by
              LEFT JOIN LATERAL (SELECT name,location,district_id FROM bn.hospital WHERE id=u.hospital_id UNION ALL SELECT name,location,district_id FROM bn.blood_bank WHERE id=u.blood_bank_id) o ON true
              LEFT JOIN bn.district d ON d.id=o.district_id
              WHERE CAST(:s AS text) IS NULL OR u.status=:s ORDER BY u.created_at DESC,u.id LIMIT :l"""), {"s": status, "l": limit})).all()  # fmt: skip
        counts = dict((await conn.execute(text("SELECT status,count(*) FROM bn.app_user GROUP BY 1"))).all())
    return {"counts": counts, "items": [dict(r._mapping) for r in rows]}


class Decision(BaseModel):
    status: Literal["ACTIVE", "REJECTED", "SUSPENDED"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""

    @model_validator(mode="after")
    def reason(self):
        if self.status != "ACTIVE" and len(self.note) < 3:
            raise ValueError("give a reason; the account holder sees it when signing in")
        return self


@router.patch("/users/{user_id}")
async def decide(user_id: UUID, body: Decision, ctx: Admin):
    if str(user_id) == ctx.user_id:
        raise Problem(409, "own_account", "You cannot change your own account. Ask another administrator.")
    ctx = ctx.because(body.note)
    async with tx(ctx) as conn:
        u = (await conn.execute(text("SELECT id,status,hospital_id,blood_bank_id FROM bn.app_user WHERE id=:i FOR UPDATE"), {"i": user_id})).one_or_none()
        if u is None:
            raise Problem(404, "not_found", "Account not found.")
        if u.status == body.status:  # two administrators, or a double click
            raise Problem(409, "invalid_state", f"This account is already {u.status.lower()}.")
        await conn.execute(text("UPDATE bn.app_user SET status=:s,review_note=nullif(:n,''),reviewed_by=CAST(:by AS uuid),reviewed_at=now() WHERE id=:i"), {"s": body.status, "n": body.note, "by": ctx.user_id, "i": user_id})
        on = body.status == "ACTIVE"
        if u.hospital_id and on:
            await conn.execute(text("UPDATE bn.hospital SET is_verified=true WHERE id=:h"), {"h": u.hospital_id})
        if u.blood_bank_id:  # a suspended bank's stock must stop being offered at once
            await conn.execute(text("UPDATE bn.blood_bank SET is_operational=:o,is_verified=is_verified OR :o WHERE id=:b"), {"o": on, "b": u.blood_bank_id})
        if not on:
            await conn.execute(text("UPDATE bn.refresh_token SET revoked_at=now() WHERE user_id=:u AND revoked_at IS NULL"), {"u": user_id})
        await conn.execute(text("SELECT bn.audit_access(:a,'app_user',:i)"), {"a": f"app_user.{body.status.lower()}", "i": user_id})
        await emit(conn, ctx, "AccountDecided", user_id, user_id, {"status": body.status, "simulated": False})  # no email address on the event bus
    forget(str(user_id))
    return {"id": user_id, "status": body.status}


# ---- administrators join by invitation ----
class Invite(BaseModel):
    email: EmailStr


class Accept(BaseModel):
    token: str = Field(min_length=20, max_length=100)
    password: Password


@router.post("/invites", status_code=201)
async def invite(body: Invite, ctx: Admin):
    """Returns the one-time token ONCE; only its hash is stored. There is no mail service yet, so
    the administrator passes the link on personally."""
    raw, digest = sec.new_refresh()
    async with tx(ctx) as conn:
        if (await conn.execute(text("SELECT 1 FROM bn.app_user WHERE lower(email)=lower(:e)"), {"e": body.email})).scalar():
            raise Problem(409, "already_exists", "That email already has an account.")
        await conn.execute(text("UPDATE bn.admin_invite SET used_at=now() WHERE lower(email)=lower(:e) AND used_at IS NULL"), {"e": body.email})  # a new link replaces old ones
        i = (await conn.execute(text("INSERT INTO bn.admin_invite (email,token_hash,invited_by,expires_at) VALUES (:e,:h,CAST(:b AS uuid),now()+interval '48 hours') RETURNING id,expires_at"),
                                {"e": body.email, "h": digest, "b": ctx.user_id})).one()  # fmt: skip
        await conn.execute(text("SELECT bn.audit_access('admin_invite.created','admin_invite',:i)"), {"i": i.id})
    return {"token": raw, "email": body.email, "expires_at": i.expires_at}


@router.post("/invites/accept", status_code=201)
async def accept(body: Accept, request: Request):
    ip = request.client.host if request.client else "?"
    if not await sec.allow(f"invite:{ip}", 10):
        raise Problem(429, "rate_limited", "Too many attempts. Wait a minute and try again.", {"Retry-After": "60"})
    pw = sec.hash_password(body.password)
    async with tx(Ctx()) as conn:
        i = (await conn.execute(text("UPDATE bn.admin_invite SET used_at=now() WHERE token_hash=:h AND used_at IS NULL AND expires_at>now() RETURNING id,email,invited_by"), {"h": sec.refresh_digest(body.token)})).one_or_none()
        if i is None:
            raise Problem(410, "invite_invalid", "This invitation has expired or was already used. Ask for a new one.")
        uid = uuid4()
        await conn.execute(text("INSERT INTO bn.app_user (id,email,password_hash,role,status,reviewed_by,reviewed_at) VALUES (:u,:e,:p,'ADMIN','ACTIVE',:b,now())"), {"u": uid, "e": i.email, "p": pw, "b": i.invited_by})
        await conn.execute(text("SELECT bn.audit_access('admin_invite.accepted','app_user',:i)"), {"i": uid})
    return {"email": i.email}
