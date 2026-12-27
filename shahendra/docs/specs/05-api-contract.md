# 05: API contract

Endpoints marked ★ are fixed by the brief. Do not rename them or their fields.

All endpoints use `Authorization: Bearer <jwt>` except register, login, the webhook, the test hook, `/docs` and `/healthz`.

## Errors

```json
{"error": {"code": "ILLEGAL_TRANSITION", "message": "Order cannot go from PLACED to READY", "details": [], "request_id": "..."}}
```

| HTTP | Codes |
|---|---|
| 400 | `VALIDATION_ERROR`, `IDEMPOTENCY_KEY_REQUIRED` |
| 401 | `UNAUTHENTICATED`, `INVALID_CREDENTIALS`, `INVALID_SIGNATURE`, `STALE_SIGNATURE` |
| 403 | `FORBIDDEN` |
| 404 | `NOT_FOUND` |
| 405 | `METHOD_NOT_ALLOWED` |
| 409 | `EMAIL_TAKEN`, `ILLEGAL_TRANSITION`, `PAYMENT_REQUIRED`, `RIDER_NOT_ASSIGNED`, `OFFER_EXPIRED`, `OFFER_REVOKED` |
| 422 | `IDEMPOTENCY_KEY_REUSED`, `AMOUNT_MISMATCH` |
| 429 | `RATE_LIMITED` |
| 500, 503 | `INTERNAL`, `UNAVAILABLE` |

## Auth

- `POST /api/auth/register`: `{role, name, email, password, lat?, lng?, capacity?}`. Role is customer, restaurant or rider. Location is required for restaurants.
- `POST /api/auth/login`: `{email, password}` returns `{token, user}`.
- `GET /api/auth/me`: the caller's `id`, `role`, `name`, `email`, `lat`, `lng`.

## Orders

### ★ POST /api/orders (customer)

Requires the `Idempotency-Key` header. The brief does not define this body, so it is our design (open question Q1).

```json
{
  "restaurant_id": "uuid",
  "items": [{"menu_item_id": "uuid", "quantity": 2}],
  "drop": {"lat": 28.61, "lng": 77.21}
}
```

- `drop` is optional and defaults to the customer's saved address. If there is none, 400.
- Prices come from the menu, never from the client.
- **Test-hook restaurants only:** items may be `{"name", "quantity", "price"}`, because the hook returns no menu. Real restaurants reject this.
- Returns 201. A replay returns 200, the original order and `Idempotent-Replayed: true`.

### Order JSON

```json
{
  "id": "uuid", "status": "READY", "total": 25000, "currency": "INR",
  "customer_id": "uuid", "restaurant_id": "uuid", "rider_id": null,
  "items": [{"name": "Paneer Roll", "quantity": 2, "unit_price": 12500}],
  "pickup": {"lat": 28.6, "lng": 77.2}, "drop": {"lat": 28.61, "lng": 77.21},
  "eta_seconds": 900, "promised_at": "...", "ready_at": "...", "refund_due": false,
  "cancel_reason": null, "created_at": "..."
}
```

### Others

