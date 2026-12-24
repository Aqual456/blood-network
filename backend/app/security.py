"""Password hashing, tokens, rate limiting and field encryption."""

import base64
import hashlib
import os
import secrets
import time
from collections import defaultdict, deque

import jwt
import redis.asyncio as aioredis
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import settings
from app.log import log

_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)  # OWASP minimum for Argon2id
_DUMMY = _ph.hash("timing-equaliser")


def hash_password(p: str) -> str:
    return _ph.hash(p)


def verify_password(stored: str | None, given: str) -> bool:
    """Spend the same time whether or not the account exists, so timing does not reveal emails."""
    try:
        return _ph.verify(stored or _DUMMY, given) and stored is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


def issue_access(user_id: str, role: str, org_id: str, sid: str) -> str:
    now = int(time.time())
    claims = {"sub": user_id, "role": role, "org": org_id, "sid": sid, "iat": now, "exp": now + settings().access_ttl_s, "iss": "blood-network", "aud": "bn-api"}
    return jwt.encode(claims, settings().jwt_secret, algorithm="HS256")


def read_access(token: str) -> dict:
    return jwt.decode(
        token, settings().jwt_secret, algorithms=["HS256"], audience="bn-api", issuer="blood-network",
        options={"require": ["exp", "sub", "role", "sid"]},
    )  # fmt: skip


def new_refresh() -> tuple[str, bytes]:
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode()).digest()


def refresh_digest(raw: str) -> bytes:
    return hashlib.sha256(raw.encode()).digest()


# ---- AES-256-GCM ----
def _keys() -> dict[str, bytes]:
    out = {}
    for part in settings().pii_keys.split(","):
        kid, _, b64 = part.strip().partition(":")
        out[kid] = base64.b64decode(b64)
        if len(out[kid]) != 32:
            raise RuntimeError(f"PII key {kid!r} must be 32 bytes")
    return out


def encrypt_field(plain: str, aad: str) -> tuple[bytes, bytes, str]:
    kid, key = next(iter(_keys().items()))
    nonce = os.urandom(12)
    return AESGCM(key).encrypt(nonce, plain.encode(), aad.encode()), nonce, kid


def decrypt_field(ct: bytes, nonce: bytes, kid: str, aad: str) -> str:
    return AESGCM(_keys()[kid]).decrypt(nonce, ct, aad.encode()).decode()


# ---- rate limiting ----
_redis: aioredis.Redis | None = None
_local: dict[str, deque] = defaultdict(deque)


async def allow(key: str, limit: int, window_s: int = 60) -> bool:
    """Fixed window in Redis, shared by all API instances. If Redis is down we degrade to a
    per-process sliding window: weaker, but login neither breaks nor becomes unlimited."""
    global _redis
    if settings().redis_url:
        try:
            _redis = _redis or aioredis.from_url(settings().redis_url, socket_timeout=0.25, socket_connect_timeout=0.25)
            k = f"rl:{key}:{int(time.time()) // window_s}"
            async with _redis.pipeline(transaction=True) as p:
                n, _ = await p.incr(k).expire(k, window_s * 2).execute()
            return n <= limit
        except Exception as e:  # noqa: BLE001 - any Redis failure means "degrade"
            log.warning("rate_limiter_degraded", error=type(e).__name__)
    now, q = time.monotonic(), _local[key]
    while q and q[0] < now - window_s:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True
