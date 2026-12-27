import json
import random
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.modules.payments.signature import sign

NEAR = {"lat": 28.6, "lng": 77.2}


@dataclass
class Actor:
    id: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class Cast:
    customer: Actor
    other_customer: Actor
    restaurant: Actor
    other_restaurant: Actor
    rider: Actor
    other_rider: Actor
    near: dict[str, float]
    riders: list[Actor]


class Api:
    def __init__(self, client: httpx.AsyncClient, secret: str) -> None:
        self.client = client
        self.secret = secret

    async def cast(self, riders: int = 2, capacity: int = 2) -> Cast:
        # Each cast gets its own part of the world, so riders of other tests are out of range.
        near = {"lat": random.uniform(-60, 60), "lng": random.uniform(-170, 170)}
        body = {
            "riders": riders,
            "restaurants": 2,
            "customers": 2,
            "near": near,
            "rider_capacity": capacity,
        }
        data = (await self.client.post("/api/eval/actors", json=body)).raise_for_status().json()
        customers, restaurants, actors = (
            [Actor(a["id"], a["token"]) for a in data[k]] for k in ("customers", "restaurants", "riders")
        )
        return Cast(*customers, *restaurants, *actors[:2], near=near, riders=actors)

    async def ping(self, rider: Actor, lat: float, lng: float) -> httpx.Response:
        return await self.client.post(
            f"/api/riders/{rider.id}/location", json={"lat": lat, "lng": lng}, headers=rider.headers
        )

    async def offers(self, rider: Actor) -> list[dict[str, Any]]:
        response = await self.client.get(f"/api/riders/{rider.id}/offers", headers=rider.headers)
        assert response.status_code == 200, response.text
        return response.json()["offers"]  # type: ignore[no-any-return]

    async def accept(self, rider: Actor, offer_id: str) -> httpx.Response:
        return await self.client.post(
            f"/api/riders/{rider.id}/offers/{offer_id}/accept", headers=rider.headers
        )

    async def ready(self, cast: Cast) -> dict[str, Any]:
        order = await self.order(cast)
        assert (await self.pay(order)).status_code == 200
        response = await self.status(cast.restaurant, order["id"], "READY")
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    async def admin(self) -> Actor:
        body = {"email": "root@tomato.example", "password": "admin-password"}
        data = (await self.client.post("/api/auth/login", json=body)).raise_for_status().json()
        return Actor(data["user"]["id"], data["token"])

    async def create(self, who: Actor, body: dict[str, Any], key: str | None = None) -> httpx.Response:
        headers = who.headers | {"Idempotency-Key": key or str(uuid.uuid4())}
        return await self.client.post("/api/orders", json=body, headers=headers)

    async def order(self, cast: Cast) -> dict[str, Any]:
        response = await self.create(cast.customer, order_body(cast))
        assert response.status_code == 201, response.text
        return response.json()  # type: ignore[no-any-return]

    async def status(self, who: Actor, order_id: str, status: str) -> httpx.Response:
        return await self.client.post(
            f"/api/orders/{order_id}/status", json={"status": status}, headers=who.headers
        )

    async def get(self, who: Actor, order_id: str) -> dict[str, Any]:
        response = await self.client.get(f"/api/orders/{order_id}", headers=who.headers)
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    async def webhook(
        self, event: Any, *, at: float | None = None, secret: str | None = None, signature: str | None = None
    ) -> httpx.Response:
        raw = event if isinstance(event, bytes) else json.dumps(event).encode()
        t = int(time.time() if at is None else at)
        header = signature or f"t={t},v1={sign(secret or self.secret, t, raw)}"
        headers = {"X-Signature": header, "Content-Type": "application/json"}
        return await self.client.post("/api/payments/webhook", content=raw, headers=headers)

    async def pay(self, order: dict[str, Any]) -> httpx.Response:
        return await self.webhook(payment(order))


def order_body(cast: Cast, price: int = 12_500) -> dict[str, Any]:
    items = [{"name": "Paneer Roll", "quantity": 2, "price": price}]
    return {"restaurant_id": cast.restaurant.id, "items": items, "drop": cast.near}


def payment(order: dict[str, Any], event_id: str | None = None, amount: int | None = None) -> dict[str, Any]:
    data = {"order_id": order["id"], "amount": order["total"] if amount is None else amount}
    return {"id": event_id or f"evt_{uuid.uuid4()}", "type": "payment.succeeded", "data": data}


def error_code(response: httpx.Response) -> str:
    """Also checks that every error has exactly the agreed shape."""
    body = response.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) == {"code", "message", "details", "request_id"}
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    return body["error"]["code"]  # type: ignore[no-any-return]
