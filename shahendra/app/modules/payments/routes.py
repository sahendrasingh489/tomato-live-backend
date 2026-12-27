import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import PaymentEvent
from app.db.session import SessionDep
from app.modules.dispatch.queue import QueueDep
from app.modules.orders.effects import order_changed
from app.modules.orders.service import lock_order, mark_paid
from app.modules.payments.signature import verify
from app.redis.client import RedisDep
from app.shared.errors import AppError, error_docs
from app.shared.types import Text

router = APIRouter(prefix="/api/payments", tags=["payments"])


class EventEnvelope(BaseModel):
    id: Text
    type: Text


class PaymentData(BaseModel):
    order_id: Text
    amount: Annotated[int, Field(description="Same unit as the order total: paise")]


class PaymentSucceeded(EventEnvelope):
    data: PaymentData


class WebhookOut(BaseModel):
    received: bool = True
    duplicate: bool = False


def _parse[T: BaseModel](model: type[T], raw: bytes) -> T:
    try:
        return model.model_validate_json(raw)
    except ValidationError as err:
        details = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in err.errors()]
        raise AppError("VALIDATION_ERROR", "Event is invalid", details) from None


# The route reads raw bytes, so FastAPI cannot see the body model. Describe it by hand.
_BODY_DOCS: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["id", "type", "data"],
                    "properties": {
                        "id": {"type": "string"},
                        "type": {"type": "string", "example": "payment.succeeded"},
                        "data": {
                            "type": "object",
                            "required": ["order_id", "amount"],
                            "properties": {
                                "order_id": {"type": "string", "format": "uuid"},
                                "amount": {"type": "integer", "description": "Paise"},
                            },
                        },
                    },
                }
            }
        },
    }
}


@router.post("/webhook", responses=error_docs(400, 401, 404, 422), openapi_extra=_BODY_DOCS)
async def payment_webhook(
    request: Request,
    db: SessionDep,
    redis: RedisDep,
    queue: QueueDep,
    x_signature: Annotated[
        str | None, Header(description='t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>')
    ] = None,
) -> WebhookOut:
    raw = await request.body()
    verify(request.app.state.settings.payment_webhook_secret, x_signature, raw)

    envelope = _parse(EventEnvelope, raw)
    if envelope.type != "payment.succeeded":
        return WebhookOut()
    event = _parse(PaymentSucceeded, raw)
    try:
        order_id = uuid.UUID(event.data.order_id)
    except ValueError:
        raise AppError("NOT_FOUND", "Order not found") from None

    async with db.begin():
        if await db.get(PaymentEvent, event.id):
            return WebhookOut(duplicate=True)
        order = await lock_order(db, order_id)
        if order is None:
            raise AppError("NOT_FOUND", "Order not found")
        if event.data.amount != order.total:
            # Raising rolls back, so a corrected event with the same ID can still be processed.
            raise AppError("AMOUNT_MISMATCH", "Amount does not match the order total")
        recorded = await db.scalar(
            pg_insert(PaymentEvent)
            .values(id=event.id, order_id=order.id, amount=event.data.amount, type=event.type)
            .on_conflict_do_nothing(index_elements=[PaymentEvent.id])
            .returning(PaymentEvent.id)
        )
        if recorded is None:
            return WebhookOut(duplicate=True)
        accepted = mark_paid(db, order, event.id)
    if accepted:
        await order_changed(redis, queue, order)
    return WebhookOut()
