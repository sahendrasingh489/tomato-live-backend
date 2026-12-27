import logging
import uuid
from collections import Counter
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from app.db.models import OrderStatus, Role
from app.db.session import SessionDep
from app.modules.auth.security import Principal, require
from app.modules.orders.service import get_order, late_orders, latest_order
from app.modules.support.delays import DelayReason
from app.modules.support.service import Facts, load_facts
from app.modules.support.templates import template_answer
from app.redis.client import RedisDep
from app.shared.errors import AppError, error_docs
from app.shared.types import StrictBody, no_nul

if TYPE_CHECKING:
    from app.modules.support.assistant import Assistant

router = APIRouter(prefix="/api", tags=["support and ops"], responses=error_docs(401, 403))
log = logging.getLogger("app.support")

SCAN_LIMIT = 5000


class AskBody(StrictBody):
    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
        AfterValidator(no_nul),
    ]
    order_id: uuid.UUID | None = Field(
        default=None, description="Defaults to your latest active order, or else your latest order"
    )


class AskOut(BaseModel):
    answer: str
    order_id: uuid.UUID
    status: OrderStatus
    eta_seconds: int | None
    delay_reason: DelayReason
    source: Literal["llm", "template"]


@router.post("/support/ask", responses=error_docs(404))
async def ask(
    body: AskBody,
    request: Request,
    redis: RedisDep,
    user: Annotated[Principal, Depends(require(Role.customer))],
) -> AskOut:
    """Ask about your own order. Status, ETA and delay reason always come from the database."""
    state = request.app.state
    async with state.sessionmaker() as db:
        order_id = body.order_id or await latest_order(db, user.id)
    if order_id is None:
        raise AppError("NOT_FOUND", "You have no orders yet")

    async def read_facts() -> Facts:
        # A new session each time: always fresh, and no connection is held while the model thinks.
        async with state.sessionmaker() as db:
            order = await get_order(db, user, order_id)
            return (await load_facts(db, redis, [order], state.settings.offline_after_seconds))[0]

    facts = await read_facts()  # also checks that this is the customer's order
    assistant: Assistant | None = state.assistant
    reply = await assistant.answer(body.question, read_facts) if assistant else None
    if assistant:
        facts = await read_facts()  # the order may have moved on in the meantime
    if reply and reply.claimed_status is not facts.status:
        fields = {"order_id": order_id, "claimed": reply.claimed_status, "actual": facts.status}
        log.warning("model claimed a different status", extra={"fields": fields})
        reply = None
    return AskOut(
        answer=reply.answer.strip() if reply else template_answer(facts),
        order_id=order_id,
        status=facts.status,
        eta_seconds=facts.eta_seconds,
        delay_reason=facts.delay_reason,
        source="llm" if reply else "template",
    )


class LateOrder(BaseModel):
    order_id: uuid.UUID
    restaurant_id: uuid.UUID
    rider_id: uuid.UUID | None
    status: OrderStatus
    reason: DelayReason
    seconds_late: int = Field(description="0 for unpaid orders, which have no promised time")
    promised_at: datetime | None


class DelaysOut(BaseModel):
    counts: dict[DelayReason, int]
    orders: list[LateOrder]
    truncated: bool = Field(description=f"True if there were more than {SCAN_LIMIT} late orders")


@router.get("/ops/delays", dependencies=[Depends(require(Role.admin))])
async def delays(
    request: Request,
    db: SessionDep,
    redis: RedisDep,
    hours: Annotated[int, Query(ge=1, le=168, description="Orders placed in the last n hours")] = 24,
    limit: Annotated[int, Query(ge=1, le=500, description="Orders listed; counts cover all")] = 100,
) -> DelaysOut:
    """Late orders with the main reason for each, latest first."""
    found = await late_orders(db, hours, SCAN_LIMIT + 1)
    orders = found[:SCAN_LIMIT]
    facts = await load_facts(db, redis, orders, request.app.state.settings.offline_after_seconds)
    late = [
        LateOrder(
            order_id=o.id,
            restaurant_id=o.restaurant_id,
            rider_id=o.rider_id,
            status=o.status,
            reason=f.delay_reason,
            seconds_late=f.seconds_late,
            promised_at=o.promised_at,
        )
        for o, f in zip(orders, facts, strict=True)
        if f.delay_reason is not DelayReason.NOT_LATE
    ]
    return DelaysOut(
        counts=dict(Counter(o.reason for o in late)),
        orders=late[:limit],
        truncated=len(found) > SCAN_LIMIT,
    )
