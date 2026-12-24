import asyncio
import random
from collections.abc import Awaitable, Callable

from sqlalchemy.exc import DBAPIError

from app.errors import sqlstate
from app.metrics import DB_RETRIES

RETRYABLE = {"40P01", "40001"}  # deadlock victim, serialization failure: both fully rolled back


async def with_retry[T](fn: Callable[[], Awaitable[T]], attempts: int = 4, base_s: float = 0.02) -> T:
    """Re-run a WHOLE transaction. Safe only because PostgreSQL rolled the failed one back;
    ambiguous failures (connection lost during COMMIT) are not retried here, the client must
    repeat the call with the same Idempotency-Key."""
    for n in range(attempts):
        try:
            return await fn()
        except DBAPIError as e:
            state = sqlstate(e)
            if state not in RETRYABLE or n == attempts - 1:
                raise
            DB_RETRIES.labels(state).inc()
            await asyncio.sleep(random.uniform(0, base_s * 2**n))  # full jitter
    raise AssertionError("unreachable")
