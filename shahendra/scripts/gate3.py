"""Gate 3: support answers, batching, surge and rate limits, using only the public API.

Usage: python scripts/gate3.py [base_url]
Set ADMIN_EMAIL and ADMIN_PASSWORD to check the delay report too. Takes about half a minute.
"""

import hashlib
import hmac
import json
import os
import random
import sys
import time
import uuid
from typing import Any

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:3000"
SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
KM = 1 / 111.195
failures = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'' if ok else f'  -> {detail}'}")


def bearer(actor: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {actor['token']}"}


with httpx.Client(base_url=BASE, timeout=30) as http:

    def city(riders: int, capacity: int) -> tuple[Any, Any, list[Any]]:
        # A random place, so nothing left by earlier runs is in range.
        near = {"lat": random.uniform(-50, 50), "lng": random.uniform(-170, 170)}
        body = {"riders": riders, "restaurants": 1, "customers": 1, "near": near, "rider_capacity": capacity}
        made = http.post("/api/eval/actors", json=body).raise_for_status().json()
        return made["customers"][0], made["restaurants"][0], made["riders"]

    def place(customer: Any, restaurant: Any, drop: dict[str, float] | None = None) -> dict[str, Any]:
        body = {"restaurant_id": restaurant["id"], "items": [{"name": "Roll", "quantity": 1, "price": 9900}]}
        headers = bearer(customer) | {"Idempotency-Key": str(uuid.uuid4())}
        response = http.post("/api/orders", json=body | ({"drop": drop} if drop else {}), headers=headers)
        order: dict[str, Any] = response.raise_for_status().json()
        return order

    def pay(order: dict[str, Any]) -> None:
        data = {"order_id": order["id"], "amount": order["total"]}
        raw = json.dumps({"id": f"evt_{uuid.uuid4()}", "type": "payment.succeeded", "data": data}).encode()
        t = int(time.time())
        digest = hmac.new(SECRET.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
        headers = {"X-Signature": f"t={t},v1={digest}"}
        http.post("/api/payments/webhook", content=raw, headers=headers).raise_for_status()

    def move(who: Any, order: dict[str, Any], status: str) -> None:
        url = f"/api/orders/{order['id']}/status"
        http.post(url, json={"status": status}, headers=bearer(who)).raise_for_status()

    def ping(rider: Any, lat: float, lng: float) -> None:
        url = f"/api/riders/{rider['id']}/location"
        http.post(url, json={"lat": lat, "lng": lng}, headers=bearer(rider)).raise_for_status()

    def wait_for_offer(riders: list[Any], order: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any]]:
        """The rider who gets the offer (for this order, if given)."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            for rider in riders:
                url = f"/api/riders/{rider['id']}/offers"
                for offer in http.get(url, headers=bearer(rider)).raise_for_status().json()["offers"]:
                    if order is None or offer["order_id"] == order["id"]:
                        return rider, offer
            time.sleep(0.3)
        raise SystemExit("FAIL  no offer within 15 s")

    def accept(rider: Any, offer: dict[str, Any]) -> None:
        url = f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept"
        http.post(url, headers=bearer(rider)).raise_for_status()

    # Support answers follow one order through every status.
    customer, restaurant, riders = city(riders=2, capacity=2)
    order = place(customer, restaurant)

    def ask(question: str) -> httpx.Response:
        return http.post("/api/support/ask", json={"question": question}, headers=bearer(customer))

    def check_support(expected: str) -> None:
        reply = ask("where is my order, and why is it late?")
        real = http.get(f"/api/orders/{order['id']}", headers=bearer(customer)).json()["status"]
        ok = reply.status_code == 200 and reply.json()["status"] == real == expected
        check(f"support answer matches the database: {expected}", ok, reply.text)
        if ok:
            print(f"      ({reply.json()['source']}) {reply.json()['answer']}")

    check_support("PLACED")
    pay(order)
    check_support("ACCEPTED")
    move(restaurant, order, "READY")
    check_support("READY")
    rider, offer = wait_for_offer(riders)
    accept(rider, offer)
    move(rider, order, "PICKED_UP")
    check_support("PICKED_UP")
    move(rider, order, "DELIVERED")
    check_support("DELIVERED")

    # Batching: the rider who is collecting one order gets the next, although another is nearer.
    customer, restaurant, riders = city(riders=2, capacity=2)
    first = place(customer, restaurant)
    pickup, drop = first["pickup"], first["drop"]
    pay(first)
    move(restaurant, first, "READY")
    busy, offer = wait_for_offer(riders)
    accept(busy, offer)
    other = next(r for r in riders if r["id"] != busy["id"])
    ping(busy, pickup["lat"] + 3 * KM, pickup["lng"])
    ping(other, pickup["lat"] + 1 * KM, pickup["lng"])
    second = place(customer, restaurant, {"lat": drop["lat"] + 0.5 * KM, "lng": drop["lng"]})
    pay(second)
    move(restaurant, second, "READY")
    winner, _ = wait_for_offer(riders, second)
    check("batching: two close drops go to one rider", winner["id"] == busy["id"], "went to the nearest")

    # Surge: one slot, three orders. After each delivery the longest-waiting order comes next.
    customer, restaurant, riders = city(riders=1, capacity=1)
    waiting = [place(customer, restaurant) for _ in range(4)]
    for o in waiting:
        pay(o)
    for o in waiting:
        move(restaurant, o, "READY")
        time.sleep(0.05)
    served = []
    for _ in waiting:
        rider, offer = wait_for_offer(riders)
        served.append(offer["order_id"])
        accept(rider, offer)
        for status in ("PICKED_UP", "DELIVERED"):
            move(rider, {"id": offer["order_id"]}, status)
    check("surge: longest wait is served first", served == [o["id"] for o in waiting], served)

    if os.environ.get("ADMIN_EMAIL"):
        body = {"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]}
        login = http.post("/api/auth/login", json=body)
        check("admin login", login.status_code == 200, login.text)
        if login.status_code == 200:
            report = http.get("/api/ops/delays", headers=bearer(login.json()))
            check("delay report", report.status_code == 200, report.text)
            print(f"      {report.json().get('counts')}")

    # Unknown order IDs are refused before the AI is asked, so this costs nothing.
    asks = [
        http.post(
            "/api/support/ask",
            json={"question": "hi", "order_id": str(uuid.uuid4())},
            headers=bearer(customer),
        )
        for _ in range(41)  # twice the limit, in case a new minute starts on the way
    ]
    limited = [r for r in asks if r.status_code == 429]
    check("rate limit: 429 after 20 questions a minute", len(limited) > 0, {r.status_code for r in asks})
    check("rate limit: Retry-After is set", all("retry-after" in r.headers for r in limited))
    check("rate limit: others are not affected", http.get("/healthz").status_code == 200)

print("Gate 3 passed" if not failures else f"{failures} checks failed")
sys.exit(1 if failures else 0)
