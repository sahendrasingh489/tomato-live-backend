"""One late order per delay reason (M7.5)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import Order
from app.db.models import OrderStatus as S
from app.modules.support.delays import DelayReason as R
from app.modules.support.delays import classify, seconds_late

NOW = datetime(2026, 1, 1, tzinfo=UTC)
TRIP = 252  # 1 km
PROMISE = 900 + 120 + 180 + TRIP


def order(status: S, *stages: int) -> Order:
    """stages: seconds spent cooking, finding a rider, collecting, driving. The last may be ongoing."""
    times = [NOW - timedelta(seconds=sum(stages))]
    for seconds in stages:
        times.append(times[-1] + timedelta(seconds=seconds))
    done = {S.ACCEPTED: 0, S.READY: 1 if len(stages) < 3 else 2, S.PICKED_UP: 3, S.DELIVERED: 4}[status]
    ends = [t if n < done else None for n, t in enumerate(times[1:])] + [None] * 4
    return Order(
        status=status,
        rider_id=uuid.uuid4() if done >= 2 else None,
        pickup_lat=0.0,
        pickup_lng=0.0,
        drop_lat=1 / 111.195,
        drop_lng=0.0,
        created_at=times[0],
        accepted_at=times[0],
        promised_at=times[0] + timedelta(seconds=PROMISE),
        ready_at=ends[0],
        assigned_at=ends[1],
        picked_up_at=ends[2],
        delivered_at=ends[3],
    )


def unpaid(minutes: int) -> Order:
    return Order(status=S.PLACED, created_at=NOW - timedelta(minutes=minutes))


@pytest.mark.parametrize(
    ("order", "expired", "silent", "expected"),
    [
        (unpaid(9), 0, False, R.NOT_LATE),
        (unpaid(11), 0, False, R.PAYMENT_PENDING),
        (order(S.ACCEPTED, 1000), 0, False, R.NOT_LATE),  # over its stage budget, not over the promise
        (order(S.ACCEPTED, 2000), 0, False, R.RESTAURANT_SLOW),
        (order(S.READY, 900, 900), 0, False, R.NO_RIDER_AVAILABLE),
        (order(S.READY, 900, 900), 2, False, R.OFFERS_EXPIRED),
        (order(S.READY, 1500, 200), 2, False, R.RESTAURANT_SLOW),  # the biggest overrun wins
        (order(S.READY, 900, 100, 900), 0, False, R.SLOW_PICKUP),
        (order(S.READY, 900, 100, 900), 0, True, R.RIDER_OFFLINE),
        (order(S.PICKED_UP, 900, 100, 100, 900), 0, False, R.SLOW_TRANSIT),
        (order(S.PICKED_UP, 900, 100, 100, 900), 0, True, R.RIDER_OFFLINE),
        (order(S.PICKED_UP, 900, 100, 100, 100), 0, True, R.NOT_LATE),
        (order(S.DELIVERED, 900, 100, 100, 900), 0, True, R.SLOW_TRANSIT),  # offline no longer matters
        (order(S.DELIVERED, 800, 100, 100, 200), 0, False, R.NOT_LATE),
    ],
)
def test_reason(order: Order, expired: int, silent: bool, expected: R) -> None:
    assert classify(order, NOW, expired, silent) is expected


def test_cancelled_orders_are_not_late() -> None:
    late = order(S.ACCEPTED, 5000)
    late.status = S.CANCELLED
    assert seconds_late(late, NOW) == 0
    assert classify(late, NOW, 0, False) is R.NOT_LATE
