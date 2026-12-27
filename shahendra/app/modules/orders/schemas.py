import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from app.db.models import Order, OrderStatus
from app.shared.types import Point, StrictBody, Text

Quantity = Annotated[int, Field(ge=1, le=100)]


class MenuOrderItem(StrictBody):
    menu_item_id: uuid.UUID
    quantity: Quantity = 1


class AdhocOrderItem(StrictBody):
    """Only for restaurants made by the test hook."""

    name: Text
    quantity: Quantity = 1
    price: Annotated[int, Field(ge=0, le=100_000_000, description="Paise per unit")]


class CreateOrderBody(StrictBody):
    restaurant_id: uuid.UUID
    items: Annotated[list[MenuOrderItem | AdhocOrderItem], Field(min_length=1, max_length=50)]
    drop: Point | None = Field(default=None, description="Defaults to the customer's saved address")


class StatusBody(StrictBody):
    status: OrderStatus
    reason: Text | None = None


class OrderItemOut(BaseModel):
    name: str
    quantity: int
    unit_price: int


class OrderOut(BaseModel):
    id: uuid.UUID
    status: OrderStatus
    total: int = Field(description="Integer paise")
    currency: str = "INR"
    customer_id: uuid.UUID
    restaurant_id: uuid.UUID
    rider_id: uuid.UUID | None
    items: list[OrderItemOut]
    pickup: Point
    drop: Point
    eta_seconds: int | None = Field(description="Null before payment and after cancellation")
    promised_at: datetime | None
    ready_at: datetime | None
    refund_due: bool
    cancel_reason: str | None
    created_at: datetime


class OrderListOut(BaseModel):
    orders: list[OrderOut]
    next_cursor: str | None


def order_out(order: Order, eta_seconds: int | None) -> OrderOut:
    return OrderOut(
        id=order.id,
        status=order.status,
        total=order.total,
        customer_id=order.customer_id,
        restaurant_id=order.restaurant_id,
        rider_id=order.rider_id,
        items=[OrderItemOut(**item) for item in order.items],
        pickup=Point(lat=order.pickup_lat, lng=order.pickup_lng),
        drop=Point(lat=order.drop_lat, lng=order.drop_lng),
        eta_seconds=eta_seconds,
        promised_at=order.promised_at,
        ready_at=order.ready_at,
        refund_due=order.refund_due,
        cancel_reason=order.cancel_reason,
        created_at=order.created_at,
    )
