"""Which status changes are legal, and who may make them. Pure logic, no I/O.

Rules: docs/specs/03-data-model.md
"""

from app.db.models import OrderStatus as S
from app.db.models import Role
from app.shared.errors import AppError

TRANSITIONS: dict[S, frozenset[S]] = {
    S.PLACED: frozenset({S.ACCEPTED, S.CANCELLED}),
    S.ACCEPTED: frozenset({S.READY, S.CANCELLED}),
    S.READY: frozenset({S.PICKED_UP, S.CANCELLED}),
    S.PICKED_UP: frozenset({S.DELIVERED}),
    S.DELIVERED: frozenset(),
    S.CANCELLED: frozenset(),
}

ALLOWED_ROLES: dict[S, frozenset[Role]] = {
    S.PLACED: frozenset(),
    # Payment moves the order to ACCEPTED. A restaurant may ask for it, but cannot skip payment.
    S.ACCEPTED: frozenset({Role.restaurant}),
    S.READY: frozenset({Role.restaurant}),
    S.PICKED_UP: frozenset({Role.rider}),
    S.DELIVERED: frozenset({Role.rider}),
    S.CANCELLED: frozenset({Role.customer, Role.restaurant, Role.admin}),
}


def check_transition(current: S, target: S, role: Role, *, rider_assigned: bool) -> bool:
    """True if the change should be applied, False if the order is already there.

    Raises AppError when it is not allowed. The caller has already checked that this user
    belongs to the order.
    """
    if target is S.PLACED:
        raise AppError("ILLEGAL_TRANSITION", f"Order cannot go from {current} to {target}")
    if role not in ALLOWED_ROLES[target]:
        raise AppError("FORBIDDEN", f"A {role} cannot set an order to {target}")
    if current is target:
        return False
    if target not in TRANSITIONS[current]:
        raise AppError("ILLEGAL_TRANSITION", f"Order cannot go from {current} to {target}")
    if target is S.ACCEPTED:
        raise AppError("PAYMENT_REQUIRED", "The order is accepted once payment succeeds")
    if target is S.CANCELLED and current is S.READY and role is Role.customer:
        raise AppError("ILLEGAL_TRANSITION", "Customers cannot cancel once the food is ready")
    if target is S.PICKED_UP and not rider_assigned:
        raise AppError("RIDER_NOT_ASSIGNED", "No rider is assigned to this order")
    return True
