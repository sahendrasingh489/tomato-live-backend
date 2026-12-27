"""Offers: create, accept, expire. The rules and races are in docs/specs/06-dispatch.md.

Redis suggests riders; only the Postgres transactions here decide.
Lock order everywhere: order, then offer, then rider. One transaction takes at most one rider.
"""

import enum
import logging
import uuid
from collections.abc import Collection, Sequence
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Offer, OfferStatus, Order, OrderStatus, Rider, Role
from app.db.session import read_only
from app.modules.dispatch import ledger
from app.modules.dispatch.queue import RECONCILE, JobQueue
from app.modules.locations.service import NearbyRider, any_rider_near, nearest_riders, positions
from app.modules.orders.service import add_event, lock_order
from app.redis.keys import RECONCILE_TURN
from app.shared.errors import AppError
from app.shared.geo import distance_m
from app.shared.types import Point

log = logging.getLogger("app.dispatch")


class Attempt(enum.Enum):
    OFFERED = enum.auto()
    RIDER_FULL = enum.auto()
    NOT_NEEDED = enum.auto()


async def _lock_offer(db: AsyncSession, offer_id: uuid.UUID) -> tuple[Offer, bool] | None:
    """The offer, locked, and whether its time is up.

    clock_timestamp() and not now(): now() is fixed when the transaction starts, so after waiting
    for a lock it could make an expired offer look open.
    """
    row = (
        await db.execute(
            select(Offer, Offer.expires_at <= func.clock_timestamp())
            .where(Offer.id == offer_id)
            .with_for_update(of=Offer)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    return (row[0], row[1]) if row else None


async def _expire(db: AsyncSession, offer: Offer) -> None:
    offer.status = OfferStatus.EXPIRED
    offer.responded_at = func.clock_timestamp()
    await ledger.release(db, offer.rider_id)


async def accept_offer(
    db: AsyncSession, queue: JobQueue, rider_id: uuid.UUID, offer_id: uuid.UUID
) -> tuple[Offer, Order, bool]:
    """Returns the offer, the order and whether this call made the assignment."""
    too_late = False
    async with db.begin():
        order_id = await db.scalar(
            select(Offer.order_id).where(Offer.id == offer_id, Offer.rider_id == rider_id)
        )
        order = await lock_order(db, order_id) if order_id else None
        locked = await _lock_offer(db, offer_id)
        if order is None or locked is None:
            raise AppError("NOT_FOUND", "Offer not found")
        offer, overdue = locked
        if offer.status is OfferStatus.ACCEPTED:
            return offer, order, False
        if offer.status is OfferStatus.REVOKED:
            raise AppError("OFFER_REVOKED", "The order was cancelled")
        if offer.status is OfferStatus.EXPIRED:
            raise AppError("OFFER_EXPIRED", "This offer has expired")
        if overdue:
            # The expiry job has not run yet. Do its work now, and commit it before refusing.
            await _expire(db, offer)
            too_late = True
        else:
            offer.status = OfferStatus.ACCEPTED
            offer.responded_at = func.clock_timestamp()
            order.rider_id = rider_id
            order.assigned_at = func.clock_timestamp()
            add_event(db, order, "ASSIGNED", rider_id, Role.rider, {"offer_id": str(offer.id)})
    if too_late:
        await queue.add(f"dispatch:{order.id}")
        raise AppError("OFFER_EXPIRED", "This offer has expired")
    return offer, order, True


async def open_offers(db: AsyncSession, rider_id: uuid.UUID) -> list[Offer]:
    # Riders poll this all the time, so it is kept as light as possible.
    await read_only(db)
    rows = await db.scalars(
        select(Offer)
        .where(
            Offer.rider_id == rider_id,
            Offer.status == OfferStatus.PENDING,
            Offer.expires_at > func.clock_timestamp(),
        )
        .order_by(Offer.created_at)
    )
    return list(rows)


async def expired_offer_counts(db: AsyncSession, order_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = await db.execute(
        select(Offer.order_id, func.count())
        .where(Offer.order_id.in_(order_ids), Offer.status == OfferStatus.EXPIRED)
        .group_by(Offer.order_id)
    )
    return {order_id: count for order_id, count in rows}


class Dispatcher:
    """The background side: runs jobs taken from the queue."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        redis: Redis,
        queue: JobQueue,
        settings: Settings,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.redis = redis
        self.queue = queue
        self.settings = settings

    async def run_job(self, job: str) -> None:
        if job == RECONCILE:
            await self.reconcile()
            return
        kind, _, raw_id = job.partition(":")
        if kind == "dispatch":
            await self.offer_order(uuid.UUID(raw_id))
        elif kind == "expire":
            await self.expire_offer(uuid.UUID(raw_id))
        else:
            log.error("unknown job", extra={"fields": {"job": job}})

    async def offer_order(self, order_id: uuid.UUID) -> bool:
        """Offer the order to the best free rider. False if nobody was offered it."""
        async with self.sessionmaker() as db, db.begin():
            order = await db.get(Order, order_id)
            if order is None or order.status is not OrderStatus.READY or order.rider_id is not None:
                return False
            if await db.scalar(
                select(exists().where(Offer.order_id == order_id, Offer.status == OfferStatus.PENDING))
            ):
                return False
            ignored = set(
                await db.scalars(
                    select(Offer.rider_id).where(Offer.order_id == order_id, self._ignored_lately())
                )
            )

        nearby = await nearest_riders(
            self.redis,
            Point(lat=order.pickup_lat, lng=order.pickup_lng),
            self.settings.dispatch_radius_m,
            self.settings.offline_after_seconds,
        )
        if not nearby:
            return False
        # Skip full riders with one cheap read. The real check is the reservation below.
        async with self.sessionmaker() as db, db.begin():
            rows = await db.execute(
                select(Rider.user_id, Rider.capacity - Rider.load).where(
                    Rider.user_id.in_([r.id for r in nearby]), Rider.load < Rider.capacity
                )
            )
            slots = {rider_id: free for rider_id, free in rows}
            if not slots:
                return False
            batch = await self._batch_riders(db, order, slots)
            waiting_longer = await self._waiting_longer(db, order)
        if waiting_longer and await self._let_others_go_first(order, waiting_longer, slots):
            return False

        usable = [r for r in nearby if r.id in slots and r.id not in ignored]
        # Sorting is stable, so within each group the nearest still comes first.
        for rider in sorted(usable, key=lambda r: r.id not in batch):
            attempt = await self._try_offer(order_id, rider)
            if attempt is not Attempt.RIDER_FULL:
                return attempt is Attempt.OFFERED
        return False

    def _ignored_lately(self) -> ColumnElement[bool]:
        cooldown = timedelta(seconds=self.settings.reoffer_cooldown_seconds)
        return and_(
            Offer.status == OfferStatus.EXPIRED, Offer.responded_at > func.clock_timestamp() - cooldown
        )

    async def _batch_riders(
        self, db: AsyncSession, order: Order, riders: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Riders about to collect another order from this restaurant for a drop close to this one."""
        if not self.settings.batching_enabled:
            return set()
        rows = await db.execute(
            select(Order.rider_id, Order.drop_lat, Order.drop_lng).where(
                Order.rider_id.in_(riders),
                Order.status == OrderStatus.READY,
                Order.restaurant_id == order.restaurant_id,
            )
        )
        drop = Point(lat=order.drop_lat, lng=order.drop_lng)
        return {
            rider_id
            for rider_id, lat, lng in rows
            if rider_id and distance_m(drop, Point(lat=lat, lng=lng)) <= self.settings.batch_drop_distance_m
        }

    async def _waiting_longer(self, db: AsyncSession, order: Order) -> list[tuple[uuid.UUID, Point]]:
        """Waiting orders that became READY earlier, oldest first, with their pickup points.

        Orders that a rider has just ignored are left out: they may not hold up everyone else.
        """
        rows = await db.execute(
            select(Order.id, Order.pickup_lat, Order.pickup_lng)
            .where(
                Order.status == OrderStatus.READY,
                Order.rider_id.is_(None),
                Order.ready_at < order.ready_at,
                ~exists().where(
                    Offer.order_id == Order.id,
                    or_(Offer.status == OfferStatus.PENDING, self._ignored_lately()),
                ),
            )
            .order_by(Order.ready_at)
            .limit(1000)
        )
        return [(order_id, Point(lat=lat, lng=lng)) for order_id, lat, lng in rows]

    async def _let_others_go_first(
        self, order: Order, waiting_longer: list[tuple[uuid.UUID, Point]], slots: dict[uuid.UUID, int]
    ) -> bool:
        """Surge: with more waiting orders than free slots, those that waited longest are served first.

        Only orders that could use one of these riders count. Otherwise an order far away could
        block this one while a rider sits idle.
        """
        free = sum(slots.values())
        if len(waiting_longer) < free:
            return False
        riders = [p.point for p in (await positions(self.redis, slots)).values()]
        radius = self.settings.dispatch_radius_m
        ahead = [
            order_id
            for order_id, pickup in waiting_longer
            if any(distance_m(pickup, rider) <= radius for rider in riders)
        ]
        if len(ahead) < free:
            return False
        fields = {"order_id": order.id, "orders_ahead": len(ahead), "free_slots": free}
        log.info("surge: longer waits go first", extra={"fields": fields})
        # The reconciler brings this order back within seconds.
        await self.queue.add(*(f"dispatch:{i}" for i in ahead[:free]))
        return True

    async def _try_offer(self, order_id: uuid.UUID, rider: NearbyRider) -> Attempt:
        """One short transaction per rider, so no transaction ever waits while holding a rider lock."""
        offer_id = uuid.uuid4()
        timeout = self.settings.offer_timeout_seconds
        async with self.sessionmaker() as db, db.begin():
            order = await lock_order(db, order_id)
            if order is None or order.status is not OrderStatus.READY or order.rider_id is not None:
                return Attempt.NOT_NEEDED
            if await ledger.pending_offer(db, order_id):
                return Attempt.NOT_NEEDED
            if not await ledger.reserve(db, rider.id):
                return Attempt.RIDER_FULL
            db.add(
                Offer(
                    id=offer_id,
                    order_id=order_id,
                    rider_id=rider.id,
                    status=OfferStatus.PENDING,
                    distance_m=round(rider.distance_m),
                    expires_at=func.clock_timestamp() + timedelta(seconds=timeout),
                )
            )
        fields = {"order_id": order_id, "rider_id": rider.id, "distance_m": round(rider.distance_m)}
        log.info("offered", extra={"fields": fields})
        # Slightly late on purpose: an expiry job that runs early would find nothing to do.
        await self.queue.add(f"expire:{offer_id}", delay_s=timeout + 0.1)
        return Attempt.OFFERED

    async def expire_offer(self, offer_id: uuid.UUID) -> bool:
        async with self.sessionmaker() as db, db.begin():
            order_id = await db.scalar(select(Offer.order_id).where(Offer.id == offer_id))
            if order_id is None:
                return False
            await lock_order(db, order_id)
            locked = await _lock_offer(db, offer_id)
            if locked is None or locked[0].status is not OfferStatus.PENDING or not locked[1]:
                return False
            await _expire(db, locked[0])
        await self.queue.add(f"dispatch:{order_id}")
        return True

    async def reconcile_in_turn(self) -> None:
        """The periodic run: one process per interval is enough. If it dies, its turn runs out."""
        interval_ms = int(self.settings.reconcile_interval_seconds * 1000)
        # Slightly shorter than the interval, so the next run is never refused by the last turn.
        if await self.redis.set(RECONCILE_TURN, "1", nx=True, px=max(1, interval_ms * 9 // 10)):
            await self.reconcile()

    async def reconcile(self) -> None:
        """Queue any work Postgres says is unfinished: lost jobs, late timers, waiting orders."""
        async with self.sessionmaker() as db, db.begin():
            overdue = await db.scalars(
                select(Offer.id)
                .where(Offer.status == OfferStatus.PENDING, Offer.expires_at <= func.clock_timestamp())
                .limit(1000)
            )
            jobs = [f"expire:{i}" for i in overdue]
            waiting = (
                await db.execute(
                    select(Order.id, Order.pickup_lat, Order.pickup_lng)
                    .where(
                        Order.status == OrderStatus.READY,
                        Order.rider_id.is_(None),
                        ~exists().where(Offer.order_id == Order.id, Offer.status == OfferStatus.PENDING),
                    )
                    .order_by(Order.ready_at)
                )
            ).all()
        # An order with no rider in range would fail every time. Skipping it here costs almost
        # nothing, and it is queued as soon as a rider comes near.
        pickups = [Point(lat=lat, lng=lng) for _, lat, lng in waiting]
        near = await any_rider_near(self.redis, pickups, self.settings.dispatch_radius_m)
        reachable = [f"dispatch:{row[0]}" for row, ok in zip(waiting, near, strict=True) if ok]
        await self.queue.add(*jobs, *reachable[:1000])
