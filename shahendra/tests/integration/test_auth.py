import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from tests.helpers import Api, error_code


def account(role: str, **extra: object) -> dict[str, object]:
    email = f"{uuid.uuid4().hex}@Example.com"
    return {"role": role, "name": "Asha", "email": email, "password": "correct-horse", **extra}


@pytest.mark.parametrize(
    ("role", "extra"),
    [("customer", {}), ("restaurant", {"lat": 28.6, "lng": 77.2}), ("rider", {"capacity": 3})],
)
async def test_register_then_login(client: httpx.AsyncClient, role: str, extra: dict[str, object]) -> None:
    body = account(role, **extra)
    created = await client.post("/api/auth/register", json=body)
    assert created.status_code == 201, created.text
    login = await client.post("/api/auth/login", json={"email": body["email"], "password": body["password"]})
    assert login.status_code == 200
    assert login.json()["user"]["role"] == role
    listing = await client.get("/api/orders", headers={"Authorization": f"Bearer {login.json()['token']}"})
    assert listing.json() == {"orders": [], "next_cursor": None}


async def test_seeded_admin_can_log_in(api: Api) -> None:
    assert (await api.admin()).token


@pytest.mark.parametrize(
    "body",
    [
        account("admin"),
        account("restaurant"),
        account("customer", lat=28.6),
        account("customer") | {"password": "short"},
        account("customer") | {"email": "nope"},
        account("customer") | {"name": "a\x00b"},
        account("customer") | {"unexpected": 1},
    ],
)
async def test_bad_registration(client: httpx.AsyncClient, body: dict[str, object]) -> None:
    response = await client.post("/api/auth/register", json=body)
    assert (response.status_code, error_code(response)) == (400, "VALIDATION_ERROR")


async def test_duplicate_email_ignores_case(client: httpx.AsyncClient) -> None:
    body = account("customer")
    await client.post("/api/auth/register", json=body)
    response = await client.post("/api/auth/register", json=body | {"email": str(body["email"]).upper()})
    assert (response.status_code, error_code(response)) == (409, "EMAIL_TAKEN")


async def test_wrong_password_and_unknown_email_look_the_same(client: httpx.AsyncClient) -> None:
    body = account("customer")
    await client.post("/api/auth/register", json=body)
    wrong = await client.post("/api/auth/login", json={"email": body["email"], "password": "wrong-one"})
    unknown = await client.post("/api/auth/login", json={"email": "no@one.example", "password": "wrong-one"})
    assert wrong.status_code == unknown.status_code == 401
    assert error_code(wrong) == error_code(unknown) == "INVALID_CREDENTIALS"


async def test_bad_tokens(client: httpx.AsyncClient) -> None:
    secret = "test-secret-test-secret-test-secret-00"
    past, future = datetime.now(UTC) - timedelta(minutes=1), datetime.now(UTC) + timedelta(hours=1)
    claims = {"sub": str(uuid.uuid4()), "role": "customer"}
    tokens = [
        "garbage",
        jwt.encode(claims | {"exp": past}, secret, algorithm="HS256"),
        jwt.encode(claims | {"exp": future}, "another-secret-another-secret-12345", algorithm="HS256"),
        jwt.encode(claims | {"exp": future}, None, algorithm="none"),
        jwt.encode(claims | {"exp": future, "role": "root"}, secret, algorithm="HS256"),
        jwt.encode(claims, secret, algorithm="HS256"),
    ]
    responses = [await client.get("/api/orders")]
    responses += [await client.get("/api/orders", headers={"Authorization": f"Bearer {t}"}) for t in tokens]
    for response in responses:
        assert (response.status_code, error_code(response)) == (401, "UNAUTHENTICATED")
