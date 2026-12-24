"""RFC 9457 problem responses, and translation of database error codes into HTTP."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

from app.log import log


class Problem(Exception):
    def __init__(self, status: int, code: str, detail: str, headers: dict | None = None):
        self.status, self.code, self.detail, self.headers = status, code, detail, headers


# SQLSTATE -> (http status, code). BNxxx are raised by our own functions and triggers.
_SQLSTATE = {
    "BN404": (404, "not_found"),
    "BN403": (403, "forbidden"),
    "BN001": (409, "invalid_state"),
    "BN002": (409, "expired"),
    "BN003": (409, "manual_review_required"),
    "23505": (409, "already_exists"),
    "23503": (422, "unknown_reference"),
    "23514": (422, "constraint_violated"),
    "42501": (403, "forbidden"),
    "40P01": (503, "retry"),
    "40001": (503, "retry"),
    "55P03": (503, "retry"),
    "57014": (503, "timeout"),
}


def sqlstate(exc: BaseException) -> str | None:
    e: BaseException | None = getattr(exc, "orig", exc)
    while e is not None:
        if code := getattr(e, "sqlstate", None):
            return code
        e = e.__cause__
    return None


def _message(exc: DBAPIError) -> str:
    e: BaseException | None = exc.orig
    while e is not None and e.__cause__ is not None:
        e = e.__cause__
    return str(e).splitlines()[0]


def problem(request: Request, status: int, code: str, detail: str, headers=None, **extra) -> JSONResponse:
    rid = getattr(request.state, "request_id", None)
    return JSONResponse(
        {"type": "about:blank", "status": status, "code": code, "detail": detail, "request_id": rid, **extra},
        status_code=status,
        headers=headers,
        media_type="application/problem+json",
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def _p(r: Request, e: Problem):
        return problem(r, e.status, e.code, e.detail, e.headers)

    @app.exception_handler(HTTPException)
    async def _h(r: Request, e: HTTPException):
        return problem(r, e.status_code, "http_error", str(e.detail), e.headers)

    @app.exception_handler(RequestValidationError)
    async def _v(r: Request, e: RequestValidationError):
        # Never echo the rejected input: it may be a password or a phone number.
        errs = [{"field": ".".join(map(str, x["loc"][1:])), "message": x["msg"]} for x in e.errors()]
        return problem(r, 422, "validation_failed", "Some fields are not valid.", errors=errs)

    @app.exception_handler(DBAPIError)
    async def _d(r: Request, e: DBAPIError):
        state = sqlstate(e) or ""
        if state in _SQLSTATE:
            status, code = _SQLSTATE[state]
            # Only our own messages are written for users; driver text stays in the log.
            detail = _message(e) if state.startswith("BN") else code.replace("_", " ").capitalize() + "."
            return problem(r, status, code, detail, {"Retry-After": "1"} if status == 503 else None)
        if isinstance(e, OperationalError) or state[:2] in ("08", "57", "53"):
            log.error("database_unavailable", sqlstate=state)
            return problem(r, 503, "database_unavailable", "The database is not reachable.", {"Retry-After": "2"})
        log.exception("unhandled_db_error", sqlstate=state)
        return problem(r, 500, "internal_error", "Unexpected error.")

    async def _unavailable(r: Request, e: Exception):
        log.error("database_unavailable", error=type(e).__name__)
        return problem(r, 503, "database_unavailable", "The service is busy. Try again.", {"Retry-After": "2"})

    app.add_exception_handler(PoolTimeout, _unavailable)
    app.add_exception_handler(OSError, _unavailable)

    @app.exception_handler(Exception)
    async def _e(r: Request, e: Exception):
        log.exception("unhandled_error")
        return problem(r, 500, "internal_error", "Unexpected error.")
