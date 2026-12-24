import asyncio
import re
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app import errors
from app.api import analytics, auth, care, ops
from app.config import settings
from app.db import dispose, engine
from app.log import log
from app.metrics import HTTP
from app.services import traffic
from app.services.live import listen_loop


@asynccontextmanager
async def lifespan(_: FastAPI):
    t = asyncio.create_task(listen_loop())
    yield
    await traffic.stop()
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await dispose()


app = FastAPI(title="Blood Network API", version="1.0.0", lifespan=lifespan,
              description="Eligibility and logistics only. Every unit needs a crossmatch and clinical verification before transfusion.")  # fmt: skip
errors.install(app)
app.add_middleware(CORSMiddleware, allow_origins=settings().cors_origins.split(","), allow_credentials=True, allow_methods=["GET", "POST", "PATCH"],
                   allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Correlation-ID", "Last-Event-ID"])  # fmt: skip
_SAFE_ID = re.compile(r"^[A-Za-z0-9\-_.]{8,64}$")


class Edge:
    """Pure ASGI, not BaseHTTPMiddleware, which would buffer the SSE stream."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        req = Request(scope)
        rid, cid = str(uuid4()), req.headers.get("x-correlation-id", "")
        cid = cid if _SAFE_ID.match(cid) else rid  # client text goes into logs, so accept only safe ids
        scope.setdefault("state", {}).update(request_id=rid, correlation_id=cid)
        structlog.contextvars.bind_contextvars(request_id=rid, correlation_id=cid)
        t0, status, size, limit = time.perf_counter(), 500, 0, settings().max_body_bytes

        async def limited():
            nonlocal size
            m = await receive()
            size += len(m.get("body", b""))
            if size > limit:
                raise errors.Problem(413, "body_too_large", "The request body is too large.")
            return m

        async def tagged(m):
            nonlocal status
            if m["type"] == "http.response.start":
                status = m["status"]
                m["headers"] = [*m.get("headers", []), (b"x-request-id", rid.encode()), (b"x-correlation-id", cid.encode()), (b"x-content-type-options", b"nosniff"),
                                (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer")]  # fmt: skip
            await send(m)

        try:
            if int(req.headers.get("content-length") or 0) > limit:
                return await errors.problem(req, 413, "body_too_large", "The request body is too large.")(scope, receive, tagged)
            await self.inner(scope, limited, tagged)
        finally:
            dt, route = time.perf_counter() - t0, getattr(scope.get("route"), "path", "unmatched")
            if not route.endswith("/stream"):
                HTTP.labels(req.method, route, status).observe(dt)
            log.info("http", method=req.method, route=route, status=status, ms=round(dt * 1000, 1))
            structlog.contextvars.clear_contextvars()


app.add_middleware(Edge)
for r in (auth.router, care.router, ops.router, analytics.router):
    app.include_router(r, prefix="/api/v1")


@app.get("/health/live", tags=["health"])
async def live():
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
async def ready():
    try:
        async with asyncio.timeout(3), engine().connect() as c:
            await c.execute(text("SELECT 1 FROM bn.compatibility_rule LIMIT 1"))
        return {"status": "ready", "event_transport": "kafka" if settings().kafka_bootstrap else "direct (Kafka disabled)"}
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"status": "not_ready", "database": type(e).__name__}, status_code=503)


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
