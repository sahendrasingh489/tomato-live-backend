"""Gate 1: a paid order reaches READY, using only the public API.

Usage: python scripts/gate1.py [base_url]
"""

import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from typing import Any

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:3000"
SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
failures = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'' if ok else f'  -> {detail}'}")


def bearer(actor: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {actor['token']}"}


with httpx.Client(base_url=BASE, timeout=30) as http:

    def webhook(event: dict[str, Any], *, secret: str = SECRET, age: int = 0) -> httpx.Response:
        raw, t = json.dumps(event).encode(), int(time.time()) - age
        digest = hmac.new(secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
        return http.post("/api/payments/webhook", content=raw, headers={"X-Signature": f"t={t},v1={digest}"})

    r = http.get("/healthz")
    check("healthy", r.status_code == 200, r.text)
    check("/docs loads", http.get("/docs").status_code == 200)

    near = {"lat": 28.6, "lng": 77.2}
    actors = http.post(
        "/api/eval/actors", json={"riders": 1, "restaurants": 1, "customers": 1, "near": near}
    ).json()
    customer, restaurant = actors["customers"][0], actors["restaurants"][0]

    body = {"restaurant_id": restaurant["id"], "items": [{"name": "Roll", "quantity": 2, "price": 12500}]}
    headers = bearer(customer) | {"Idempotency-Key": str(uuid.uuid4())}
    first, second = (http.post("/api/orders", json=body, headers=headers) for _ in range(2))
    order = first.json()
    check("order created", first.status_code == 201 and order["status"] == "PLACED", first.text)
    check("same key gives same order", second.json().get("id") == order["id"], second.text)

    def set_status(status: str) -> httpx.Response:
        return http.post(
            f"/api/orders/{order['id']}/status", json={"status": status}, headers=bearer(restaurant)
        )

    check("READY before payment refused", set_status("READY").status_code == 409)

    data = {"order_id": order["id"], "amount": order["total"]}
    event = {"id": f"evt_{uuid.uuid4()}", "type": "payment.succeeded", "data": data}
    check("forged webhook refused", webhook(event, secret="whsec_forged").status_code == 401)
    check("stale webhook refused", webhook(event, age=600).status_code == 401)
    r = webhook(event)
    check("valid webhook accepted", r.status_code == 200, r.text)
    check("repeated webhook has no effect", webhook(event).json().get("duplicate") is True)

    r = http.get(f"/api/orders/{order['id']}", headers=bearer(customer))
    check("order ACCEPTED after payment", r.json()["status"] == "ACCEPTED", r.text)
    r = set_status("READY")
    check("order READY", r.status_code == 200 and r.json()["status"] == "READY", r.text)

print("Gate 1 passed" if not failures else f"{failures} checks failed")
sys.exit(1 if failures else 0)
