"""The whole system running: real server, worker, timers and streams."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select

from app.db.models import Offer
from tests.helpers import Actor, Api, Cast, error_code

Event = tuple[str, dict[str, Any]]


class Stream:
    def __init__(self) -> None:
        self.events: asyncio.Queue[Event | None] = asyncio.Queue()
        self.heartbeats = 0

    async def next(self, name: str, within: float = 5) -> dict[str, Any]:
        """The next event, which must have this name."""
        event = await asyncio.wait_for(self.events.get(), within)
        assert event is not None, f"stream ended, wanted {name}"
        assert event[0] == name, event
        return event[1]

    async def ended(self) -> bool:
        return await asyncio.wait_for(self.events.get(), 5) is None


@asynccontextmanager
async def track(api: Api, who: Actor, order_id: str) -> AsyncIterator[Stream]:
    stream = Stream()

    async def read() -> None:
        url = f"/api/orders/{order_id}/track"
        async with api.client.stream("GET", url, params={"token": who.token}, timeout=30) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            name = ""
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    stream.events.put_nowait((name, json.loads(line[6:])))
                elif line.startswith(":"):
                    stream.heartbeats += 1
        stream.events.put_nowait(None)

    task = asyncio.create_task(read())
    try:
        yield stream
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def wait_for_offer(api: Api, cast: Cast, order_id: str, within: float = 6) -> tuple[Actor, str]:
    async with asyncio.timeout(within):
        while True:
            for rider in cast.riders:
                for offer in await api.offers(rider):
                    if offer["order_id"] == order_id:
                        return rider, offer["offer_id"]
            await asyncio.sleep(0.05)


async def test_customer_follows_a_whole_delivery(live: Api) -> None:
    cast = await live.cast()
    order = await live.order(cast)
    async with track(live, cast.customer, order["id"]) as stream:
        snapshot = await stream.next("snapshot")
        assert (snapshot["status"], snapshot["eta_seconds"], snapshot["rider"]) == ("PLACED", None, None)

        await live.pay(order)
        assert (await stream.next("status"))["status"] == "ACCEPTED"
        await live.status(cast.restaurant, order["id"], "READY")
        assert (await stream.next("status"))["status"] == "READY"

        rider, offer = await wait_for_offer(live, cast, order["id"])
        await live.ping(rider, **cast.near)  # before assignment: must not reach the customer
        assert (await live.accept(rider, offer)).status_code == 200
        assigned = await stream.next("status")
        assert (assigned["status"], assigned["rider_id"]) == ("READY", rider.id)
        assert assigned["rider"]["id"] == rider.id

        await live.status(rider, order["id"], "PICKED_UP")
        assert (await stream.next("status"))["status"] == "PICKED_UP"
        etas = []
        for step in (0.05, 0.03, 0.01):  # the customer is at cast.near
            await live.ping(rider, cast.near["lat"] + step, cast.near["lng"])
            location = await stream.next("location", within=1)
            assert abs(location["lat"] - cast.near["lat"] - step) < 1e-6
            etas.append(location["eta_seconds"])
        assert etas == sorted(etas, reverse=True)
        assert etas[0] > etas[-1] > 0

        await live.status(rider, order["id"], "DELIVERED")
        final = await stream.next("status")
        assert (final["status"], final["eta_seconds"], final["rider"]) == ("DELIVERED", 0, None)
        assert await stream.ended()

    # Connecting after the end gives the final state and closes.
    async with track(live, cast.customer, order["id"]) as stream:
        assert (await stream.next("snapshot"))["status"] == "DELIVERED"
        assert await stream.ended()


async def test_stream_repairs_a_lost_event(live: Api, live_app: FastAPI, monkeypatch: Any) -> None:
    cast = await live.cast()
    order = await live.order(cast)
    async with track(live, cast.customer, order["id"]) as stream:
        await stream.next("snapshot")

        async def lost(*_: object) -> int:
            return 0

        monkeypatch.setattr(live_app.state.redis, "publish", lost)
        await live.pay(order)
        assert (await stream.next("status"))["status"] == "ACCEPTED"
        assert stream.heartbeats >= 1


async def test_stream_access(live: Api) -> None:
    cast = await live.cast()
    order = await live.order(cast)
    url = f"/api/orders/{order['id']}/track"
    denied = await live.client.get(url, headers=cast.other_customer.headers)
    assert (denied.status_code, error_code(denied)) == (403, "FORBIDDEN")
    anonymous = await live.client.get(url)
    assert (anonymous.status_code, error_code(anonymous)) == (401, "UNAUTHENTICATED")
    missing = await live.client.get(f"/api/orders/{uuid.uuid4()}/track", headers=cast.customer.headers)
    assert missing.status_code == 404


async def test_disconnects_leave_nothing_behind(live: Api, live_app: FastAPI) -> None:
    cast = await live.cast()
    order = await live.order(cast)

    async def visit() -> None:
        async with track(live, cast.customer, order["id"]) as stream:
            await stream.next("snapshot", within=20)

    for _ in range(4):
        await asyncio.gather(*(visit() for _ in range(50)))
    async with asyncio.timeout(5):
        while live_app.state.hub.listeners:  # noqa: ASYNC110
            await asyncio.sleep(0.05)


async def test_ignored_offer_moves_to_the_next_rider(live: Api) -> None:
    cast = await live.cast(riders=2)
    order = await live.ready(cast)
    first, offer = await wait_for_offer(live, cast, order["id"], within=3)
    async with asyncio.timeout(5):
        while True:
            second, _ = await wait_for_offer(live, cast, order["id"])
            if second.id != first.id:
                break
            await asyncio.sleep(0.05)
    late = await live.accept(first, offer)
    assert (late.status_code, error_code(late)) == (409, "OFFER_EXPIRED")


async def test_waiting_order_gets_the_freed_rider(live: Api) -> None:
    cast = await live.cast(riders=2, capacity=1)
    await live.ping(cast.other_rider, 0, 0)
    cast.riders = [cast.rider]
    first, second = await live.ready(cast), await live.ready(cast)
    rider, offer = await wait_for_offer(live, cast, first["id"])
    await live.accept(rider, offer)
    await asyncio.sleep(0.7)
    assert await live.offers(rider) == []
    for status in ("PICKED_UP", "DELIVERED"):
        await live.status(rider, first["id"], status)
    await wait_for_offer(live, cast, second["id"], within=2)


async def test_race_8_worker_dies_and_returns(live: Api, live_app: FastAPI, monkeypatch: Any) -> None:
    """Jobs taken by a dying worker vanish from Redis. Every order must still be offered."""
    dispatcher = live_app.state.dispatcher
    cast = await live.cast(riders=20)
    broken = True
    real = dispatcher.run_job

    async def dying(job: str) -> None:
        if broken:
            raise asyncio.CancelledError  # the job is already gone from the queue
        await real(job)

    monkeypatch.setattr(dispatcher, "run_job", dying)
    orders = {uuid.UUID((await live.ready(cast))["id"]) for _ in range(15)}

    async def offered() -> set[uuid.UUID]:
        # Read the table: offers here last one second, too short to poll 20 riders for.
        async with live_app.state.sessionmaker() as db:
            return set(await db.scalars(select(Offer.order_id).where(Offer.order_id.in_(orders))))

    await asyncio.sleep(1)
    assert await offered() == set()
    broken = False
    async with asyncio.timeout(10):
        while await offered() != orders:  # noqa: ASYNC110
            await asyncio.sleep(0.1)
