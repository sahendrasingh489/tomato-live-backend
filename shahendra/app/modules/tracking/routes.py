import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials

from app.db.models import Order, OrderStatus
from app.modules.auth.security import Principal, bearer, decode_token
from app.modules.locations.service import RiderPosition, positions
from app.modules.orders.presenter import ON_THE_WAY
from app.modules.orders.service import earlier_drops, get_order
from app.modules.tracking.eta import eta_seconds
from app.modules.tracking.hub import Hub
from app.redis.keys import order_channel, rider_channel
from app.shared.errors import AppError, error_docs
from app.shared.types import Point

router = APIRouter(prefix="/api/orders", tags=["tracking"])

FINAL = (OrderStatus.DELIVERED, OrderStatus.CANCELLED)


async def stream_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    token: Annotated[
        str | None, Query(description="For browser EventSource, which cannot send headers")
    ] = None,
) -> Principal:
    raw = credentials.credentials if credentials else token
    if not raw:
        raise AppError("UNAUTHENTICATED", "Missing bearer token")
    return decode_token(raw, request.app.state.settings.jwt_secret)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat()


class OrderStream:
    """Events for one connected client. Every status it sends was read from Postgres."""

    def __init__(self, request: Request, user: Principal, order: Order) -> None:
        self.state = request.app.state
        self.user = user
        self.order = order
        self.position: RiderPosition | None = None
        self.stops: list[Point] = []

    async def _reload(self) -> bool:
        """Re-read the order. True if the status or rider changed."""
        before = (self.order.status, self.order.rider_id)
        async with self.state.sessionmaker() as db:
            self.order = await get_order(db, self.user, self.order.id)
            self.stops = (await earlier_drops(db, [self.order])).get(self.order.id, [])
        return before != (self.order.status, self.order.rider_id)

    @property
    def _live_rider(self) -> uuid.UUID | None:
        """A rider's position is shared only between assignment and delivery."""
        return self.order.rider_id if self.order.status in ON_THE_WAY else None

    async def _load_position(self) -> None:
        rider = self._live_rider
        self.position = (await positions(self.state.redis, [rider])).get(rider) if rider else None

    def _eta(self) -> dict[str, Any]:
        now = datetime.now(UTC)
        seconds = eta_seconds(self.order, self.position.point if self.position else None, now, self.stops)
        at = None if seconds is None else (now + timedelta(seconds=seconds)).isoformat()
        return {"eta_seconds": seconds, "eta_at": at}

    def _status(self, event: str) -> str:
        rider = None
        if self._live_rider and self.position:
            point = self.position.point
            rider = {
                "id": self._live_rider,
                "lat": point.lat,
                "lng": point.lng,
                "seen_at": _iso(self.position.seen_ms),
            }
        return _sse(
            event,
            {
                "order_id": self.order.id,
                "status": self.order.status.value,
                "rider_id": self.order.rider_id,
                "rider": rider,
                **self._eta(),
                "at": datetime.now(UTC).isoformat(),
            },
        )

    def _location(self, raw: str) -> str:
        data = json.loads(raw)
        self.position = RiderPosition(Point(lat=data["lat"], lng=data["lng"]), data["seen_ms"])
        return _sse(
            "location",
            {
                "order_id": self.order.id,
                "lat": data["lat"],
                "lng": data["lng"],
                **self._eta(),
                "at": _iso(data["seen_ms"]),
            },
        )

    async def events(self) -> AsyncIterator[str]:
        hub: Hub = self.state.hub
        heartbeat = self.state.settings.heartbeat_seconds
        with hub.subscribe() as subscription:
            # Listen first, then read. The other way round could miss a change in between.
            order_events = order_channel(self.order.id)
            subscription.add(order_events)
            rider_events: str | None = None

            def follow_rider() -> None:
                nonlocal rider_events
                wanted = rider_channel(self._live_rider) if self._live_rider else None
                if wanted != rider_events:
                    if rider_events:
                        subscription.remove(rider_events)
                    if wanted:
                        subscription.add(wanted)
                    rider_events = wanted

            await self._reload()
            follow_rider()
            await self._load_position()
            yield "retry: 2000\n\n"
            yield self._status("snapshot")

            next_beat = time.monotonic() + heartbeat
            while self.order.status not in FINAL:
                try:
                    async with asyncio.timeout(max(0, next_beat - time.monotonic())):
                        channel, data = await subscription.messages.get()
                except TimeoutError:
                    channel, data = "", ""

                if channel and channel == rider_events:
                    yield self._location(data)
                    continue
                if channel and channel != order_events:
                    continue  # left over from a rider we no longer follow
                if not channel:
                    next_beat = time.monotonic() + heartbeat
                    yield ": heartbeat\n\n"
                if await self._reload():
                    follow_rider()
                    await self._load_position()
                    yield self._status("status")


@router.get(
    "/{order_id}/track",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Events: snapshot, status, location",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
        **error_docs(401, 403, 404),
    },
)
async def track_order(
    order_id: uuid.UUID, request: Request, user: Annotated[Principal, Depends(stream_user)]
) -> StreamingResponse:
    """Live status, rider location and ETA as server-sent events. Ends on delivery or cancellation."""
    async with request.app.state.sessionmaker() as db:
        order = await get_order(db, user, order_id)
    return StreamingResponse(
        OrderStream(request, user, order).events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
