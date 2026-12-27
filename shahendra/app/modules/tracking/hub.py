import asyncio
import logging
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from redis.asyncio import Redis

from app.redis.keys import CHANNEL_PATTERN

log = logging.getLogger("app.tracking")


class Subscription:
    def __init__(self, hub: "Hub") -> None:
        self._hub = hub
        self.channels: set[str] = set()
        self.messages: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=100)

    def add(self, channel: str) -> None:
        self.channels.add(channel)
        self._hub.listeners[channel].add(self)

    def remove(self, channel: str) -> None:
        self.channels.discard(channel)
        listeners = self._hub.listeners.get(channel)
        if listeners is not None:
            listeners.discard(self)
            if not listeners:
                del self._hub.listeners[channel]


class Hub:
    """One Redis subscription per process, shared by every open stream.

    It listens to all channels and routes in memory. That costs a few hundred small messages a
    second at most, and a new stream needs no Redis call before it can receive events.
    """

    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self.listeners: defaultdict[str, set[Subscription]] = defaultdict(set)
        self.ready = asyncio.Event()

    @contextmanager
    def subscribe(self) -> Iterator[Subscription]:
        subscription = Subscription(self)
        try:
            yield subscription
        finally:
            for channel in list(subscription.channels):
                subscription.remove(channel)

    async def run(self) -> None:
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.psubscribe(CHANNEL_PATTERN)
                    async for message in pubsub.listen():
                        if message["type"] == "psubscribe":
                            self.ready.set()
                        elif message["type"] == "pmessage":
                            self._deliver(message["channel"], message["data"])
            except Exception:
                log.exception("event listener lost its connection, retrying")
            await asyncio.sleep(1)

    def _deliver(self, channel: str, data: str) -> None:
        for subscription in self.listeners.get(channel, ()):
            # A very slow client loses messages here and catches up at the next heartbeat.
            with suppress(asyncio.QueueFull):
                subscription.messages.put_nowait((channel, data))
