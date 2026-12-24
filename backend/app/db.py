"""One transaction = one `Ctx`. RLS and audit triggers read the caller from transaction-local
settings, so a pooled connection can never leak one user's identity into the next request."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.config import settings

_engine: AsyncEngine | None = None


def engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            settings().dsn.replace("postgresql://", "postgresql+asyncpg://", 1),
            pool_size=settings().pool_size,
            max_overflow=0,  # bounded: excess load queues here instead of exhausting PostgreSQL
            pool_timeout=10,
            pool_pre_ping=True,
            connect_args={
                "timeout": 5,
                "server_settings": {
                    "application_name": "bn-api",
                    "statement_timeout": "10000",
                    "lock_timeout": "4000",
                    "idle_in_transaction_session_timeout": "15000",
                },
            },
        )
    return _engine


async def dispose() -> None:
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None


@dataclass(frozen=True)
class Ctx:
    role: str = "SYSTEM"
    user_id: str = ""
    org_id: str = ""
    request_id: str = ""
    correlation_id: str = ""
    reason: str = ""

    def because(self, reason: str | None) -> "Ctx":
        return replace(self, reason=reason or "")


def system_ctx(reason: str) -> Ctx:
    return Ctx(reason=reason, correlation_id=str(uuid4()))


_SET = text(
    "SELECT set_config('bn.role',:role,true), set_config('bn.user_id',:user_id,true),"
    "set_config('bn.org_id',:org_id,true), set_config('bn.request_id',:request_id,true),"
    "set_config('bn.correlation_id',:correlation_id,true), set_config('bn.reason',:reason,true)"
)


@asynccontextmanager
async def tx(ctx: Ctx) -> AsyncIterator[AsyncConnection]:
    async with engine().begin() as conn:
        await conn.execute(_SET, ctx.__dict__)
        yield conn
