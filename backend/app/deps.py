import time
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Header, Request
from sqlalchemy import text

from app.db import Ctx, tx
from app.errors import Problem
from app.security import read_access

_status: dict[str, tuple[float, bool]] = {}
STATUS_TTL_S = 5


def forget(user_id: str) -> None:
    _status.pop(user_id, None)


async def _active(user_id: str) -> bool:
    """A signed token stays valid for 15 minutes; a suspended account must not. Checking the
    database, cached for 5 s, bounds that gap without a query on every request."""
    hit = _status.get(user_id)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    async with tx(Ctx()) as conn:
        ok = (await conn.execute(text("SELECT status='ACTIVE' FROM bn.app_user WHERE id=CAST(:i AS uuid)"), {"i": user_id})).scalar() is True
    if len(_status) > 10_000:
        _status.clear()
    _status[user_id] = (time.monotonic() + STATUS_TTL_S, ok)
    return ok


async def current(request: Request, authorization: Annotated[str | None, Header()] = None) -> Ctx:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Problem(401, "unauthenticated", "Sign in to continue.", {"WWW-Authenticate": "Bearer"})
    try:
        c = read_access(token)
    except jwt.PyJWTError:
        raise Problem(401, "invalid_token", "Your session has expired. Sign in again.", {"WWW-Authenticate": "Bearer"}) from None
    if not await _active(c["sub"]):
        raise Problem(401, "account_inactive", "This account is no longer active.", {"WWW-Authenticate": "Bearer"})
    return Ctx(role=c["role"], user_id=c["sub"], org_id=c["org"], request_id=request.state.request_id, correlation_id=request.state.correlation_id)


def require(*roles: str):
    def dep(ctx: Annotated[Ctx, Depends(current)]) -> Ctx:
        if ctx.role not in roles:
            raise Problem(403, "forbidden", "Your role cannot do this.")
        return ctx

    return dep


AnyUser = Annotated[Ctx, Depends(current)]
Admin = Annotated[Ctx, Depends(require("ADMIN"))]
Hospital = Annotated[Ctx, Depends(require("HOSPITAL"))]
Bank = Annotated[Ctx, Depends(require("BLOOD_BANK"))]
Requester = Annotated[Ctx, Depends(require("HOSPITAL", "ADMIN"))]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=8, max_length=200, pattern=r"^[\x21-\x7e]+$")]


def cursor_encode(ts, id_: UUID) -> str:
    return f"{ts.isoformat()}_{id_}"


def cursor_decode(c: str | None):
    from datetime import datetime

    if not c:
        return None, None
    try:
        ts, _, id_ = c.rpartition("_")
        return datetime.fromisoformat(ts), UUID(id_)
    except ValueError:
        raise Problem(422, "invalid_cursor", "The page cursor is not valid.") from None
