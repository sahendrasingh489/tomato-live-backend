import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.db.models import Order, OrderStatus
from app.modules.dispatch.queue import RECONCILE, JobQueue
from app.redis.keys import order_channel

log = logging.getLogger("app.orders")


async def order_changed(redis: Redis, queue: JobQueue, order: Order) -> None:
    """Tell live streams and the dispatcher. Call only after the change is committed.

    A failure here must not fail the request, because the change is already saved. The reconciler
    and the stream heartbeat both re-read Postgres and catch up.
    """
    try:
        if order.status is OrderStatus.READY and order.rider_id is None:
            await queue.add(f"dispatch:{order.id}")
        elif order.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
            await queue.add(RECONCILE)  # a rider slot may be free: serve waiting orders now
        await redis.publish(order_channel(order.id), order.status.value)
    except (RedisError, OSError):
        log.exception("could not announce order change", extra={"fields": {"order_id": order.id}})
