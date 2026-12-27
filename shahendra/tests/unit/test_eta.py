"""One test per row of the ETA table in docs/specs/02-architecture.md."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import Order
from app.db.models import OrderStatus as S
from app.modules.tracking.eta import eta_seconds
from app.shared.types import Point

NOW = datetime(2026, 1, 1, tzinfo=UTC)
KM = 1 / 111.195  # degrees of latitude per kilometre
LEG = 252  # 1 km times 1.4 at 20 km/h
RIDER = uuid.uuid4()


def order(status: S, rider: uuid.UUID | None = None, accepted_ago: int = 0) -> Order:
    """The customer lives 1 km north of the restaurant."""
    return Order(
        status=status,
        rider_id=rider,
        pickup_lat=0.0,
        pickup_lng=0.0,
        drop_lat=KM,
        drop_lng=0.0,
        accepted_at=NOW - timedelta(seconds=accepted_ago),
    )


def at(km: float) -> Point:
    return Point(lat=km * KM, lng=0)


@pytest.mark.parametrize(
    ("order", "rider", "expected"),
    [
        (order(S.PLACED), None, None),
        (order(S.ACCEPTED), None, 900 + 120 + 180 + LEG),
        (order(S.ACCEPTED, accepted_ago=600), None, 300 + 120 + 180 + LEG),
        (order(S.ACCEPTED, accepted_ago=5000), None, 120 + 180 + LEG),
        (order(S.READY), None, 120 + 180 + LEG),
        (order(S.READY, RIDER), at(-1), LEG + 180 + LEG),
        (order(S.READY, RIDER), None, 180 + LEG),
        (order(S.PICKED_UP, RIDER), at(0.5), LEG / 2),
        (order(S.PICKED_UP, RIDER), None, LEG),
        (order(S.DELIVERED, RIDER), at(0), 0),
        (order(S.CANCELLED), None, None),
    ],
)
def test_eta(order: Order, rider: Point | None, expected: float | None) -> None:
    result = eta_seconds(order, rider, NOW)
    assert result == (None if expected is None else pytest.approx(expected, abs=2))


def test_eta_includes_drops_made_first() -> None:
    """The other customer lives 2 km south, so the rider drives there and back."""
    waiting, driving = order(S.READY, RIDER), order(S.PICKED_UP, RIDER)
    there_and_back = 2 * LEG + 3 * LEG
    assert eta_seconds(waiting, at(0), NOW, [at(-2)]) == pytest.approx(180 + there_and_back, abs=3)
    assert eta_seconds(driving, at(0), NOW, [at(-2)]) == pytest.approx(there_and_back, abs=3)
