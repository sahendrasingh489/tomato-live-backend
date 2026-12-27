import asyncio
import json
import time
import uuid

import asyncpg
import httpx

from app.modules.payments.signature import sign
from tests.helpers import Api, error_code, payment


async def test_forged_events_change_nothing(api: Api, client: httpx.AsyncClient) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    raw = json.dumps(payment(order)).encode()
    now = int(time.time())
    good = sign(api.secret, now, raw)

    attempts = [
        await api.webhook(raw, secret="whsec_wrong_secret"),
        await api.webhook(raw.replace(b"25000", b"25001"), signature=f"t={now},v1={good}"),
        await api.webhook(raw, signature=f"t={now + 1},v1={good}"),
        await api.webhook(raw, signature=f"t={now}"),
        await api.webhook(raw, signature="nonsense"),
        await client.post("/api/payments/webhook", content=raw),
    ]
    for response in attempts:
        assert (response.status_code, error_code(response)) == (401, "INVALID_SIGNATURE")
    assert (await api.get(cast.customer, order["id"]))["status"] == "PLACED"


async def test_old_event_is_rejected(api: Api) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    for at in (time.time() - 310, time.time() + 310):
        response = await api.webhook(payment(order), at=at)
        assert (response.status_code, error_code(response)) == (401, "STALE_SIGNATURE")
    assert (await api.get(cast.customer, order["id"]))["status"] == "PLACED"


async def test_signature_covers_the_exact_bytes(api: Api) -> None:
    """Unusual spacing must still verify: we sign what arrived, not a re-encoded copy."""
    cast = await api.cast()
    order = await api.order(cast)
    raw = json.dumps(payment(order), indent=4).encode() + b"\n"
    assert (await api.webhook(raw)).json() == {"received": True, "duplicate": False}


async def test_parallel_copies_have_one_effect(api: Api, sql: asyncpg.Connection) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    event = payment(order)
    responses = await asyncio.gather(*(api.webhook(event) for _ in range(20)))
    assert {r.status_code for r in responses} == {200}
    assert sum(not r.json()["duplicate"] for r in responses) == 1
    count = "SELECT count(*) FROM order_events WHERE order_id = $1 AND type = 'ACCEPTED'"
    assert await sql.fetchval(count, uuid.UUID(order["id"])) == 1


async def test_wrong_amount_does_not_use_up_the_event(api: Api) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    event_id = f"evt_{uuid.uuid4()}"
    for amount in (24_999, 0, -25_000, 10**30):
        wrong = await api.webhook(payment(order, event_id, amount))
        assert (wrong.status_code, error_code(wrong)) == (422, "AMOUNT_MISMATCH")
    assert (await api.get(cast.customer, order["id"]))["status"] == "PLACED"
    assert (await api.webhook(payment(order, event_id))).json()["duplicate"] is False


async def test_payment_after_cancel_is_flagged_for_refund(api: Api) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    await api.status(cast.customer, order["id"], "CANCELLED")
    assert (await api.pay(order)).status_code == 200
    after = await api.get(cast.customer, order["id"])
    assert (after["status"], after["refund_due"]) == ("CANCELLED", True)


async def test_second_payment_event_leaves_order_alone(api: Api) -> None:
    cast = await api.cast()
    order = await api.order(cast)
    await api.pay(order)
    await api.status(cast.restaurant, order["id"], "READY")
    assert (await api.pay(order)).status_code == 200
    assert (await api.get(cast.customer, order["id"]))["status"] == "READY"


async def test_other_cases(api: Api) -> None:
    assert (await api.webhook({"id": "evt_x", "type": "payment.failed"})).status_code == 200
    for order_id in (str(uuid.uuid4()), "not-a-uuid"):
        missing = await api.webhook(payment({"id": order_id, "total": 1}))
        assert (missing.status_code, error_code(missing)) == (404, "NOT_FOUND")
    for bad in (b"{", b"", b"[]", b'{"id":"e","type":"payment.succeeded"}'):
        response = await api.webhook(bad)
        assert (response.status_code, error_code(response)) == (400, "VALIDATION_ERROR")
