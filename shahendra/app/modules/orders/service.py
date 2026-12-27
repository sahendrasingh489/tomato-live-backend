import base64
import binascii
import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models import MenuItem, Order, OrderEvent, OrderStatus, Role, User
from app.modules.auth.security import Principal
from app.modules.dispatch import ledger
from app.modules.orders.schemas import AdhocOrderItem, CreateOrderBody
from app.modules.orders.state_machine import check_transition
from app.shared.errors import AppError
from app.shared.geo import (
    ASSIGN_SECONDS,
    PAYMENT_SECONDS,
    PICKUP_SECONDS,
    PREP_SECONDS,
    travel_seconds,
)
from app.shared.types import Point


async def create_order(
    db: AsyncSession, customer_id: uuid.UUID, key: str, body: CreateOrderBody
) -> tuple[Order, bool]:
    """Returns the order and whether this call created it."""
    request_hash = hashlib.sha256(body.model_dump_json().encode()).hexdigest()

    async with db.begin():
        # Look first: a replay must work even if the menu has changed since.
        existing = await _find_by_key(db, customer_id, key)
        if existing:
            return _check_replay(existing, request_hash), False

        restaurant = await db.get(User, body.restaurant_id)
        if restaurant is None or restaurant.role is not Role.restaurant:
            raise AppError("NOT_FOUND", "Restaurant not found")
        customer = await db.get(User, customer_id)
        if customer is None:
            raise AppError("UNAUTHENTICATED", "This account no longer exists")
        drop = body.drop
        if drop is None:
            if customer.lat is None or customer.lng is None:
                raise AppError("VALIDATION_ERROR", "drop is required: you have no saved address")
            drop = Point(lat=customer.lat, lng=customer.lng)

        items = await _price_items(db, restaurant, body)
        order = await db.scalar(
            pg_insert(Order)
            .values(
                customer_id=customer_id,
                restaurant_id=restaurant.id,
                items=items,
                total=sum(i["quantity"] * i["unit_price"] for i in items),
                pickup_lat=restaurant.lat,
                pickup_lng=restaurant.lng,
                drop_lat=drop.lat,
                drop_lng=drop.lng,
                idempotency_key=key,
                request_hash=request_hash,
            )
            .on_conflict_do_nothing(index_elements=[Order.customer_id, Order.idempotency_key])
            .returning(Order)
        )
        if order is None:
            # An identical call won the race. The insert waited for it to commit, so it is visible now.
            existing = await _find_by_key(db, customer_id, key)
            assert existing is not None
            return _check_replay(existing, request_hash), False
        add_event(db, order, "PLACED", customer_id, Role.customer)
        return order, True


async def _find_by_key(db: AsyncSession, customer_id: uuid.UUID, key: str) -> Order | None:
    return await db.scalar(
        select(Order).where(Order.customer_id == customer_id, Order.idempotency_key == key)
    )


def _check_replay(order: Order, request_hash: str) -> Order:
    if order.request_hash != request_hash:
        raise AppError("IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was used with a different request")
    return order


async def _price_items(db: AsyncSession, restaurant: User, body: CreateOrderBody) -> list[dict[str, Any]]:
    menu_ids = [i.menu_item_id for i in body.items if not isinstance(i, AdhocOrderItem)]
    menu: dict[uuid.UUID, MenuItem] = {}
    if menu_ids:
        rows = await db.scalars(
            select(MenuItem).where(
                MenuItem.id.in_(menu_ids), MenuItem.restaurant_id == restaurant.id, MenuItem.available
            )
        )
        menu = {m.id: m for m in rows}

    priced: list[dict[str, Any]] = []
    problems: list[dict[str, str]] = []
    for n, item in enumerate(body.items):
        if isinstance(item, AdhocOrderItem):
            if not restaurant.allow_adhoc_items:
                problems.append({"field": f"body.items.{n}", "message": "use menu_item_id"})
                continue
            priced.append({"name": item.name, "quantity": item.quantity, "unit_price": item.price})
        elif found := menu.get(item.menu_item_id):
            priced.append({"name": found.name, "quantity": item.quantity, "unit_price": found.price})
        else:
            problems.append({"field": f"body.items.{n}.menu_item_id", "message": "not on this menu"})
    if problems:
        raise AppError("VALIDATION_ERROR", "Some items cannot be ordered", problems)
    return priced


def check_access(order: Order, user: Principal) -> None:
    if user.role is Role.admin or user.id in (order.customer_id, order.restaurant_id, order.rider_id):
        return
    raise AppError("FORBIDDEN", "This is not your order")


async def get_order(db: AsyncSession, user: Principal, order_id: uuid.UUID) -> Order:
    async with db.begin():
        order = await db.get(Order, order_id)
    if order is None:
        raise AppError("NOT_FOUND", "Order not found")
    check_access(order, user)
    return order


async def lock_order(db: AsyncSession, order_id: uuid.UUID) -> Order | None:
    """Every change to an order starts here, so competing changes run one after another."""
    return await db.scalar(
        select(Order).where(Order.id == order_id).with_for_update().execution_options(populate_existing=True)
    )


