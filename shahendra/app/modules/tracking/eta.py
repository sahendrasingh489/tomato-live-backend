"""ETA rules: docs/specs/02-architecture.md. Pure logic, no I/O."""

from collections.abc import Sequence
from datetime import datetime
from itertools import pairwise

from app.db.models import Order, OrderStatus
from app.shared.geo import ASSIGN_SECONDS, PICKUP_SECONDS, PREP_SECONDS, travel_seconds
from app.shared.types import Point


def eta_seconds(order: Order, rider: Point | None, now: datetime, stops: Sequence[Point] = ()) -> int | None:
    """stops: drops the rider makes before this one, when orders are delivered together."""
    pickup = Point(lat=order.pickup_lat, lng=order.pickup_lng)
    drop = Point(lat=order.drop_lat, lng=order.drop_lng)
    trip = _route(pickup, *stops, drop)
    match order.status:
        case OrderStatus.ACCEPTED:
            cooking_for = (now - order.accepted_at).total_seconds() if order.accepted_at else 0
            prep_left = max(0, round(PREP_SECONDS - cooking_for))
            return prep_left + ASSIGN_SECONDS + PICKUP_SECONDS + trip
        case OrderStatus.READY if order.rider_id is None:
            return ASSIGN_SECONDS + PICKUP_SECONDS + trip
        case OrderStatus.READY:
            # No known position: leave that leg out rather than guess.
            return (travel_seconds(rider, pickup) if rider else 0) + PICKUP_SECONDS + trip
        case OrderStatus.PICKED_UP:
            return _route(rider, *stops, drop) if rider else trip
        case OrderStatus.DELIVERED:
            return 0
        case _:
            return None  # not paid yet, or cancelled


def _route(*points: Point) -> int:
    return sum(travel_seconds(a, b) for a, b in pairwise(points))
