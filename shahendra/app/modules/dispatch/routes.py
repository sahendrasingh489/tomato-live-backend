import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from app.db.models import OfferStatus
from app.db.session import SessionDep
from app.modules.dispatch import service
from app.modules.dispatch.queue import QueueDep
from app.modules.locations.routes import OwnRider
from app.modules.orders.effects import order_changed
from app.modules.orders.presenter import present
from app.modules.orders.schemas import OrderOut
from app.redis.client import RedisDep
from app.shared.errors import error_docs

router = APIRouter(prefix="/api/riders", tags=["riders"], responses=error_docs(401, 403))


class OfferOut(BaseModel):
    offer_id: uuid.UUID
    order_id: uuid.UUID
    expires_at: datetime
    distance_m: int


class OffersOut(BaseModel):
    offers: list[OfferOut]


class AcceptedOut(BaseModel):
    offer_id: uuid.UUID
    order_id: uuid.UUID
    status: OfferStatus
    order: OrderOut


@router.get("/{rider_id}/offers")
async def list_offers(rider: OwnRider, db: SessionDep) -> OffersOut:
    """Offers you can accept right now."""
    offers = await service.open_offers(db, rider)
    return OffersOut(
        offers=[
            OfferOut(offer_id=o.id, order_id=o.order_id, expires_at=o.expires_at, distance_m=o.distance_m)
            for o in offers
        ]
    )


@router.post("/{rider_id}/offers/{offer_id}/accept", responses=error_docs(404, 409))
async def accept_offer(
    rider: OwnRider, offer_id: uuid.UUID, db: SessionDep, redis: RedisDep, queue: QueueDep
) -> AcceptedOut:
    """Accept within 30 seconds. Repeating a successful accept is harmless."""
    offer, order, assigned = await service.accept_offer(db, queue, rider, offer_id)
    if assigned:
        await order_changed(redis, queue, order)
    return AcceptedOut(
        offer_id=offer.id, order_id=order.id, status=offer.status, order=await present(db, redis, order)
    )
