import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response

from app.db.models import Role
from app.db.session import SessionDep
from app.modules.auth.security import CurrentUser, Principal, require
from app.modules.dispatch.queue import QueueDep
from app.modules.orders import service
from app.modules.orders.effects import order_changed
from app.modules.orders.presenter import present, present_many
from app.modules.orders.schemas import CreateOrderBody, OrderListOut, OrderOut, StatusBody
from app.redis.client import RedisDep
from app.shared.errors import AppError, error_docs

router = APIRouter(prefix="/api/orders", tags=["orders"], responses=error_docs(401, 403))


@router.post(
    "",
    status_code=201,
    responses={200: {"model": OrderOut, "description": "Replay: the original order"}, **error_docs(404, 422)},
)
async def create_order(
    body: CreateOrderBody,
    response: Response,
    db: SessionDep,
    redis: RedisDep,
    user: Annotated[Principal, Depends(require(Role.customer))],
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=200, description="Required")
    ] = None,
) -> OrderOut:
    """Create an order. Sending the same key and body again returns the same order."""
    if not idempotency_key or not idempotency_key.strip():
        raise AppError("IDEMPOTENCY_KEY_REQUIRED", "The Idempotency-Key header is required")
    order, created = await service.create_order(db, user.id, idempotency_key, body)
    if not created:
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
    return await present(db, redis, order)


@router.get("")
async def list_orders(
    db: SessionDep,
    redis: RedisDep,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> OrderListOut:
    """Your own orders, newest first. Admins see all orders."""
    orders, next_cursor = await service.list_orders(db, user, limit, cursor)
    return OrderListOut(orders=await present_many(db, redis, orders), next_cursor=next_cursor)


@router.get("/{order_id}", responses=error_docs(404))
async def get_order(order_id: uuid.UUID, db: SessionDep, redis: RedisDep, user: CurrentUser) -> OrderOut:
    return await present(db, redis, await service.get_order(db, user, order_id))


@router.post("/{order_id}/status", responses=error_docs(404, 409))
async def change_status(
    order_id: uuid.UUID, body: StatusBody, db: SessionDep, redis: RedisDep, queue: QueueDep, user: CurrentUser
) -> OrderOut:
    """Move an order to its next status. Illegal changes return 409 and change nothing."""
    order, changed = await service.change_status(db, user, order_id, body.status, body.reason)
    if changed:
        await order_changed(redis, queue, order)
    return await present(db, redis, order)
