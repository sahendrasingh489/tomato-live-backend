"""M2.1 to M2.4: every combination of status, target and role."""

import itertools

import pytest

from app.db.models import OrderStatus as S
from app.db.models import Role as R
from app.modules.orders.state_machine import check_transition
from app.shared.errors import AppError

# Written out by hand from docs/specs/03-data-model.md, not derived from the code under test.
APPLIED = {
    (S.ACCEPTED, S.READY, R.restaurant),
    (S.READY, S.PICKED_UP, R.rider),
    (S.PICKED_UP, S.DELIVERED, R.rider),
    (S.PLACED, S.CANCELLED, R.customer),
    (S.PLACED, S.CANCELLED, R.restaurant),
    (S.PLACED, S.CANCELLED, R.admin),
    (S.ACCEPTED, S.CANCELLED, R.customer),
    (S.ACCEPTED, S.CANCELLED, R.restaurant),
    (S.ACCEPTED, S.CANCELLED, R.admin),
    (S.READY, S.CANCELLED, R.restaurant),
    (S.READY, S.CANCELLED, R.admin),
}
REPEATS = {
    (S.ACCEPTED, S.ACCEPTED, R.restaurant),
    (S.READY, S.READY, R.restaurant),
    (S.PICKED_UP, S.PICKED_UP, R.rider),
    (S.DELIVERED, S.DELIVERED, R.rider),
    (S.CANCELLED, S.CANCELLED, R.customer),
    (S.CANCELLED, S.CANCELLED, R.restaurant),
    (S.CANCELLED, S.CANCELLED, R.admin),
}


@pytest.mark.parametrize(("current", "target", "role"), list(itertools.product(S, S, R)))
def test_every_combination(current: S, target: S, role: R) -> None:
    case = (current, target, role)
    if case in APPLIED:
        assert check_transition(current, target, role, rider_assigned=True) is True
    elif case in REPEATS:
        assert check_transition(current, target, role, rider_assigned=True) is False
    else:
        with pytest.raises(AppError) as err:
            check_transition(current, target, role, rider_assigned=True)
        assert err.value.status in (403, 409)


def test_pickup_needs_an_assigned_rider() -> None:
    with pytest.raises(AppError) as err:
        check_transition(S.READY, S.PICKED_UP, R.rider, rider_assigned=False)
    assert err.value.code == "RIDER_NOT_ASSIGNED"


def test_unpaid_order_cannot_be_accepted() -> None:
    with pytest.raises(AppError) as err:
        check_transition(S.PLACED, S.ACCEPTED, R.restaurant, rider_assigned=False)
    assert err.value.code == "PAYMENT_REQUIRED"
