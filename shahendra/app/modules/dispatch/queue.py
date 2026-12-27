"""A small job queue on a Redis sorted set: member = job, score = when it is due.

It may lose a job if a worker dies while holding it. That is fine: the reconciler finds
unfinished work in Postgres. See docs/specs/06-dispatch.md.
"""

from typing import Annotated, Any

from fastapi import Depends, Request
from redis.asyncio import Redis

from app.redis.keys import DISPATCH_QUEUE

# Redis supplies the clock, so all processes agree on when a job is due.
_NOW = "local t = redis.call('TIME'); local now = t[1] * 1000 + t[2] / 1000\n"

# NX: a job that is already waiting is not added again. The tiny offset keeps the given order.
_ADD = (
    _NOW
    + """
for i = 2, #ARGV do
  redis.call('ZADD', KEYS[1], 'NX', string.format('%.3f', now + ARGV[1] + i * 0.001), ARGV[i])
end
"""
)

_TAKE = (
    _NOW
    + """
local jobs = redis.call('ZRANGE', KEYS[1], '-inf', string.format('%.3f', now), 'BYSCORE', 'LIMIT', 0, ARGV[1])
if #jobs > 0 then redis.call('ZREM', KEYS[1], unpack(jobs)) end
return jobs
"""
)

RECONCILE = "reconcile:all"


class JobQueue:
    def __init__(self, redis: Redis) -> None:
        self._redis: Any = redis

    async def add(self, *jobs: str, delay_s: float = 0) -> None:
        if jobs:
            await self._redis.eval(_ADD, 1, DISPATCH_QUEUE, int(delay_s * 1000), *jobs)

    async def take(self, limit: int) -> list[str]:
        jobs: list[str] = await self._redis.eval(_TAKE, 1, DISPATCH_QUEUE, limit)
        return jobs


async def get_queue(request: Request) -> JobQueue:
    queue: JobQueue = request.app.state.queue
    return queue


QueueDep = Annotated[JobQueue, Depends(get_queue)]
