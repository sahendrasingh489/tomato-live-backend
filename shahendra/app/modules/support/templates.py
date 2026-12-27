"""Fixed answers. Used when there is no model, or when its answer cannot be trusted."""

from app.db.models import OrderStatus
from app.modules.support.delays import DelayReason
from app.modules.support.service import Facts

STATUS = {
    OrderStatus.PLACED: "Your order has been placed and is waiting for payment.",
    OrderStatus.ACCEPTED: "The restaurant is preparing your order.",
    OrderStatus.PICKED_UP: "Your order has been picked up and is on its way to you.",
    OrderStatus.DELIVERED: "Your order has been delivered.",
    OrderStatus.CANCELLED: "Your order was cancelled.",
}
REASON = {
    DelayReason.PAYMENT_PENDING: "We have not received the payment yet, so the restaurant has not started.",
    DelayReason.RESTAURANT_SLOW: "The restaurant took longer than expected to prepare it.",
    DelayReason.NO_RIDER_AVAILABLE: "It took longer than expected to find a free rider.",
    DelayReason.OFFERS_EXPIRED: "Riders we offered it to did not respond in time.",
    DelayReason.RIDER_OFFLINE: "We are not receiving location updates from the rider at the moment.",
    DelayReason.SLOW_PICKUP: "The rider took longer than expected to pick it up.",
    DelayReason.SLOW_TRANSIT: "The trip to you is taking longer than expected.",
}


def minutes(seconds: int) -> str:
    count = max(1, round(seconds / 60))
    return f"{count} minute{'' if count == 1 else 's'}"


def template_answer(facts: Facts) -> str:
    if facts.status is OrderStatus.READY:
        rider = "a rider is coming to collect it" if facts.rider_assigned else "we are finding a rider"
        parts = [f"Your order is ready and {rider}."]
    else:
        parts = [STATUS[facts.status]]
    if facts.eta_seconds:
        parts.append(f"It should reach you in about {minutes(facts.eta_seconds)}.")
    if facts.seconds_late:
        verb = "arrived" if facts.status is OrderStatus.DELIVERED else "is running"
        parts.append(f"It {verb} {minutes(facts.seconds_late)} late.")
    if facts.delay_reason in REASON:
        parts.append(REASON[facts.delay_reason])
    elif facts.eta_seconds:
        parts.append("It is not past its promised time.")
    return " ".join(parts)
