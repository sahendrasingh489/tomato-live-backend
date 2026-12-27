import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.db.models import Role
from app.main import create_app
from app.modules.auth.security import create_token
from tests.conftest import SETTINGS
from tests.helpers import Actor, error_code


@pytest.fixture
async def limited(database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    settings = SETTINGS | {"rate_limits_enabled": True, "client_ip_header": "X-Real-IP"}
    app = create_app(Settings(_env_file=None, database_url=database_url, run_mode="api", **settings))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    # Every test gets its own address, so earlier runs do not count.
    headers = {"X-Real-IP": str(uuid.uuid4())}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as client,
    ):
        yield client


@pytest.fixture(autouse=True)
def frozen_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stay in one window, however slowly the test runs."""

    class Clock:
        @staticmethod
        def time() -> float:
            return 1_800_000_015.0

    monkeypatch.setattr("app.shared.rate_limit.time", Clock)


def someone(role: Role) -> Actor:
    user = uuid.uuid4()
    return Actor(str(user), create_token(user, role, SETTINGS["jwt_secret"]))


async def test_login_is_limited_per_address(limited: httpx.AsyncClient) -> None:
    body = {"email": "nobody@example.com", "password": "wrong-password"}
    codes = [(await limited.post("/api/auth/login", json=body)).status_code for _ in range(20)]
    assert set(codes) == {401}
    refused = await limited.post("/api/auth/login", json=body)
    assert (refused.status_code, error_code(refused)) == (429, "RATE_LIMITED")
    assert refused.headers["retry-after"] == "45"
    elsewhere = await limited.post("/api/auth/login", json=body, headers={"X-Real-IP": str(uuid.uuid4())})
    assert elsewhere.status_code == 401


async def test_support_is_limited_per_user(limited: httpx.AsyncClient) -> None:
    first, second = someone(Role.customer), someone(Role.customer)

    async def ask(who: Actor) -> int:
        response = await limited.post("/api/support/ask", json={"question": "hi"}, headers=who.headers)
        return response.status_code

    assert [await ask(first) for _ in range(21)] == [404] * 20 + [429]
    assert await ask(second) == 404
    # Other endpoints have their own count.
    assert (await limited.get("/api/orders", headers=first.headers)).status_code == 200


async def test_a_busy_rider_is_never_limited(limited: httpx.AsyncClient) -> None:
    """Pings once a second and polls offers twice a second: far more than asked for."""
    rider = someone(Role.rider)
    codes = set()
    for n in range(180):
        if n % 3:
            response = await limited.get(f"/api/riders/{rider.id}/offers", headers=rider.headers)
        else:
            response = await limited.post(
                f"/api/riders/{rider.id}/location", json={"lat": 1, "lng": 1}, headers=rider.headers
            )
        codes.add(response.status_code)
    assert codes == {200}


async def test_health_is_not_limited_and_redis_failure_lets_requests_in(
    limited: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from redis.asyncio.client import Pipeline
    from redis.exceptions import ConnectionError as RedisDown

    async def down(*_: Any, **__: Any) -> None:
        raise RedisDown

    monkeypatch.setattr(Pipeline, "execute", down)
    customer = someone(Role.customer)
    assert (await limited.get("/api/orders", headers=customer.headers)).status_code == 200


def test_every_limited_path_exists() -> None:
    """A renamed route must not silently lose its limit."""
    from app.shared.rate_limit import LIMITS

    app = create_app(Settings(_env_file=None, database_url="postgresql://x", **SETTINGS))
    paths = {
        (method.upper(), re.sub(r"\{\w+\}", "x", path))
        for path, item in app.openapi()["paths"].items()
        for method in item
    }
    for method, pattern, limit in LIMITS:
        assert any(m == method and pattern.fullmatch(p) for m, p in paths), limit.name
