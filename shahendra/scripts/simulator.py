"""Simulate a busy city through the public API and check the promises.

  python scripts/simulator.py                                   200 orders, 100 riders, 1 minute
  python scripts/simulator.py --orders 300 --minutes 2          like the grader's test
  python scripts/simulator.py --url https://... --orders 300 --minutes 2

Riders move, poll offers, accept most, ignore some and sometimes accept too late.
Exits with 1 if an order had two riders, a rider went over capacity, or an order was not delivered.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import random
import statistics
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:3000")
parser.add_argument("--orders", type=int, default=200)
parser.add_argument("--riders", type=int, default=100)
parser.add_argument("--minutes", type=float, default=1)
parser.add_argument("--ignore", type=float, default=0.1, help="share of offers a rider ignores")
parser.add_argument("--watch", type=int, default=10, help="orders followed through the live stream")
args = parser.parse_args()

SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
CAPACITY = 2
OFFER_SECONDS = 30
# Random place, so riders and orders left by earlier runs are out of range.
NEAR = {"lat": random.uniform(-50, 50), "lng": random.uniform(-170, 170)}

made_at: dict[str, float] = {}  # when the server made the first offer
seen_at: dict[str, float] = {}  # when a simulated rider saw it
winners: defaultdict[str, set[str]] = defaultdict(set)
delivered: set[str] = set()
problems: list[str] = []
counts: defaultdict[str, int] = defaultdict(int)
stream_events: defaultdict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)


def auth(actor: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {actor['token']}"}


def note(response: httpx.Response, *expected: int) -> httpx.Response:
    counts[f"HTTP {response.status_code}"] += 1
    if response.status_code not in expected:
        problems.append(f"{response.request.method} {response.request.url.path}: {response.text[:200]}")
    return response


async def place_order(http: httpx.AsyncClient, customer: Any, restaurant: Any, delay: float) -> None:
    await asyncio.sleep(delay)
    items = [{"name": "Thali", "quantity": random.randint(1, 3), "price": 15000}]
    body = {"restaurant_id": restaurant["id"], "items": items}
    headers = auth(customer) | {"Idempotency-Key": str(uuid.uuid4())}
    order = note(await http.post("/api/orders", json=body, headers=headers), 201).json()

    data = {"order_id": order["id"], "amount": order["total"]}
    raw = json.dumps({"id": f"evt_{uuid.uuid4()}", "type": "payment.succeeded", "data": data}).encode()
    t = int(time.time())
    digest = hmac.new(SECRET.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    note(
        await http.post("/api/payments/webhook", content=raw, headers={"X-Signature": f"t={t},v1={digest}"}),
        200,
    )
    if len(stream_events) < args.watch:
        stream_events[order["id"]] = []
        watchers.append(asyncio.create_task(watch(http, customer, order["id"])))
    url = f"/api/orders/{order['id']}/status"
    note(await http.post(url, json={"status": "READY"}, headers=auth(restaurant)), 200)


watchers: list[asyncio.Task[None]] = []


async def watch(http: httpx.AsyncClient, customer: Any, order_id: str) -> None:
    name = ""
    url = f"/api/orders/{order_id}/track"
    async with http.stream("GET", url, headers=auth(customer), timeout=60) as response:
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                stream_events[order_id].append((name, json.loads(line[6:])))


async def ride(http: httpx.AsyncClient, rider: Any) -> None:
    position = {k: v + random.uniform(-0.015, 0.015) for k, v in NEAR.items()}
    base = f"/api/riders/{rider['id']}"
    active: set[str] = set()
    ignored: set[str] = set()
    trips: set[asyncio.Task[None]] = set()

    def finished(trip: asyncio.Task[None]) -> None:
        trips.discard(trip)
        if not trip.cancelled() and (error := trip.exception()):
            problems.append(f"trip failed: {error!r}")

    async def deliver(order: dict[str, Any]) -> None:
        for target, status in (("pickup", "PICKED_UP"), ("drop", "DELIVERED")):
            for _ in range(3):
                await asyncio.sleep(random.uniform(0.7, 1.5))
                for k in position:
                    position[k] += (order[target][k] - position[k]) / 2
                note(await http.post(f"{base}/location", json=position, headers=auth(rider)), 200)
            url = f"/api/orders/{order['id']}/status"
            if status == "DELIVERED":
                active.discard(order["id"])  # before the call: the server frees the slot during it
            note(await http.post(url, json={"status": status}, headers=auth(rider)), 200)
        delivered.add(order["id"])

    async def accept(offer: dict[str, Any], wait: float) -> None:
        await asyncio.sleep(wait)
        response = await http.post(f"{base}/offers/{offer['offer_id']}/accept", headers=auth(rider))
        note(response, 200, 409)
        if response.status_code != 200:
            counts["late accepts refused"] += 1
            return
        if wait > 30:
            problems.append(f"accept after {wait:.0f} s succeeded")
        order = response.json()["order"]
        winners[order["id"]].add(rider["id"])
        active.add(order["id"])
        if len(active) > CAPACITY:
            problems.append(f"rider {rider['id']} holds {len(active)} orders")
        await deliver(order)

    last_ping = 0.0
    await asyncio.sleep(random.random())
    try:
        while len(delivered) < args.orders:
            if time.monotonic() - last_ping >= 5:
                last_ping = time.monotonic()
                note(await http.post(f"{base}/location", json=position, headers=auth(rider)), 200)
            offers = note(await http.get(f"{base}/offers", headers=auth(rider)), 200).json()["offers"]
            for offer in offers:
                made = datetime.fromisoformat(offer["expires_at"]).timestamp() - OFFER_SECONDS
                made_at.setdefault(offer["order_id"], made)
                seen_at.setdefault(offer["order_id"], time.time())
                if offer["offer_id"] in ignored:
                    continue
                ignored.add(offer["offer_id"])  # decide once per offer
                ignores = random.random() < args.ignore
                trip = asyncio.create_task(accept(offer, 31 if ignores else random.uniform(0, 1)))
                trips.add(trip)
                trip.add_done_callback(finished)
            await asyncio.sleep(1)
    finally:
        for trip in trips:
            trip.cancel()


def report(final: dict[str, dict[str, Any]], elapsed: float) -> None:
    for order_id, riders in winners.items():
        if len(riders) > 1:
            problems.append(f"order {order_id} was accepted by {len(riders)} riders")
        if final[order_id]["rider_id"] not in riders:
            problems.append(f"order {order_id} belongs to a rider who did not accept it")
    unfinished = [i for i, o in final.items() if o["status"] != "DELIVERED"]
    if unfinished:
        problems.append(f"{len(unfinished)} orders were not delivered")
    if len(final) != args.orders:
        problems.append(f"only {len(final)} of {args.orders} orders were placed")
    for order_id, events in stream_events.items():
        names = [name for name, _ in events]
        if not events or names[0] != "snapshot" or events[-1][1].get("status") != "DELIVERED":
            problems.append(f"stream for {order_id} was incomplete: {names}")
        if "location" not in names:
            problems.append(f"stream for {order_id} had no rider location")

    print(f"\n{len(final) - len(unfinished)}/{args.orders} delivered in {elapsed:.0f} s")
    ready = {i: datetime.fromisoformat(o["ready_at"]).timestamp() for i, o in final.items() if o["ready_at"]}
    for label, times in (("made by the server", made_at), ("seen by a rider here", seen_at)):
        waits = sorted(times[i] - ready[i] for i in times if i in ready)
        if len(waits) > 1:
            cuts = statistics.quantiles(waits, n=20)
            numbers = f"p50 {cuts[9]:.2f} s, p95 {cuts[18]:.2f} s, max {waits[-1]:.2f} s"
            print(f"READY to first offer {label}: {numbers}")
    print("  'made' uses the server's clock, but knows only offers a rider here saw before they expired.")
    print("  'seen' adds polling and this busy simulator's own delays.")
    print(f"live streams followed: {len(stream_events)}")
    for key, value in sorted(counts.items()):
        print(f"{key}: {value}")
    print(f"\n{'FAILED' if problems else 'OK: no double assignment, no rider over capacity'}")
    for problem in problems[:20]:
        print(" -", problem)


async def main() -> None:
    limits = httpx.Limits(max_connections=300, max_keepalive_connections=300)
    async with httpx.AsyncClient(base_url=args.url, timeout=30, limits=limits) as http:
        body = {"riders": args.riders, "restaurants": 10, "customers": 50, "near": NEAR}
        actors = note(
            await http.post("/api/eval/actors", json=body | {"rider_capacity": CAPACITY}), 200
        ).json()
        started = time.monotonic()
        placing = [
            place_order(
                http,
                random.choice(actors["customers"]),
                random.choice(actors["restaurants"]),
                random.uniform(0, args.minutes * 60),
            )
            for _ in range(args.orders)
        ]
        riding = [ride(http, r) for r in actors["riders"]]
        try:
            async with asyncio.timeout(args.minutes * 60 + 120):
                await asyncio.gather(*placing, *riding)
        except TimeoutError:
            problems.append("timed out")
        except httpx.HTTPError as error:
            problems.append(f"request failed: {error!r}")
        elapsed = time.monotonic() - started
        await asyncio.wait(watchers, timeout=5) if watchers else None

        login = {c["id"]: c for c in actors["customers"]}
        final: dict[str, dict[str, Any]] = {}
        for customer in login.values():
            cursor = None
            while True:
                params = {"limit": 100} | ({"cursor": cursor} if cursor else {})
                page = (await http.get("/api/orders", params=params, headers=auth(customer))).json()
                final |= {o["id"]: o for o in page["orders"]}
                cursor = page["next_cursor"]
                if not cursor:
                    break
    report(final, elapsed)


asyncio.run(main())
sys.exit(1 if problems else 0)
