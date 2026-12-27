"""Changes to riders.load, the capacity guard.

load = open offers + undelivered assigned orders. Callers hold the order lock.
"""

import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.db.models import Offer, OfferStatus, Order, Rider


async def reserve(db: AsyncSession, rider_id: uuid.UUID) -> bool:
    """Take one slot if there is one.

    If two transactions want the last slot, Postgres makes the second wait and then checks
    load < capacity again on the new value, so it gets nothing.
    """
    taken = await db.scalar(
        update(Rider)
        .where(Rider.user_id == rider_id, Rider.load < Rider.capacity)
        .values(load=Rider.load + 1)
        .returning(Rider.user_id)
        .execution_options(synchronize_session=False)
    )
    return taken is not None


async def release(db: AsyncSession, rider_id: uuid.UUID) -> None:
    await db.execute(
        update(Rider)
        .where(Rider.user_id == rider_id)
        .values(load=Rider.load - 1)
        .execution_options(synchronize_session=False)
    )


async def pending_offer(db: AsyncSession, order_id: uuid.UUID) -> Offer | None:
    return await db.scalar(
        select(Offer).where(Offer.order_id == order_id, Offer.status == OfferStatus.PENDING).with_for_update()
    )


async def release_cancelled(db: AsyncSession, order: Order) -> None:
    """Free the one slot a cancelled order holds, whether through an offer or an assignment."""
    offer = await pending_offer(db, order.id)
    if offer is not None:
        offer.status = OfferStatus.REVOKED
        offer.responded_at = func.clock_timestamp()
        await release(db, offer.rider_id)
    elif order.rider_id is not None:
        await release(db, order.rider_id)
