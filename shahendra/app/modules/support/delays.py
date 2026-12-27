"""Why is an order late? Plain rules, so ops gets the same answer every time (D13).

Rules: docs/specs/02-architecture.md (AI support design). Pure logic, no I/O.
"""

import enum
from datetime import datetime

from app.db.models import Order, OrderStatus
from app.shared.geo import (
    ASSIGN_SECONDS,
    PAYMENT_SECONDS,
    PICKUP_SECONDS,
    PREP_SECONDS,
    travel_seconds,
)
from app.shared.types import Point


class DelayReason(enum.StrEnum):
    NOT_LATE = "NOT_LATE"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    RESTAURANT_SLOW = "RESTAURANT_SLOW"
    NO_RIDER_AVAILABLE = "NO_RIDER_AVAILABLE"
    OFFERS_EXPIRED = "OFFERS_EXPIRED"
    RIDER_OFFLINE = "RIDER_OFFLINE"
    SLOW_PICKUP = "SLOW_PICKUP"
    SLOW_TRANSIT = "SLOW_TRANSIT"


def seconds_late(order: Order, now: datetime) -> int:
    """Seconds past the promised time, or 0."""
    if order.promised_at is None or order.status is OrderStatus.CANCELLED:
        return 0
    return max(0, round(((order.delivered_at or now) - order.promised_at).total_seconds()))


def classify(order: Order, now: datetime, expired_offers: int, rider_silent: bool) -> DelayReason:
    if order.status is OrderStatus.PLACED:
        waiting = (now - order.created_at).total_seconds()
        return DelayReason.PAYMENT_PENDING if waiting > PAYMENT_SECONDS else DelayReason.NOT_LATE
    if not seconds_late(order, now):
        return DelayReason.NOT_LATE
    if rider_silent and order.rider_id and order.status in (OrderStatus.READY, OrderStatus.PICKED_UP):
        return DelayReason.RIDER_OFFLINE

    trip = travel_seconds(
        Point(lat=order.pickup_lat, lng=order.pickup_lng), Point(lat=order.drop_lat, lng=order.drop_lng)
    )
    waiting_for_rider = DelayReason.OFFERS_EXPIRED if expired_offers else DelayReason.NO_RIDER_AVAILABLE
    # The promised time is the sum of these budgets, so a late order has overrun at least one.
    stages = (
        (DelayReason.RESTAURANT_SLOW, order.accepted_at, order.ready_at, PREP_SECONDS),
        (waiting_for_rider, order.ready_at, order.assigned_at, ASSIGN_SECONDS),
        (DelayReason.SLOW_PICKUP, order.assigned_at, order.picked_up_at, PICKUP_SECONDS),
        (DelayReason.SLOW_TRANSIT, order.picked_up_at, order.delivered_at, trip),
    )
    overruns = [
        (((end or now) - start).total_seconds() - budget, reason)
        for reason, start, end, budget in stages
        if start is not None
    ]
    return max(overruns, key=lambda o: o[0])[1]
