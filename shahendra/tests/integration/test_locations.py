import asyncio
import uuid

import httpx
from fastapi import FastAPI
from sqlalchemy import event

from app.modules.locations.service import nearest_riders, now_ms, positions, sweep_offline
from app.redis.keys import RIDERS_GEO, RIDERS_SEEN
from app.shared.types import Point
from tests.helpers import Api, error_code

KM = 1 / 111.195


async def nearby(app: FastAPI, near: dict[str, float], radius: float = 10_000) -> list[str]:
    found = await nearest_riders(app.state.redis, Point(**near), radius, 60)
    return [str(r.id) for r in found]


async def test_ping_makes_no_database_query(app: FastAPI, api: Api) -> None:
    cast = await api.cast()
    queries: list[str] = []

    def record(conn: object, cursor: object, statement: str, *_: object) -> None:
        queries.append(statement)

    engine = app.state.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert (await api.ping(cast.rider, 10, 20)).json() == {"ok": True}
        assert queries == []
        await api.get(cast.customer, (await api.order(cast))["id"])
        assert queries, "the recorder itself must work"
    finally:
        event.remove(engine, "before_cursor_execute", record)
    found = await positions(app.state.redis, [uuid.UUID(cast.rider.id)])
    point = found[uuid.UUID(cast.rider.id)].point
    assert (round(point.lat, 3), round(point.lng, 3)) == (10, 20)


async def test_only_your_own_location(api: Api) -> None:
    cast = await api.cast()
    url = f"/api/riders/{cast.other_rider.id}/location"
    for actor in (cast.rider, cast.customer):
        response = await api.client.post(url, json={"lat": 1, "lng": 1}, headers=actor.headers)
        assert (response.status_code, error_code(response)) == (403, "FORBIDDEN")
    bad = await api.ping(cast.rider, 95, 1)
    assert (bad.status_code, error_code(bad)) == (400, "VALIDATION_ERROR")
    raw = b'{"lat": NaN, "lng": 1}'
    headers = cast.rider.headers | {"Content-Type": "application/json"}
    nan = await api.client.post(f"/api/riders/{cast.rider.id}/location", content=raw, headers=headers)
    assert nan.status_code == 400


async def test_nearest_first_within_radius(app: FastAPI, api: Api) -> None:
    cast = await api.cast(riders=4)
    near = {"lat": 5.0, "lng": 120.0}  # latitude and longitude too different to be swapped unnoticed
    far, close, middle, outside = cast.riders
    for rider, km in ((far, 9), (close, 1), (middle, 4), (outside, 11)):
        await api.ping(rider, 5 + km * KM, 120)
    assert await nearby(app, near) == [close.id, middle.id, far.id]


async def test_silent_riders_go_offline_and_return(app: FastAPI, api: Api) -> None:
    cast = await api.cast()
    redis = app.state.redis
    rider = cast.rider.id
    await redis.zadd(RIDERS_SEEN, {rider: now_ms() - 61_000})
    assert rider not in await nearby(app, cast.near)  # even before any sweep
    assert cast.other_rider.id in await nearby(app, cast.near)

    assert await sweep_offline(redis, 60) >= 1
    assert await redis.zscore(RIDERS_GEO, rider) is None
    assert await redis.zscore(RIDERS_GEO, cast.other_rider.id) is not None

    await api.ping(cast.rider, **cast.near)
    assert rider in await nearby(app, cast.near)


async def test_ping_during_sweep_is_kept(app: FastAPI, api: Api) -> None:
    cast = await api.cast(riders=30)
    redis = app.state.redis
    await redis.zadd(RIDERS_SEEN, {r.id: now_ms() - 61_000 for r in cast.riders})
    pings = [api.ping(r, **cast.near) for r in cast.riders]
    sweeps = [sweep_offline(redis, 60) for _ in range(10)]
    await asyncio.gather(*(c for pair in zip(pings, sweeps * 3, strict=True) for c in pair[:1]), *sweeps)
    assert set(await nearby(app, cast.near)) == {r.id for r in cast.riders}


async def test_offers_need_the_right_rider(client: httpx.AsyncClient, api: Api) -> None:
    cast = await api.cast()
    url = f"/api/riders/{cast.other_rider.id}/offers"
    assert (await client.get(url, headers=cast.rider.headers)).status_code == 403
    assert (await client.get(url)).status_code == 401
