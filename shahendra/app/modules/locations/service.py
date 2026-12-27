"""Latest rider positions. Redis only: a ping never touches Postgres."""

import json
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis

from app.redis.keys import RIDERS_GEO, RIDERS_SEEN, rider_channel
from app.shared.types import Point

# One atomic step, so a ping that arrives during the sweep cannot be thrown away.
_SWEEP = """
local gone = redis.call('ZRANGE', KEYS[2], '-inf', ARGV[1], 'BYSCORE', 'LIMIT', 0, 1000)
if #gone > 0 then
  redis.call('ZREM', KEYS[1], unpack(gone))
  redis.call('ZREM', KEYS[2], unpack(gone))
end
return #gone
"""


@dataclass(frozen=True)
class NearbyRider:
    id: uuid.UUID
    distance_m: float


@dataclass(frozen=True)
class RiderPosition:
    point: Point
    seen_ms: int


def now_ms() -> int:
    return int(time.time() * 1000)


async def record_pings(redis: Redis, pings: Iterable[tuple[uuid.UUID, Point]]) -> None:
    at = now_ms()
    async with redis.pipeline(transaction=True) as pipe:
        for rider_id, point in pings:
            pipe.geoadd(RIDERS_GEO, (point.lng, point.lat, str(rider_id)))  # Redis takes longitude first
            pipe.zadd(RIDERS_SEEN, {str(rider_id): at})
            pipe.publish(
                rider_channel(rider_id), json.dumps({"lat": point.lat, "lng": point.lng, "seen_ms": at})
            )
        await pipe.execute()


async def nearest_riders(
    redis: Redis, center: Point, radius_m: float, offline_after_s: float, limit: int = 1000
) -> list[NearbyRider]:
    """Online riders in the radius, closest first."""
    client: Any = redis
    found = await client.geosearch(
        RIDERS_GEO,
        longitude=center.lng,
        latitude=center.lat,
        radius=radius_m,
        unit="m",
        sort="ASC",
        count=limit,
        withdist=True,
    )
    if not found:
        return []
    seen = await client.zmscore(RIDERS_SEEN, [member for member, _ in found])
    # The sweep runs only every few seconds, so check the age here as well.
    cutoff = now_ms() - offline_after_s * 1000
    return [
        NearbyRider(uuid.UUID(member), float(distance))
        for (member, distance), at in zip(found, seen, strict=True)
        if at is not None and float(at) > cutoff
    ]


async def any_rider_near(redis: Redis, centers: Sequence[Point], radius_m: float) -> list[bool]:
    """For each point, whether a rider is in range. One round trip, however many points.

    May count riders who went silent since the last sweep, so use it only to skip hopeless work.
    """
    if not centers:
        return []
    client: Any = redis
    async with client.pipeline(transaction=False) as pipe:
        for center in centers:
            pipe.geosearch(
                RIDERS_GEO,
                longitude=center.lng,
                latitude=center.lat,
                radius=radius_m,
                unit="m",
                count=1,
                any=True,
            )
        return [bool(found) for found in await pipe.execute()]


async def positions(redis: Redis, rider_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, RiderPosition]:
    ids = list(rider_ids)
    if not ids:
        return {}
    client: Any = redis
    members = [str(i) for i in ids]
    async with client.pipeline(transaction=False) as pipe:
        pipe.geopos(RIDERS_GEO, *members)
        pipe.zmscore(RIDERS_SEEN, members)
        points, seen = await pipe.execute()
    return {
        rider_id: RiderPosition(Point(lat=float(p[1]), lng=float(p[0])), int(float(at)))
        for rider_id, p, at in zip(ids, points, seen, strict=True)
        if p is not None and at is not None
    }


async def sweep_offline(redis: Redis, offline_after_s: float) -> int:
    client: Any = redis
    cutoff = now_ms() - int(offline_after_s * 1000)
    return int(await client.eval(_SWEEP, 2, RIDERS_GEO, RIDERS_SEEN, cutoff))