- ★ `GET /api/orders/:id`: the order's customer, restaurant, assigned rider, or admin.
- ★ `POST /api/orders/:id/status`: `{"status": "READY", "reason": "optional"}` returns the order. Rules are in [03](03-data-model.md#order-state-machine).
- `GET /api/orders`: the caller's own orders, newest first, with a cursor.
- `GET /api/restaurants?lat&lng`: up to 30 restaurants that can deliver there, nearest first: `id`, `name`, `lat`, `lng`, `distance_m`.
- `GET /api/restaurants/:id/menu` and `POST /api/restaurants/:id/menu` (that restaurant).

### ★ GET /api/orders/:id/track (SSE)

Accepts the bearer header, or `?token=` because browser `EventSource` cannot set headers. The query token is removed from logs.

| Event | Data |
|---|---|
| `snapshot` | `{order_id, status, rider_id, rider: {id, lat, lng, seen_at} or null, eta_seconds, eta_at, at}` |
| `status` | Same fields as `snapshot`; also sent when a rider is assigned |
| `location` | `{order_id, lat, lng, eta_seconds, eta_at, at}` |

A comment line is sent every 15 seconds as a heartbeat. The server closes the stream after DELIVERED or CANCELLED.

## Riders

- ★ `POST /api/riders/:id/location`: `{lat, lng}` returns `{"ok": true}`. Extra fields are ignored; the server's clock decides when the rider was last seen.
- ★ `GET /api/riders/:id/offers`: returns `{"offers": [{"offer_id", "order_id", "expires_at", "distance_m"}]}`. Only open, unexpired offers. The last two fields are additions to the required shape.
- ★ `POST /api/riders/:id/offers/:offerId/accept`: returns `{offer_id, order_id, status: "ACCEPTED", order}`. Another rider's offer gives 404.

## Payments

### ★ POST /api/payments/webhook

Header `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`.

```json
{"id": "evt_1", "type": "payment.succeeded", "data": {"order_id": "uuid", "amount": 25000}}
```

Checks run in this order. `amount` uses the same unit as `total`.

| Case | Response | Effect |
|---|---|---|
| Missing or wrong signature | 401 | None |
| Timestamp more than 300 seconds off | 401 | None |
| Malformed body | 400 | None |
| Event ID seen before | 200 `{"received": true, "duplicate": true}` | None |
| Other event type | 200 | Ignored |
| Unknown order | 404 | None |
| Amount differs | 422 | None; the event ID is not used up |
| Order CANCELLED | 200 | Payment recorded, `refund_due` set |
| Order already paid | 200 | Event recorded, order unchanged |
| Valid | 200 `{"received": true}` | PLACED → ACCEPTED |

## Support and ops

- `POST /api/support/ask` (customer): `{"question": "why is it late?", "order_id": "optional"}`. Without an ID it uses the customer's latest active order, or the latest order if none is active.

```json
{"answer": "...", "order_id": "uuid", "status": "READY", "eta_seconds": 900, "delay_reason": "NO_RIDER_AVAILABLE", "source": "llm"}
```

`source` is `llm` or `template`.

`delay_reason` is `NOT_LATE` for orders that are on time or cancelled. The question may have up to 500 characters. Another customer's order gives 403.

- `GET /api/ops/delays?hours=24&limit=100` (admin): orders placed in the last `hours` that are late or stuck unpaid, newest first. `counts` covers all of them, `orders` lists at most `limit`.

```json
{"counts": {"RESTAURANT_SLOW": 3}, "orders": [{"order_id": "uuid", "restaurant_id": "uuid", "rider_id": null, "status": "ACCEPTED", "reason": "RESTAURANT_SLOW", "seconds_late": 420, "promised_at": "..."}], "truncated": false}
```

## Rate limits

Counted per clock minute. Over the limit gives 429 `RATE_LIMITED` with a `Retry-After` header in seconds.

| Request | Limit per minute | Counted per |
|---|---|---|
| `POST /api/auth/login` | 20 | Address |
| `POST /api/payments/webhook` | 1,200 | Address |
| `POST /api/orders` | 600 | User |
| `POST /api/riders/:id/location` | 300 | User |
| `POST /api/support/ask` | 20 | User |
| Everything else under `/api/` | 1,200 | User, or address without a valid token |

## Test hook

### ★ POST /api/eval/actors

Exists only when `EVAL_HOOKS_ENABLED=true`; otherwise 404.

```json
{"riders": 100, "restaurants": 5, "customers": 50, "near": {"lat": 28.6, "lng": 77.2}, "rider_capacity": 2}
```

```json
{"riders": [{"id": "", "token": "", "capacity": 2}], "restaurants": [{"id": "", "token": ""}], "customers": [{"id": "", "token": ""}]}
```

- Everyone is placed within 2 km of `near`. Riders start online, as if they had just pinged.
- Restaurants get a small sample menu. Customers get a default address.
- Each count is limited to 500. Tokens last 24 hours. It never creates an admin.

### POST /api/eval/checkout (customer)

Plays the payment provider for the web page. Exists only with the test hook. `{"order_id": ""}` for the caller's own order returns `{"payload", "signature"}`. The page posts the payload unchanged to `/api/payments/webhook` with `X-Signature`, so the order is paid through the normal signed route.
