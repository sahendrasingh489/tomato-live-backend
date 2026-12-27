"""Facts about an order, read from our own data. Both the template and the model use only these."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order, OrderStatus
from app.modules.dispatch.service import expired_offer_counts
from app.modules.locations.service import now_ms, positions
from app.modules.orders.presenter import ON_THE_WAY, present_many
from app.modules.support.delays import DelayReason, classify, seconds_late


@dataclass(frozen=True)
class Facts:
    order_id: uuid.UUID
    status: OrderStatus
    rider_assigned: bool
    eta_seconds: int | None
    promised_at: datetime | None
    seconds_late: int
    delay_reason: DelayReason


async def load_facts(
    db: AsyncSession, redis: Redis, orders: Sequence[Order], offline_after_s: float
) -> list[Facts]:
    async with db.begin():
        expired = await expired_offer_counts(db, [o.id for o in orders])
    riders = {o.rider_id for o in orders if o.rider_id and o.status in ON_THE_WAY}
    silent: set[uuid.UUID] = set()
    try:
        found = await positions(redis, riders)
        cutoff = now_ms() - offline_after_s * 1000
        silent = {r for r in riders if r not in found or found[r].seen_ms < cutoff}
    except (RedisError, OSError):
        pass  # Not knowing is not the same as the rider being offline.
    shown = await present_many(db, redis, orders)
    now = datetime.now(UTC)
    return [
        Facts(
            order_id=order.id,
            status=order.status,
            rider_assigned=order.rider_id is not None,
            eta_seconds=out.eta_seconds,
            promised_at=order.promised_at,
            seconds_late=seconds_late(order, now),
            delay_reason=classify(order, now, expired.get(order.id, 0), order.rider_id in silent),
        )
        for order, out in zip(orders, shown, strict=True)
    ]
