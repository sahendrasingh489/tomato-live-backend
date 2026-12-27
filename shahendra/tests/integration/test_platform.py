"""Error format, docs, health, test hook and database constraints."""

import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from app.config import Settings
from app.main import create_app
from tests.conftest import SETTINGS
from tests.helpers import NEAR, Api, error_code


async def test_errors_share_one_format(client: httpx.AsyncClient) -> None:
    json_type = {"Content-Type": "application/json"}
    cases = [
        (await client.get("/nope"), 404, "NOT_FOUND"),
        (await client.delete("/api/orders"), 405, "METHOD_NOT_ALLOWED"),
        (await client.post("/api/auth/login", content="{", headers=json_type), 400, "VALIDATION_ERROR"),
        (await client.post("/api/auth/login"), 400, "VALIDATION_ERROR"),
    ]
    for response, status, code in cases:
        assert (response.status_code, error_code(response)) == (status, code)


async def test_unexpected_failure_hides_details() -> None:
    app = create_app(Settings(_env_file=None, database_url="postgresql://x", **SETTINGS))

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret detail")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom")
    assert (response.status_code, error_code(response)) == (500, "INTERNAL")
    assert "secret detail" not in response.text


async def test_database_down_gives_503_and_hook_can_be_off() -> None:
    down = "postgresql://tomato:tomato@127.0.0.1:1/none"
    settings = SETTINGS | {"eval_hooks_enabled": False}
    app = create_app(Settings(_env_file=None, database_url=down, **settings))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post("/api/auth/login", json={"email": "a@b.co", "password": "whatever"})
        assert (login.status_code, error_code(login)) == (503, "UNAVAILABLE")
        health = await client.get("/healthz")
        assert (health.status_code, health.json()["postgres"]) == (503, "down")
        hook = await client.post("/api/eval/actors", json={"riders": 1})
        assert (hook.status_code, error_code(hook)) == (404, "NOT_FOUND")


async def test_health_and_docs(client: httpx.AsyncClient) -> None:
    health = await client.get("/healthz")
    assert (health.status_code, health.json()) == (200, {"status": "ok", "postgres": "ok", "redis": "ok"})
    assert (await client.get("/docs")).status_code == 200
    spec = (await client.get("/openapi.json")).json()
    assert {
        "/api/orders",
        "/api/orders/{order_id}",
        "/api/orders/{order_id}/status",
        "/api/payments/webhook",
        "/api/eval/actors",
    } <= set(spec["paths"])
    assert "HTTPValidationError" not in str(spec)
    assert {"400", "401", "422"} <= set(spec["paths"]["/api/orders"]["post"]["responses"])


async def test_hook_shape_matches_the_brief(client: httpx.AsyncClient) -> None:
    body = {"riders": 3, "restaurants": 2, "customers": 1, "near": NEAR, "rider_capacity": 4}
    data = (await client.post("/api/eval/actors", json=body)).json()
    assert {k: len(v) for k, v in data.items()} == {"riders": 3, "restaurants": 2, "customers": 1}
    assert all(set(r) == {"id", "token", "capacity"} and r["capacity"] == 4 for r in data["riders"])
    assert all(set(a) == {"id", "token"} for a in data["restaurants"] + data["customers"])


async def _order_and_rider(api: Api) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    cast = await api.cast()
    order = await api.order(cast)
    return uuid.UUID(order["id"]), uuid.UUID(cast.rider.id), uuid.UUID(cast.other_rider.id)


async def test_database_refuses_broken_promises(api: Api, sql: asyncpg.Connection) -> None:
    """The backstop: these hold even if application code is wrong."""
    order, rider, other = await _order_and_rider(api)
    for load in (3, -1):
        with pytest.raises(asyncpg.CheckViolationError):
            await sql.execute("UPDATE riders SET load = $2 WHERE user_id = $1", rider, load)
    with pytest.raises(asyncpg.CheckViolationError):
        await sql.execute("UPDATE orders SET status = 'PICKED_UP' WHERE id = $1", order)

    offer = (
        "INSERT INTO offers (id, order_id, rider_id, status, distance_m, expires_at) "
        "VALUES (gen_random_uuid(), $1, $2, $3, 1, now())"
    )
    status: Any
    for status in ("PENDING", "ACCEPTED"):
        await sql.execute(offer, order, rider, status)
        with pytest.raises(asyncpg.UniqueViolationError):
            await sql.execute(offer, order, other, status)
    await sql.execute(offer, order, other, "EXPIRED")
