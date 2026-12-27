"""Test accounts and a mock payment page. Mounted only when EVAL_HOOKS_ENABLED is true."""

import json
import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import insert

from app.db.models import MenuItem, Rider, Role, User
from app.db.session import SessionDep
from app.modules.auth.security import Principal, create_token, require
from app.modules.locations.service import record_pings
from app.modules.orders.service import get_order
from app.modules.payments.signature import sign
from app.redis.client import RedisDep
from app.shared.errors import error_docs
from app.shared.geo import random_near
from app.shared.types import Point

router = APIRouter(prefix="/api/eval", tags=["test hook"])

SPREAD_M = 2000
SAMPLE_MENU = [("Paneer Roll", 12_000), ("Veg Biryani", 22_000), ("Masala Chai", 3_000)]
Count = Annotated[int, Field(ge=0, le=500)]


class ActorsBody(BaseModel):
    riders: Count = 0
    restaurants: Count = 0
    customers: Count = 0
    near: Point = Point(lat=28.6139, lng=77.2090)
    rider_capacity: Annotated[int, Field(ge=1, le=10)] = 2


class Actor(BaseModel):
    id: uuid.UUID
    token: str


class RiderActor(Actor):
    capacity: int


class ActorsOut(BaseModel):
    riders: list[RiderActor]
    restaurants: list[Actor]
    customers: list[Actor]


class CheckoutBody(BaseModel):
    order_id: uuid.UUID


class CheckoutOut(BaseModel):
    payload: str = Field(description="Send these exact bytes to POST /api/payments/webhook")
    signature: str = Field(description="Value for the X-Signature header")


@router.post("/checkout", responses=error_docs(401, 403, 404))
async def mock_checkout(
    body: CheckoutBody,
    request: Request,
    db: SessionDep,
    user: Annotated[Principal, Depends(require(Role.customer))],
) -> CheckoutOut:
    """Plays the payment provider for the web page: signs the event for your own order.

    The page then sends it to the real webhook. The secret never leaves the server.
    """
    order = await get_order(db, user, body.order_id)
    event = {
        "id": f"evt_mock_{order.id}",  # fixed, so paying twice is a duplicate
        "type": "payment.succeeded",
        "data": {"order_id": str(order.id), "amount": order.total},
    }
    payload, t = json.dumps(event), int(time.time())
    digest = sign(request.app.state.settings.payment_webhook_secret, t, payload.encode())
    return CheckoutOut(payload=payload, signature=f"t={t},v1={digest}")


@router.post("/actors")
async def create_actors(body: ActorsBody, request: Request, db: SessionDep, redis: RedisDep) -> ActorsOut:
    secret = request.app.state.settings.jwt_secret
    counts = {Role.rider: body.riders, Role.restaurant: body.restaurants, Role.customer: body.customers}
    ids = {role: [uuid.uuid4() for _ in range(n)] for role, n in counts.items()}

    users: list[dict[str, Any]] = []
    for role, role_ids in ids.items():
        for n, user_id in enumerate(role_ids, 1):
            spot = None if role is Role.rider else random_near(body.near, SPREAD_M)
            users.append(
                {
                    "id": user_id,
                    "role": role,
                    "email": f"{user_id}@eval.invalid",
                    "name": f"Eval {role} {n}",
                    "lat": spot.lat if spot else None,
                    "lng": spot.lng if spot else None,
                    "allow_adhoc_items": role is Role.restaurant,
                }
            )
    riders = [{"user_id": i, "capacity": body.rider_capacity} for i in ids[Role.rider]]
    menu = [
        {"id": uuid.uuid4(), "restaurant_id": i, "name": name, "price": price}
        for i in ids[Role.restaurant]
        for name, price in SAMPLE_MENU
    ]
    async with db.begin():
        for model, rows in ((User, users), (Rider, riders), (MenuItem, menu)):
            if rows:
                await db.execute(insert(model), rows)
    # Riders start online, as if each had just sent a ping.
    await record_pings(redis, [(i, random_near(body.near, SPREAD_M)) for i in ids[Role.rider]])

    def token(user_id: uuid.UUID, role: Role) -> str:
        return create_token(user_id, role, secret)

    return ActorsOut(
        riders=[
            RiderActor(id=i, token=token(i, Role.rider), capacity=body.rider_capacity)
            for i in ids[Role.rider]
        ],
        restaurants=[Actor(id=i, token=token(i, Role.restaurant)) for i in ids[Role.restaurant]],
        customers=[Actor(id=i, token=token(i, Role.customer)) for i in ids[Role.customer]],
    )
