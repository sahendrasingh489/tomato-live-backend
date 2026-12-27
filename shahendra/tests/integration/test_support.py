"""Support answers. The fake model sits behind the real SDK, so the real tool loop runs."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import asyncpg
import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from fastapi import FastAPI

from app.modules.support.assistant import Assistant
from tests.helpers import Actor, Api, Cast, error_code

Handler = Callable[[dict[str, Any]], Awaitable[httpx2.Response] | httpx2.Response]


def message(content: list[dict[str, Any]], stop_reason: str) -> httpx2.Response:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return httpx2.Response(200, json=body)


def call(tool: str) -> httpx2.Response:
    return message([{"type": "tool_use", "id": "toolu_1", "name": tool, "input": {}}], "tool_use")


def say(answer: str, status: str, stop_reason: str = "end_turn") -> httpx2.Response:
    text = json.dumps({"answer": answer, "claimed_status": status})
    return message([{"type": "text", "text": text}], stop_reason)


def tool_result(request: dict[str, Any]) -> dict[str, Any] | None:
    content = request["messages"][-1]["content"]
    if isinstance(content, str) or content[0]["type"] != "tool_result":
        return None
    result = content[0]["content"]
    data: dict[str, Any] = json.loads(result if isinstance(result, str) else result[0]["text"])
    return data


@pytest.fixture
def model(app: FastAPI) -> Iterator[Callable[[Handler], list[dict[str, Any]]]]:
    """Install a fake model. Returns the list of requests it will receive."""

    def install(handler: Handler) -> list[dict[str, Any]]:
        requests: list[dict[str, Any]] = []

        async def respond(request: httpx2.Request) -> httpx2.Response:
            requests.append(json.loads(request.content))
            result = handler(requests[-1])
            return result if isinstance(result, httpx2.Response) else await result

        client = AsyncAnthropic(
            api_key="fake",
            max_retries=0,
            http_client=DefaultAsyncHttpxClient(transport=httpx2.MockTransport(respond)),
        )
        app.state.assistant = Assistant(client, "claude-opus-5-6", timeout_s=2)
        return requests

    yield install
    app.state.assistant = None


@pytest.fixture
async def cast(api: Api) -> AsyncIterator[Cast]:
    yield await api.cast()


async def ask(api: Api, who: Actor, question: str = "where is my order?", **body: Any) -> dict[str, Any]:
    response = await api.client.post(
        "/api/support/ask", json={"question": question, **body}, headers=who.headers
    )
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def age(sql: asyncpg.Connection, order_id: str, minutes: int) -> None:
    """Move every time of the order into the past."""
    columns = "created_at paid_at accepted_at ready_at assigned_at picked_up_at delivered_at promised_at"
    moved = ", ".join(f"{c} = {c} - $2 * interval '1 minute'" for c in columns.split())
    await sql.execute(f"UPDATE orders SET {moved} WHERE id = $1", uuid.UUID(order_id), minutes)


async def test_no_key_uses_the_template(api: Api, cast: Cast, sql: asyncpg.Connection) -> None:
    order = await api.order(cast)
    reply = await ask(api, cast.customer)
    assert reply["answer"] == "Your order has been placed and is waiting for payment."
    assert (reply["source"], reply["status"], reply["eta_seconds"]) == ("template", "PLACED", None)

    await api.pay(order)
    await api.status(cast.restaurant, order["id"], "READY")
    await age(sql, order["id"], 60)
    reply = await ask(api, cast.customer, "why is it late?")
    assert (reply["status"], reply["delay_reason"]) == ("READY", "NO_RIDER_AVAILABLE")
    assert "late" in reply["answer"] and "free rider" in reply["answer"]


async def test_which_order(api: Api, cast: Cast, client: Any) -> None:
    empty = await client.post(
        "/api/support/ask", json={"question": "hi"}, headers=cast.other_customer.headers
    )
    assert (empty.status_code, error_code(empty)) == (404, "NOT_FOUND")
    first, second = await api.order(cast), await api.order(cast)
    assert (await ask(api, cast.customer))["order_id"] == second["id"]
    await api.status(cast.customer, second["id"], "CANCELLED")
    assert (await ask(api, cast.customer))["order_id"] == first["id"]  # still active
    assert (await ask(api, cast.customer, order_id=second["id"]))["status"] == "CANCELLED"
    await api.status(cast.customer, first["id"], "CANCELLED")
    assert (await ask(api, cast.customer))["order_id"] == second["id"]


async def test_access(api: Api, cast: Cast, client: Any) -> None:
    order = await api.order(cast)
    body = {"question": "where is it?", "order_id": order["id"]}
    for who in (cast.other_customer, cast.restaurant, cast.rider):
        response = await client.post("/api/support/ask", json=body, headers=who.headers)
        assert (response.status_code, error_code(response)) == (403, "FORBIDDEN")
    for bad in ({}, {"question": " "}, {"question": "x" * 501}, {"question": "a\x00b"}):
        response = await client.post("/api/support/ask", json=bad, headers=cast.customer.headers)
        assert (response.status_code, error_code(response)) == (400, "VALIDATION_ERROR")


async def test_model_answers_from_tool_results(api: Api, cast: Cast, model: Any) -> None:
    order = await api.order(cast)
    await api.pay(order)

    def honest(request: dict[str, Any]) -> httpx2.Response:
        found = tool_result(request)
        return say("Being cooked, bas thodi der!", found["status"]) if found else call("get_order_status")

    requests = model(honest)
    reply = await ask(api, cast.customer, "order kaha hai?")
    assert (reply["source"], reply["answer"]) == ("llm", "Being cooked, bas thodi der!")
    assert reply["status"] == "ACCEPTED"
    eta = round(reply["eta_seconds"] / 60)
    result = tool_result(requests[1])
    assert result == {"status": "ACCEPTED", "rider_assigned": False, "eta_minutes": pytest.approx(eta, abs=1)}
    # The model has no parameter with which it could ask for another order, and sees no IDs.
    assert [t["input_schema"]["properties"] for t in requests[0]["tools"]] == [{}, {}]
    for private in (order["id"], cast.customer.id, cast.restaurant.id):
        assert private not in json.dumps(requests)


async def slow(_: dict[str, Any]) -> httpx2.Response:
    await asyncio.sleep(10)
    raise AssertionError("not reached")


def after_tool(reply: httpx2.Response) -> Handler:
    return lambda request: reply if tool_result(request) else call("get_order_status")


@pytest.mark.parametrize(
    "handler",
    [
        pytest.param(after_tool(say("It has been delivered!", "DELIVERED")), id="wrong status"),
        pytest.param(lambda _: say("It is being cooked.", "ACCEPTED"), id="no tool call"),
        pytest.param(after_tool(say("", "ACCEPTED")), id="empty answer"),
        pytest.param(after_tool(message([], "refusal")), id="refusal"),
        pytest.param(after_tool(say("x", "ACCEPTED", "schema_enforcement_failed")), id="bad schema"),
        pytest.param(after_tool(message([{"type": "text", "text": '{"ans'}], "max_tokens")), id="cut off"),
        pytest.param(after_tool(message([{"type": "text", "text": "hello"}], "end_turn")), id="not JSON"),
        pytest.param(lambda _: call("get_order_status"), id="endless tool calls"),
        pytest.param(lambda _: httpx2.Response(529, json={"error": {"type": "overloaded"}}), id="overloaded"),
        pytest.param(lambda _: httpx2.Response(401, json={"error": {"type": "auth"}}), id="bad key"),
        pytest.param(slow, id="too slow"),
    ],
)
async def test_bad_model_falls_back(api: Api, cast: Cast, model: Any, handler: Handler) -> None:
    order = await api.order(cast)
    await api.pay(order)
    model(handler)
    reply = await ask(api, cast.customer)
    assert (reply["source"], reply["status"]) == ("template", "ACCEPTED")
    assert reply["answer"].startswith("The restaurant is preparing your order.")


async def test_status_change_while_the_model_thinks(api: Api, cast: Cast, model: Any) -> None:
    order = await api.order(cast)
    await api.pay(order)

    async def overtaken(request: dict[str, Any]) -> httpx2.Response:
        if not tool_result(request):
            return call("get_order_status")
        await api.status(cast.restaurant, order["id"], "READY")
        return say("Still being cooked.", "ACCEPTED")

    model(overtaken)
    reply = await ask(api, cast.customer)
    assert (reply["source"], reply["status"]) == ("template", "READY")


async def test_ops_delays(api: Api, cast: Cast, client: Any, sql: asyncpg.Connection) -> None:
    unpaid, cooking, waiting, on_time = [await api.order(cast) for _ in range(4)]
    for order in (cooking, waiting, on_time):
        await api.pay(order)
    await api.status(cast.restaurant, waiting["id"], "READY")
    for order in (unpaid, cooking, waiting):
        await age(sql, order["id"], 45)

    denied = await client.get("/api/ops/delays", headers=cast.customer.headers)
    assert (denied.status_code, error_code(denied)) == (403, "FORBIDDEN")
    admin = await api.admin()
    report = (await client.get("/api/ops/delays?limit=500", headers=admin.headers)).json()
    reasons = {o["order_id"]: o["reason"] for o in report["orders"]}
    assert reasons[unpaid["id"]] == "PAYMENT_PENDING"
    assert reasons[cooking["id"]] == "RESTAURANT_SLOW"
    assert reasons[waiting["id"]] == "NO_RIDER_AVAILABLE"
    assert on_time["id"] not in reasons
    assert sum(report["counts"].values()) == len(report["orders"])
    short = (await client.get("/api/ops/delays?limit=1", headers=admin.headers)).json()
    assert len(short["orders"]) == 1 and short["counts"] == report["counts"]
