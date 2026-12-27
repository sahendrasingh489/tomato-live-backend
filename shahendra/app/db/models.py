import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    MetaData,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Role(enum.StrEnum):
    customer = "customer"
    restaurant = "restaurant"
    rider = "rider"
    admin = "admin"


class OrderStatus(enum.StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class OfferStatus(enum.StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012
        datetime: DateTime(timezone=True),
        str: Text,
        dict[str, Any]: JSONB,
        list[dict[str, Any]]: JSONB,
        Role: Enum(Role, name="role"),
        OrderStatus: Enum(OrderStatus, name="order_status"),
        OfferStatus: Enum(OfferStatus, name="offer_status"),
    }


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    role: Mapped[Role]
    email: Mapped[str] = mapped_column(unique=True)
    # Null for test-hook accounts, which can only use the token they were given.
    password_hash: Mapped[str | None]
    name: Mapped[str]
    lat: Mapped[float | None]
    lng: Mapped[float | None]
    allow_adhoc_items: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Rider(Base):
    __tablename__ = "riders"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="capacity_positive"),
        CheckConstraint("load >= 0 AND load <= capacity", name="load_within_capacity"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    capacity: Mapped[int] = mapped_column(server_default=text("2"))
    # Open offers + undelivered assigned orders.
    load: Mapped[int] = mapped_column(server_default=text("0"))


class MenuItem(Base):
    __tablename__ = "menu_items"
    __table_args__ = (CheckConstraint("price >= 0", name="price_not_negative"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    restaurant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str]
    price: Mapped[int]
    available: Mapped[bool] = mapped_column(server_default=text("true"))


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    rider_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("riders.user_id"))
    status: Mapped[OrderStatus] = mapped_column(server_default=OrderStatus.PLACED.value)
    items: Mapped[list[dict[str, Any]]]
    # Integer paise.
    total: Mapped[int] = mapped_column(BigInteger)
    pickup_lat: Mapped[float]
    pickup_lng: Mapped[float]
    drop_lat: Mapped[float]
    drop_lng: Mapped[float]
    idempotency_key: Mapped[str]
    request_hash: Mapped[str]
    promised_at: Mapped[datetime | None]
    paid_at: Mapped[datetime | None]
    accepted_at: Mapped[datetime | None]
    ready_at: Mapped[datetime | None]
    assigned_at: Mapped[datetime | None]
    picked_up_at: Mapped[datetime | None]
    delivered_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancelled_by: Mapped[str | None]
    cancel_reason: Mapped[str | None]
    refund_due: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status NOT IN ('PICKED_UP', 'DELIVERED') OR rider_id IS NOT NULL", name="rider_before_pickup"
        ),
        Index("uq_orders_idempotency", "customer_id", "idempotency_key", unique=True),
        Index(
            "ix_orders_waiting", "ready_at", postgresql_where=text("status = 'READY' AND rider_id IS NULL")
        ),
        Index(
            "ix_orders_rider_active", "rider_id", postgresql_where=text("status IN ('READY', 'PICKED_UP')")
        ),
        Index("ix_orders_customer", "customer_id", "created_at", "id"),
        Index("ix_orders_restaurant", "restaurant_id", "created_at", "id"),
    )


class Offer(Base):
    __tablename__ = "offers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    rider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("riders.user_id"))
    status: Mapped[OfferStatus] = mapped_column(server_default=OfferStatus.PENDING.value)
    distance_m: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    responded_at: Mapped[datetime | None]

    __table_args__ = (
        Index("ix_offers_order", "order_id"),
        Index("uq_offers_one_pending", "order_id", unique=True, postgresql_where=text("status = 'PENDING'")),
        Index(
            "uq_offers_one_accepted", "order_id", unique=True, postgresql_where=text("status = 'ACCEPTED'")
        ),
        Index("ix_offers_rider_pending", "rider_id", postgresql_where=text("status = 'PENDING'")),
        Index("ix_offers_pending_expiry", "expires_at", postgresql_where=text("status = 'PENDING'")),
    )


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    # The provider's event ID. Being the primary key makes processing happen once.
    id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    type: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())


class OrderEvent(Base):
    __tablename__ = "order_events"
    __table_args__ = (Index("ix_order_events_order", "order_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    type: Mapped[str]
    actor_id: Mapped[uuid.UUID | None]
    actor_role: Mapped[str]
    data: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
