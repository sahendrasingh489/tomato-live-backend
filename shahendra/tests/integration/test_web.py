"""The web page and the endpoints that exist for it."""

import json
import re

import httpx

from app.config import Settings
from app.main import create_app
from app.web import FILES
from tests.conftest import SETTINGS
from tests.helpers import Api, error_code


async def test_page_and_every_file_it_uses(client: httpx.AsyncClient) -> None:
    page = await client.get("/")
    assert page.status_code == 200 and "script-src" not in page.headers["content-security-policy"]
    assert "default-src 'self'" in page.headers["content-security-policy"]
    used = set(re.findall(r'(?:src|href)="(/ui/[^"]+)"', page.text))
    for script in FILES.glob("*.js"):
        used |= {f"/ui/{name}" for name in re.findall(r'from "\./([^"]+)"', script.read_text("utf-8"))}
    assert len(used) > 5
    for path in used:
        response = await client.get(path)
        assert (response.status_code, response.headers["cache-control"]) == (200, "no-cache"), path


async def test_page_does_not_change_other_errors(client: httpx.AsyncClient) -> None:
    for path in ("/ui/nope.js", "/ui/../config.py", "/ui/%2e%2e/config.py", "/nope"):
        missing = await client.get(path)
        assert (missing.status_code, error_code(missing)) == (404, "NOT_FOUND"), path


async def test_mock_payment_uses_the_real_webhook(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    body = {"order_id": order["id"]}
    for who in (cast.other_customer, cast.restaurant):
        denied = await client.post("/api/eval/checkout", json=body, headers=who.headers)
        assert (denied.status_code, error_code(denied)) == (403, "FORBIDDEN")
    signed = (await client.post("/api/eval/checkout", json=body, headers=cast.customer.headers)).json()
    assert json.loads(signed["payload"])["data"]["amount"] == order["total"]
    for duplicate in (False, True):
        headers = {"X-Signature": signed["signature"]}
        paid = await client.post("/api/payments/webhook", content=signed["payload"], headers=headers)
        assert paid.json() == {"received": True, "duplicate": duplicate}
    assert (await api.get(cast.customer, order["id"]))["status"] == "ACCEPTED"


async def test_without_hooks_there_is_no_mock_payment() -> None:
    settings = SETTINGS | {"eval_hooks_enabled": False}
    app = create_app(Settings(_env_file=None, database_url="postgresql://x", **settings))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/ui/config")).json() == {"demo": False}
        assert (await client.post("/api/eval/checkout", json={})).status_code == 404


async def test_nearby_restaurants_and_profile(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    headers = cast.customer.headers
    found = (await client.get("/api/restaurants", params=cast.near, headers=headers)).json()["restaurants"]
    assert {r["id"] for r in found} == {cast.restaurant.id, cast.other_restaurant.id}
    assert found[0]["distance_m"] <= found[1]["distance_m"] <= 2000
    away = {"lat": cast.near["lat"] + 1, "lng": cast.near["lng"]}
    assert (await client.get("/api/restaurants", params=away, headers=headers)).json() == {"restaurants": []}
    assert (await client.get("/api/restaurants", params=cast.near)).status_code == 401
    assert (await client.get("/api/restaurants", headers=headers)).status_code == 400

    me = (await client.get("/api/auth/me", headers=headers)).json()
    assert (me["id"], me["role"]) == (cast.customer.id, "customer") and me["lat"] is not None
    assert (await client.get("/api/auth/me")).status_code == 401
