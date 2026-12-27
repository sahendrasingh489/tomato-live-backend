"""The races from docs/specs/06-dispatch.md. No worker runs: tests start the jobs themselves."""

import asyncio
import random
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from app.modules.dispatch.service import Dispatcher
from tests.helpers import Actor, Api, Cast, error_code

KM = 1 / 111.195


@pytest.fixture
def dispatcher(app: FastAPI) -> Dispatcher:
    result: Dispatcher = app.state.dispatcher
    return result


@pytest.fixture(autouse=True)
async def promises_hold(sql: asyncpg.Connection) -> AsyncIterator[None]:
    """After every test, for every rider and order in the database."""
    yield
    wrong_load = await sql.fetch(
        """
        SELECT r.user_id, r.load,
          (SELECT count(*) FROM offers o WHERE o.rider_id = r.user_id AND o.status = 'PENDING') AS offers,
          (SELECT count(*) FROM orders o WHERE o.rider_id = r.user_id
             AND o.status IN ('READY', 'PICKED_UP')) AS orders
        FROM riders r
        """
    )
    # Rows made by hand in the constraint test do not count load, so look only at real ones.
    assert [r for r in wrong_load if r["load"] != r["offers"] + r["orders"] and r["load"] > 0] == []
    assert [r for r in wrong_load if r["load"] < r["orders"]] == []
    doubles = "SELECT order_id FROM offers WHERE status = 'ACCEPTED' GROUP BY 1 HAVING count(*) > 1"
    assert await sql.fetch(doubles) == []


async def load(sql: asyncpg.Connection, rider: Actor) -> int:
    value: int = await sql.fetchval("SELECT load FROM riders WHERE user_id = $1", uuid.UUID(rider.id))
    return value


async def make_overdue(sql: asyncpg.Connection, offer_id: str) -> None:
    await sql.execute("UPDATE offers SET expires_at = clock_timestamp() WHERE id = $1", uuid.UUID(offer_id))


async def place_riders(api: Api, cast: Cast, sql: asyncpg.Connection) -> None:
    """Rider n sits n km from the restaurant."""
    row = await sql.fetchrow("SELECT lat, lng FROM users WHERE id = $1", uuid.UUID(cast.restaurant.id))
    for km, rider in enumerate(cast.riders, 1):
        await api.ping(rider, row["lat"] + km * KM, row["lng"])


async def test_ready_only_queues_work(app: FastAPI, api: Api) -> None:
    cast = await api.cast()
    order = await api.ready(cast)
    assert await api.offers(cast.rider) == await api.offers(cast.other_rider) == []
    assert f"dispatch:{order['id']}" in await app.state.queue.take(1000)


async def test_queue_order_delay_and_duplicates(app: FastAPI) -> None:
    queue = app.state.queue
    await queue.take(1000)
    await queue.add("b:1", "a:2", "b:1")
    await queue.add("later:1", delay_s=0.3)
    await queue.add("a:2")
    assert await queue.take(10) == ["b:1", "a:2"]
    assert await queue.take(10) == []
    await asyncio.sleep(0.35)
    assert await queue.take(10) == ["later:1"]