async def change_status(
    db: AsyncSession, user: Principal, order_id: uuid.UUID, target: OrderStatus, reason: str | None
) -> tuple[Order, bool]:
    """Returns the order and whether anything changed."""
    async with db.begin():
        order = await lock_order(db, order_id)
        if order is None:
            raise AppError("NOT_FOUND", "Order not found")
        check_access(order, user)
        if not check_transition(order.status, target, user.role, rider_assigned=order.rider_id is not None):
            return order, False

        now = datetime.now(UTC)
        previous, order.status = order.status, target
        match target:
            case OrderStatus.READY:
                order.ready_at = now
            case OrderStatus.PICKED_UP:
                order.picked_up_at = now
            case OrderStatus.DELIVERED:
                order.delivered_at = now
                assert order.rider_id is not None
                await ledger.release(db, order.rider_id)
            case OrderStatus.CANCELLED:
                order.cancelled_at = now
                order.cancelled_by = user.role.value
                order.cancel_reason = reason
                order.refund_due = order.paid_at is not None
                await ledger.release_cancelled(db, order)
            case _:
                raise AssertionError(f"unexpected target {target}")
        add_event(db, order, target.value, user.id, user.role, {"from": previous.value, "reason": reason})
        return order, True


def mark_paid(db: AsyncSession, order: Order, event_id: str) -> bool:
    """Apply a successful payment. The caller holds the order lock. True if the status changed."""
    if order.paid_at is not None:
        return False
    now = datetime.now(UTC)
    order.paid_at = now
    if order.status is OrderStatus.CANCELLED:
        order.refund_due = True
        add_event(db, order, "PAID_AFTER_CANCEL", None, "payment", {"event_id": event_id})
        return False
    order.status = OrderStatus.ACCEPTED
    order.accepted_at = now
    travel = travel_seconds(
        Point(lat=order.pickup_lat, lng=order.pickup_lng), Point(lat=order.drop_lat, lng=order.drop_lng)
    )
    order.promised_at = now + timedelta(seconds=PREP_SECONDS + ASSIGN_SECONDS + PICKUP_SECONDS + travel)
    add_event(db, order, "ACCEPTED", None, "payment", {"event_id": event_id})
    return True


def add_event(
    db: AsyncSession,
    order: Order,
    kind: str,
    actor_id: uuid.UUID | None,
    actor_role: str,
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        OrderEvent(
            order_id=order.id, type=kind, actor_id=actor_id, actor_role=str(actor_role), data=data or {}
        )
    )


async def list_orders(
    db: AsyncSession, user: Principal, limit: int, cursor: str | None
) -> tuple[list[Order], str | None]:
    query = select(Order).order_by(Order.created_at.desc(), Order.id.desc()).limit(limit + 1)
    match user.role:
        case Role.customer:
            query = query.where(Order.customer_id == user.id)
        case Role.restaurant:
            query = query.where(Order.restaurant_id == user.id)
        case Role.rider:
            query = query.where(Order.rider_id == user.id)
        case Role.admin:
            pass
    if cursor:
        query = query.where(tuple_(Order.created_at, Order.id) < tuple_(*_decode_cursor(cursor)))
    async with db.begin():
        rows = list(await db.scalars(query))
    if len(rows) <= limit:
        return rows, None
    last = rows[limit - 1]
    raw = f"{last.created_at.isoformat()}|{last.id}"
    return rows[:limit], base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created, _, order_id = base64.urlsafe_b64decode(cursor.encode()).decode().partition("|")
        parsed = datetime.fromisoformat(created)
        if parsed.tzinfo is None:
            raise ValueError("cursor has no time zone")
        return parsed, uuid.UUID(order_id)
    except (ValueError, binascii.Error):
        raise AppError("VALIDATION_ERROR", "cursor is invalid") from None


async def earlier_drops(db: AsyncSession, orders: Sequence[Order]) -> dict[uuid.UUID, list[Point]]:
    """Drops the rider makes before each order's own, when carrying orders of one restaurant together.

    We assume they are delivered in the order they were accepted.
    """
    ids = [o.id for o in orders if o.rider_id and o.status in (OrderStatus.READY, OrderStatus.PICKED_UP)]
    if not ids:
        return {}
    mine, other = aliased(Order), aliased(Order)
    async with db.begin():
        rows = await db.execute(
            select(mine.id, other.drop_lat, other.drop_lng)
            .join(
                other,
                and_(
                    other.rider_id == mine.rider_id,
                    other.restaurant_id == mine.restaurant_id,
                    other.status == mine.status,
                    other.status.in_((OrderStatus.READY, OrderStatus.PICKED_UP)),
                    other.assigned_at < mine.assigned_at,
                ),
            )
            .where(mine.id.in_(ids))
            .order_by(other.assigned_at)
        )
    drops: dict[uuid.UUID, list[Point]] = {}
    for order_id, lat, lng in rows:
        drops.setdefault(order_id, []).append(Point(lat=lat, lng=lng))
    return drops


async def latest_order(db: AsyncSession, customer_id: uuid.UUID) -> uuid.UUID | None:
    """The customer's newest active order, or their newest order if none is active."""
    finished = Order.status.in_((OrderStatus.DELIVERED, OrderStatus.CANCELLED))
    async with db.begin():
        return await db.scalar(
            select(Order.id)
            .where(Order.customer_id == customer_id)
            .order_by(finished, Order.created_at.desc(), Order.id.desc())
            .limit(1)
        )


async def late_orders(db: AsyncSession, hours: int, limit: int) -> list[Order]:
    """Orders past their promised time, and orders waiting too long for payment. Newest first."""
    now = func.now()
    late = and_(
        Order.status.not_in((OrderStatus.PLACED, OrderStatus.CANCELLED)),
        Order.promised_at < func.coalesce(Order.delivered_at, now),
    )
    unpaid = and_(
        Order.status == OrderStatus.PLACED, Order.created_at < now - timedelta(seconds=PAYMENT_SECONDS)
    )
    async with db.begin():
        rows = await db.scalars(
            select(Order)
            .where(Order.created_at > now - timedelta(hours=hours), or_(late, unpaid))
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(limit)
        )
        return list(rows)
