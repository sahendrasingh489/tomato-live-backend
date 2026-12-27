import asyncio
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.helpers import Api, error_code, order_body


async def test_create_order(api: Api) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    assert (order["status"], order["total"], order["rider_id"]) == ("PLACED", 25_000, None)
    assert await api.get(cast.restaurant, order["id"]) == order


async def test_menu_price_is_used_not_the_clients(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    url = f"/api/restaurants/{cast.restaurant.id}/menu"
    added = await client.post(url, json={"name": "Thali", "price": 18_000}, headers=cast.restaurant.headers)
    assert added.status_code == 201
    item = {"menu_item_id": added.json()["id"], "quantity": 3}
    body = {"restaurant_id": cast.restaurant.id, "items": [item]}
    order = await api.create(cast.customer, body)  # no drop: uses the saved address
    assert (order.status_code, order.json()["total"]) == (201, 54_000)

    with_price = body | {"items": [item | {"price": 1}]}
    assert error_code(await api.create(cast.customer, with_price)) == "VALIDATION_ERROR"
    elsewhere = body | {"restaurant_id": cast.other_restaurant.id}
    assert error_code(await api.create(cast.customer, elsewhere)) == "VALIDATION_ERROR"
    denied = await client.post(url, json={"name": "x", "price": 1}, headers=cast.other_restaurant.headers)
    assert denied.status_code == 403


async def test_real_restaurants_refuse_client_prices(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    email = f"{uuid.uuid4().hex}@example.com"
    body = {
        "role": "restaurant",
        "name": "Real",
        "email": email,
        "password": "correct-horse",
        "lat": 1,
        "lng": 1,
    }
    restaurant = (await client.post("/api/auth/register", json=body)).json()["user"]["id"]
    response = await api.create(cast.customer, order_body(cast) | {"restaurant_id": restaurant})
    assert (response.status_code, error_code(response)) == (400, "VALIDATION_ERROR")


async def test_replay_returns_the_same_order(api: Api) -> None:
    cast = await api.cast()
    key = str(uuid.uuid4())
    first = await api.create(cast.customer, order_body(cast), key)
    again = await api.create(cast.customer, order_body(cast), key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.headers["idempotent-replayed"] == "true"
    assert again.json() == first.json()

    changed = await api.create(cast.customer, order_body(cast, price=1), key)
    assert (changed.status_code, error_code(changed)) == (422, "IDEMPOTENCY_KEY_REUSED")
    # Keys belong to one customer.
    other = await api.create(cast.other_customer, order_body(cast), key)
    assert other.status_code == 201
    assert other.json()["id"] != first.json()["id"]


async def test_parallel_identical_calls_create_one_order(api: Api, sql: asyncpg.Connection) -> None:
    cast = await api.cast()
    key = str(uuid.uuid4())
    responses = await asyncio.gather(*(api.create(cast.customer, order_body(cast), key) for _ in range(20)))
    assert sorted(r.status_code for r in responses) == [200] * 19 + [201]
    assert len({r.json()["id"] for r in responses}) == 1
    assert await sql.fetchval("SELECT count(*) FROM orders WHERE idempotency_key = $1", key) == 1


async def test_missing_key(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    response = await client.post("/api/orders", json=order_body(cast), headers=cast.customer.headers)
    assert (response.status_code, error_code(response)) == (400, "IDEMPOTENCY_KEY_REQUIRED")


@pytest.mark.parametrize(
    "change",
    [
        {"items": []},
        {"items": [{"name": "x", "quantity": 0, "price": 1}]},
        {"items": [{"name": "x", "quantity": 1, "price": -1}]},
        {"items": [{"name": "x", "quantity": 1, "price": 1.5}]},
        {"drop": {"lat": 91, "lng": 0}},
        {"restaurant_id": "nope"},
        {"extra": True},
    ],
)
async def test_bad_order_bodies(api: Api, change: dict[str, Any]) -> None:
    cast = await api.cast()
    response = await api.create(cast.customer, order_body(cast) | change)
    assert (response.status_code, error_code(response)) == (400, "VALIDATION_ERROR")
    assert response.json()["error"]["details"]


async def test_who_can_do_what(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    admin = await api.admin()
    order = await api.order(cast)
    outsiders = (cast.other_customer, cast.other_restaurant, cast.rider)
    for outsider in outsiders:
        read = await client.get(f"/api/orders/{order['id']}", headers=outsider.headers)
        assert (read.status_code, error_code(read)) == (403, "FORBIDDEN")
        assert (await api.status(outsider, order["id"], "CANCELLED")).status_code == 403
    assert (await api.get(admin, order["id"]))["status"] == "PLACED"
    for actor in (cast.restaurant, cast.rider, admin):
        assert (await api.create(actor, order_body(cast))).status_code == 403
    missing = await client.get(f"/api/orders/{uuid.uuid4()}", headers=admin.headers)
    assert (missing.status_code, error_code(missing)) == (404, "NOT_FOUND")


async def test_illegal_transition_changes_nothing(api: Api, sql: asyncpg.Connection) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    row = (
        "SELECT o.*, (SELECT count(*) FROM order_events e WHERE e.order_id = o.id) "
        "FROM orders o WHERE o.id = $1"
    )
    before = await sql.fetchrow(row, uuid.UUID(order["id"]))
    skipped = await api.status(cast.restaurant, order["id"], "READY")
    assert (skipped.status_code, error_code(skipped)) == (409, "ILLEGAL_TRANSITION")
    unpaid = await api.status(cast.restaurant, order["id"], "ACCEPTED")
    assert (unpaid.status_code, error_code(unpaid)) == (409, "PAYMENT_REQUIRED")
    assert await sql.fetchrow(row, uuid.UUID(order["id"])) == before


async def test_paid_order_reaches_ready(api: Api) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    assert (await api.pay(order)).status_code == 200
    accepted = await api.get(cast.customer, order["id"])
    assert accepted["status"] == "ACCEPTED"
    assert accepted["promised_at"]
    assert (await api.status(cast.restaurant, order["id"], "ACCEPTED")).status_code == 200  # harmless repeat
    ready = await api.status(cast.restaurant, order["id"], "READY")
    assert (ready.status_code, ready.json()["status"]) == (200, "READY")
    late = await api.status(cast.customer, order["id"], "CANCELLED")
    assert (late.status_code, error_code(late)) == (409, "ILLEGAL_TRANSITION")
    cancelled = await api.status(cast.restaurant, order["id"], "CANCELLED")
    assert cancelled.json()["refund_due"] is True


async def test_racing_cancel_and_ready_have_one_winner(api: Api) -> None:
    cast = await api.cast()
    for _ in range(10):
        order = await api.order(cast)
        await api.pay(order)
        cancel, ready = await asyncio.gather(
            api.status(cast.customer, order["id"], "CANCELLED"),
            api.status(cast.restaurant, order["id"], "READY"),
        )
        assert sorted((cancel.status_code, ready.status_code)) == [200, 409]
        final = (await api.get(cast.customer, order["id"]))["status"]
        assert final == ("CANCELLED" if cancel.status_code == 200 else "READY")


async def test_listing_pages_through_everything_once(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    created = [(await api.order(cast))["id"] for _ in range(5)]
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = (await client.get("/api/orders", params=params, headers=cast.customer.headers)).json()
        seen += [o["id"] for o in page["orders"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == created[::-1]
    bad = await client.get("/api/orders", params={"cursor": "%%%"}, headers=cast.customer.headers)
    assert (bad.status_code, error_code(bad)) == (400, "VALIDATION_ERROR")