async def test_nearest_free_rider_then_the_next(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast(riders=3, capacity=1)
    await place_riders(api, cast, sql)
    first, second, third = cast.riders
    orders = [await api.ready(cast) for _ in range(3)]
    for order in orders[:2]:
        assert await dispatcher.offer_order(uuid.UUID(order["id"]))
    (offer,) = await api.offers(first)
    assert offer["order_id"] == orders[0]["id"]
    assert offer["distance_m"] == pytest.approx(1000, abs=20)
    # The nearest rider is full, so the second order goes one further.
    assert [o["order_id"] for o in await api.offers(second)] == [orders[1]["id"]]

    await make_overdue(sql, offer["offer_id"])
    assert await api.offers(first) == []
    assert await dispatcher.expire_offer(uuid.UUID(offer["offer_id"]))
    assert await dispatcher.offer_order(uuid.UUID(orders[0]["id"]))
    assert [o["order_id"] for o in await api.offers(third)] == [orders[0]["id"]]


async def test_race_1_parallel_dispatch_makes_one_offer(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast(riders=10)
    order_id = uuid.UUID((await api.ready(cast))["id"])
    results = await asyncio.gather(*(dispatcher.offer_order(order_id) for _ in range(20)))
    assert results.count(True) == 1
    assert await sql.fetchval("SELECT count(*) FROM offers WHERE order_id = $1", order_id) == 1


async def test_race_2_capacity_is_never_exceeded(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast(riders=2, capacity=2)
    await api.ping(cast.other_rider, 0, 0)  # far away: only one rider in range
    orders = await asyncio.gather(*(api.ready(cast) for _ in range(50)))
    results = await asyncio.gather(*(dispatcher.offer_order(uuid.UUID(o["id"])) for o in orders))
    assert results.count(True) == 2
    assert len(await api.offers(cast.rider)) == await load(sql, cast.rider) == 2


async def one_offer(api: Api, dispatcher: Dispatcher, cast: Cast) -> tuple[dict[str, Any], Actor, str]:
    order = await api.ready(cast)
    assert await dispatcher.offer_order(uuid.UUID(order["id"]))
    for rider in cast.riders:
        for offer in await api.offers(rider):
            if offer["order_id"] == order["id"]:
                return order, rider, offer["offer_id"]
    raise AssertionError("no offer found")


async def test_race_3_repeated_accept(api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher) -> None:
    cast = await api.cast()
    order, rider, offer = await one_offer(api, dispatcher, cast)
    stranger = next(r for r in cast.riders if r.id != rider.id)
    stolen = await api.accept(stranger, offer)
    assert (stolen.status_code, error_code(stolen)) == (404, "NOT_FOUND")

    responses = await asyncio.gather(*(api.accept(rider, offer) for _ in range(20)))
    assert {r.status_code for r in responses} == {200}
    assert (await api.get(cast.customer, order["id"]))["rider_id"] == rider.id
    count = "SELECT count(*) FROM order_events WHERE order_id = $1 AND type = 'ASSIGNED'"
    assert await sql.fetchval(count, uuid.UUID(order["id"])) == 1
    assert await load(sql, rider) == 1


async def test_race_4_accept_against_expiry(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    """Deadlines from 'already over' to 'far enough away', so that both sides win sometimes."""
    wins = 0
    for n in range(20):
        cast = await api.cast(riders=2)
        order, rider, offer = await one_offer(api, dispatcher, cast)
        deadline = "UPDATE offers SET expires_at = clock_timestamp() + $2 * interval '1 ms' WHERE id = $1"
        await sql.execute(deadline, uuid.UUID(offer), n * 8)

        accepting = asyncio.create_task(api.accept(rider, offer))
        while not accepting.done():
            await dispatcher.expire_offer(uuid.UUID(offer))
        accepted = await accepting

        assigned = (await api.get(cast.customer, order["id"]))["rider_id"]
        if accepted.status_code == 200:
            wins += 1
            assert (assigned, await load(sql, rider)) == (rider.id, 1)
        else:
            assert error_code(accepted) == "OFFER_EXPIRED"
            assert (assigned, await load(sql, rider)) == (None, 0)
    assert 0 < wins < 20, "the race was not exercised in both directions"


async def test_race_5_accept_against_cancel(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    for _ in range(15):
        cast = await api.cast(riders=2)
        order, rider, offer = await one_offer(api, dispatcher, cast)
        accepted, cancelled = await asyncio.gather(
            api.accept(rider, offer), api.status(cast.restaurant, order["id"], "CANCELLED")
        )
        assert cancelled.status_code == 200
        assert accepted.status_code == 200 or error_code(accepted) == "OFFER_REVOKED"
        assert (await api.get(cast.customer, order["id"]))["status"] == "CANCELLED"
        assert await load(sql, rider) == 0


async def test_race_6_late_accept_without_the_expiry_job(
    app: FastAPI, api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast(riders=2)
    order, slow, offer = await one_offer(api, dispatcher, cast)
    await make_overdue(sql, offer)
    await app.state.queue.take(1000)
    late = await api.accept(slow, offer)
    assert (late.status_code, error_code(late)) == (409, "OFFER_EXPIRED")
    assert await load(sql, slow) == 0
    assert f"dispatch:{order['id']}" in await app.state.queue.take(1000)

    assert await dispatcher.offer_order(uuid.UUID(order["id"]))
    other = next(r for r in cast.riders if r.id != slow.id)
    (new_offer,) = await api.offers(other)
    again = await api.accept(slow, offer)
    assert (again.status_code, error_code(again)) == (409, "OFFER_EXPIRED")
    assert (await api.accept(other, new_offer["offer_id"])).status_code == 200


async def test_delivery_flow_frees_the_slot(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast()
    order, rider, offer = await one_offer(api, dispatcher, cast)
    early = await api.status(rider, order["id"], "PICKED_UP")
    assert early.status_code == 403  # offered is not assigned
    assert (await api.accept(rider, offer)).json()["order"]["status"] == "READY"
    skipped = await api.status(rider, order["id"], "DELIVERED")
    assert (skipped.status_code, error_code(skipped)) == (409, "ILLEGAL_TRANSITION")
    for status, expected in (("PICKED_UP", 1), ("DELIVERED", 0), ("DELIVERED", 0)):
        assert (await api.status(rider, order["id"], status)).status_code == 200
        assert await load(sql, rider) == expected


async def test_reconciler_finds_lost_work(
    app: FastAPI, api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast()
    waiting = await api.ready(cast)
    _, _, overdue = await one_offer(api, dispatcher, cast)
    _, _, healthy = await one_offer(api, dispatcher, cast)
    await make_overdue(sql, overdue)
    await app.state.redis.delete("queue:dispatch")  # every job and timer is gone

    await dispatcher.reconcile()
    jobs = await app.state.queue.take(1000)
    assert f"dispatch:{waiting['id']}" in jobs
    assert f"expire:{overdue}" in jobs
    assert f"expire:{healthy}" not in jobs


async def test_batching_prefers_the_rider_already_going_there(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    """Rider 3 collects the first order. The second goes to rider 3 only if the drops are close."""
    for km_apart, batched in ((1.0, True), (2.0, False)):
        cast = await api.cast(riders=3)
        near, far = cast.riders[0], cast.riders[2]
        await place_riders(api, cast, sql)
        row = await sql.fetchrow("SELECT lat, lng FROM users WHERE id = $1", uuid.UUID(cast.restaurant.id))
        first = await api.ready(cast)
        await api.ping(far, row["lat"], row["lng"])  # nearest for now
        assert await dispatcher.offer_order(uuid.UUID(first["id"]))
        (offer,) = await api.offers(far)
        assert (await api.accept(far, offer["offer_id"])).status_code == 200
        await api.ping(far, row["lat"] + 3 * KM, row["lng"])

        cast.near["lat"] += km_apart * KM  # where the next order is delivered
        second = await api.ready(cast)
        assert await dispatcher.offer_order(uuid.UUID(second["id"]))
        winner = far if batched else near
        (offer,) = await api.offers(winner)
        assert offer["order_id"] == second["id"]

        if batched:
            alone = (await api.get(cast.customer, first["id"]))["eta_seconds"]
            assert (await api.accept(far, offer["offer_id"])).status_code == 200
            assert (await api.get(cast.customer, first["id"]))["eta_seconds"] == alone
            # The rider passes the first customer, then drives 1 km (252 s) to the second.
            later = (await api.get(cast.customer, second["id"]))["eta_seconds"]
            assert later == pytest.approx(alone + 252, abs=3)
            # Once collected, this rider is no longer coming back: the nearest wins again.
            for order in (first, second):
                await api.status(far, order["id"], "PICKED_UP")
            await api.status(far, first["id"], "DELIVERED")
            third = await api.ready(cast)
            assert await dispatcher.offer_order(uuid.UUID(third["id"]))
            assert [o["order_id"] for o in await api.offers(near)] == [third["id"]]


async def test_batching_can_be_turned_off(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dispatcher.settings, "batching_enabled", False)
    cast = await api.cast(riders=2)
    _, rider, offer = await one_offer(api, dispatcher, cast)
    await api.accept(rider, offer)
    row = await sql.fetchrow("SELECT lat, lng FROM users WHERE id = $1", uuid.UUID(cast.restaurant.id))
    other = next(r for r in cast.riders if r.id != rider.id)
    await api.ping(rider, row["lat"] + 3 * KM, row["lng"])
    await api.ping(other, row["lat"] + KM, row["lng"])
    second = await api.ready(cast)
    assert await dispatcher.offer_order(uuid.UUID(second["id"]))
    assert [o["order_id"] for o in await api.offers(other)] == [second["id"]]


async def test_surge_serves_the_longest_wait_first(
    app: FastAPI, api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    cast = await api.cast(riders=2, capacity=1)
    await api.ping(cast.other_rider, 0, 0)  # one free slot for three orders
    oldest, middle, newest = [uuid.UUID((await api.ready(cast))["id"]) for _ in range(3)]
    await app.state.queue.take(1000)
    assert not await dispatcher.offer_order(newest)
    assert not await dispatcher.offer_order(middle)
    assert await app.state.queue.take(1000) == [f"dispatch:{oldest}"]
    assert await dispatcher.offer_order(oldest)

    # The rider ignored the oldest order. It may not hold up the others while it cools down.
    (offer,) = await api.offers(cast.rider)
    await make_overdue(sql, offer["offer_id"])
    assert await dispatcher.expire_offer(uuid.UUID(offer["offer_id"]))
    assert not await dispatcher.offer_order(oldest)
    assert not await dispatcher.offer_order(newest)
    assert await dispatcher.offer_order(middle)


async def test_surge_ignores_orders_this_rider_cannot_reach(
    api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    """An older order 13 km from the only rider must not leave that rider idle."""
    cast = await api.cast(riders=2, capacity=1)
    await api.ping(cast.other_rider, 0, 0)
    unreachable, order = await api.ready(cast), await api.ready(cast)
    row = await sql.fetchrow("SELECT lat, lng FROM users WHERE id = $1", uuid.UUID(cast.restaurant.id))
    await api.ping(cast.rider, row["lat"] + 8 * KM, row["lng"])
    move = "UPDATE orders SET pickup_lat = pickup_lat - $2 WHERE id = $1"
    await sql.execute(move, uuid.UUID(unreachable["id"]), 5 * KM)
    assert await dispatcher.offer_order(uuid.UUID(order["id"]))


async def test_without_surge_each_job_serves_its_own_order(api: Api, dispatcher: Dispatcher) -> None:
    cast = await api.cast(riders=2, capacity=1)
    older, newer = await api.ready(cast), await api.ready(cast)
    assert await dispatcher.offer_order(uuid.UUID(newer["id"]))
    offered = [o["order_id"] for r in cast.riders for o in await api.offers(r)]
    assert offered == [newer["id"]] != [older["id"]]


async def test_reconciler_skips_orders_without_riders(app: FastAPI, api: Api, dispatcher: Dispatcher) -> None:
    """Orders nobody can take must not cost work every two seconds, but must come back."""
    cast = await api.cast(riders=2)
    for rider in cast.riders:
        await api.ping(rider, 0, 0)
    job = f"dispatch:{(await api.ready(cast))['id']}"
    await app.state.queue.take(1000)
    await dispatcher.reconcile()
    assert job not in await app.state.queue.take(1000)
    await api.ping(cast.rider, cast.near["lat"], cast.near["lng"])
    await dispatcher.reconcile()
    assert job in await app.state.queue.take(1000)


async def test_one_process_reconciles_per_interval(
    dispatcher: Dispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = 0

    async def count() -> None:
        nonlocal runs
        runs += 1

    monkeypatch.setattr(dispatcher, "reconcile", count)
    monkeypatch.setattr(dispatcher.settings, "reconcile_interval_seconds", 0.5)
    await asyncio.gather(*(dispatcher.reconcile_in_turn() for _ in range(8)))
    assert runs == 1
    await asyncio.sleep(0.5)
    await dispatcher.reconcile_in_turn()
    assert runs == 2


async def test_race_7_everything_at_once(
    app: FastAPI, api: Api, sql: asyncpg.Connection, dispatcher: Dispatcher
) -> None:
    """60 orders, 15 riders, random behaviour, jobs run by many workers in parallel."""
    cast = await api.cast(riders=15)
    orders = await asyncio.gather(*(api.ready(cast) for _ in range(60)))
    mine = {o["id"] for o in orders}
    delivered: set[str] = set()
    random.seed(7)

    async def ride(rider: Actor) -> None:
        while len(delivered) < len(orders):
            for offer in await api.offers(rider):
                if random.random() < 0.25:
                    await make_overdue_with_new_connection(offer["offer_id"])
                if (await api.accept(rider, offer["offer_id"])).status_code != 200:
                    continue
                assert await load_now(rider) <= 2
                for status in ("PICKED_UP", "DELIVERED"):
                    response = await api.status(rider, offer["order_id"], status)
                    assert response.status_code == 200, response.text
                delivered.add(offer["order_id"])
            await asyncio.sleep(0.02)

    pool = await asyncpg.create_pool(dispatcher.settings.database_url, min_size=1, max_size=5)

    async def make_overdue_with_new_connection(offer_id: str) -> None:
        async with pool.acquire() as conn:
            await make_overdue(conn, offer_id)

    async def load_now(rider: Actor) -> int:
        async with pool.acquire() as conn:
            return await load(conn, rider)

    async def work() -> None:
        while len(delivered) < len(orders):
            for job in await app.state.queue.take(5):
                if job == "reconcile:all" or job.split(":")[1] in mine or job.startswith("expire"):
                    await dispatcher.run_job(job)
            await dispatcher.reconcile()
            await asyncio.sleep(0.05)

    # No cooldown, so an order can come back to a rider who ignored it.
    dispatcher.settings.reoffer_cooldown_seconds = 0
    try:
        async with asyncio.timeout(60):
            await asyncio.gather(*(ride(r) for r in cast.riders), *(work() for _ in range(6)))
    finally:
        dispatcher.settings.reoffer_cooldown_seconds = 30
        await pool.close()
    assert delivered == mine
