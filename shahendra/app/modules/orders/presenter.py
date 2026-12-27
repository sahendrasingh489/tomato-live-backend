import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order, OrderStatus
from app.modules.locations.service import RiderPosition, positions
from app.modules.orders.schemas import OrderOut, order_out
from app.modules.orders.service import earlier_drops
from app.modules.tracking.eta import eta_seconds

log = logging.getLogger("app.orders")

ON_THE_WAY = (OrderStatus.READY, OrderStatus.PICKED_UP)


async def present_many(db: AsyncSession, redis: Redis, orders: Sequence[Order]) -> list[OrderOut]:
    """Order JSON with an ETA from the rider's current position."""
    rider_ids = {o.rider_id for o in orders if o.rider_id and o.status in ON_THE_WAY}
    found: dict[uuid.UUID, RiderPosition] = {}
    try:
        found = await positions(redis, rider_ids)
    except (RedisError, OSError):
        log.warning("rider positions unavailable, ETA is approximate")
    drops = await earlier_drops(db, orders)
    now = datetime.now(UTC)
    result = []
    for order in orders:
        position = found.get(order.rider_id) if order.rider_id else None
        point = position.point if position else None
        result.append(order_out(order, eta_seconds(order, point, now, drops.get(order.id, ()))))
    return result


async def present(db: AsyncSession, redis: Redis, order: Order) -> OrderOut:
    return (await present_many(db, redis, [order]))[0]
