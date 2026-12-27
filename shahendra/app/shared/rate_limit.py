"""Request limits per minute, counted in Redis so that all processes share them.

Fixed one-minute windows: simple and one round trip, but a burst across a window edge can reach
twice the limit. If Redis is down, requests are let through: a limiter must not stop the service.
"""

import logging
import re
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings
from app.modules.auth.security import decode_token
from app.redis.keys import rate_key
from app.shared.errors import AppError, error_response

log = logging.getLogger("app.rate_limit")

WINDOW_SECONDS = 60


@dataclass(frozen=True)
class Limit:
    name: str
    per_minute: int
    by_ip: bool = False


# Far above normal use: a rider pings 12 times a minute.
LIMITS = (
    ("POST", re.compile(r"/api/auth/login"), Limit("login", 20, by_ip=True)),
    ("POST", re.compile(r"/api/payments/webhook"), Limit("webhook", 1200, by_ip=True)),
    ("POST", re.compile(r"/api/orders"), Limit("order", 600)),
    ("POST", re.compile(r"/api/riders/[^/]+/location"), Limit("location", 300)),
    ("POST", re.compile(r"/api/support/ask"), Limit("support", 20)),
)
OTHER = Limit("other", 1200)


def limit_for(method: str, path: str) -> Limit:
    for wanted, pattern, limit in LIMITS:
        if method == wanted and pattern.fullmatch(path):
            return limit
    return OTHER


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, redis: Redis, settings: Settings) -> None:
        self.app = app
        self.redis = redis
        self.settings = settings

    def _caller(self, request: Request, limit: Limit) -> str:
        if not limit.by_ip:
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            if scheme.lower() == "bearer":
                try:
                    return f"user:{decode_token(token.strip(), self.settings.jwt_secret).id}"
                except AppError:
                    pass  # not a real user, so count the address
        header = self.settings.client_ip_header
        forwarded = request.headers.get(header) if header else None
        return f"ip:{forwarded or (request.client.host if request.client else 'unknown')}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        limit = limit_for(scope["method"], scope["path"])
        now = time.time()
        key = rate_key(limit.name, self._caller(request, limit), int(now // WINDOW_SECONDS))
        used = 0
        try:
            async with self.redis.pipeline(transaction=False) as pipe:
                pipe.incr(key)
                pipe.expire(key, WINDOW_SECONDS * 2)
                used = (await pipe.execute())[0]
        except (RedisError, OSError):
            log.warning("rate limiter unavailable, request allowed")
        if used > limit.per_minute:
            wait = WINDOW_SECONDS - int(now % WINDOW_SECONDS)
            message = f"Limit is {limit.per_minute} per minute. Try again in {wait} s"
            response = error_response(request, 429, "RATE_LIMITED", message)
            response.headers["Retry-After"] = str(wait)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
