# 03: Data model

IDs are UUIDs. Times are `timestamptz`. Money is an integer in paise, so `total: 25000` means ₹250.00.

## PostgreSQL

### users

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | Also used as the rider, restaurant or customer ID |
| role | enum | customer, restaurant, rider, admin |
| email | text, unique | |
| password_hash | text | scrypt |
| name | text | |
| lat, lng | double | Restaurant location or customer's default address; null for riders |
| allow_adhoc_items | boolean, default false | True only for restaurants made by the test hook |
| created_at | timestamptz | |

### riders

| Column | Type | Notes |
|---|---|---|
| user_id | uuid PK, FK | |
| capacity | int, default 2 | `CHECK (capacity > 0)` |
| load | int, default 0 | Open offers + undelivered orders. **`CHECK (load >= 0 AND load <= capacity)`** |

`load` is the capacity guard. Position is not here; it lives in Redis.

### menu_items

`id`, `restaurant_id`, `name`, `price`, `available`.

### orders

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| customer_id, restaurant_id | uuid FK | |
| rider_id | uuid FK, null | Set only by the accept transaction |
| status | enum | PLACED, ACCEPTED, READY, PICKED_UP, DELIVERED, CANCELLED |
| items | jsonb | Snapshot: name, quantity, unit price |
| total | int | Calculated by the server |
| pickup_lat, pickup_lng, drop_lat, drop_lng | double | Copied at creation |
| idempotency_key, request_hash | text | |
| promised_at | timestamptz | Set on acceptance; used for lateness |
| paid_at, accepted_at, ready_at, assigned_at, picked_up_at, delivered_at, cancelled_at | timestamptz | Feed the ETA and delay classifier |
| cancelled_by, cancel_reason | text | |
| refund_due | boolean, default false | Paid order that was cancelled |
| created_at | timestamptz | |

Constraints and indexes:

- `UNIQUE (customer_id, idempotency_key)`
- `CHECK (status NOT IN ('PICKED_UP','DELIVERED') OR rider_id IS NOT NULL)`
- Index `(ready_at) WHERE status = 'READY' AND rider_id IS NULL` for the reconciler
- Index `(rider_id) WHERE status IN ('READY','PICKED_UP')`
- Index `(customer_id, created_at DESC)`

### offers

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| order_id, rider_id | uuid FK | |
| status | enum | PENDING, ACCEPTED, EXPIRED, REVOKED |
| distance_m | int | At offer time |
| created_at, expires_at, responded_at | timestamptz | |

- **`UNIQUE (order_id) WHERE status = 'PENDING'`**: one open offer per order
- **`UNIQUE (order_id) WHERE status = 'ACCEPTED'`**: one winner per order, ever
- Index `(rider_id) WHERE status = 'PENDING'`
- Index `(expires_at) WHERE status = 'PENDING'`

### payment_events

`id` text PK (the provider's event ID), `order_id`, `amount`, `type`, `received_at`. The primary key makes processing happen once.

### order_events

`id`, `order_id`, `type`, `actor_id`, `actor_role`, `data` jsonb, `created_at`. An append-only history, written in the same transaction as the change.

## Order state machine

```mermaid
stateDiagram-v2
  [*] --> PLACED
  PLACED --> ACCEPTED: payment succeeded
  ACCEPTED --> READY: restaurant
  READY --> PICKED_UP: assigned rider
  PICKED_UP --> DELIVERED: assigned rider
  PLACED --> CANCELLED
  ACCEPTED --> CANCELLED
  READY --> CANCELLED
```

| From | To | Who | Extra condition |
|---|---|---|---|
| PLACED | ACCEPTED | Payment webhook | Amount matches |
| ACCEPTED | READY | Restaurant | |
| READY | PICKED_UP | Assigned rider | `rider_id` is set |
| PICKED_UP | DELIVERED | Assigned rider | Frees one unit of load |
| PLACED, ACCEPTED | CANCELLED | Customer, restaurant, admin | `refund_due` if paid |
| READY | CANCELLED | Restaurant, admin | Ends the open offer or assignment, frees load, `refund_due` |

- Everything else gives 409. DELIVERED and CANCELLED are final.
- A rider being assigned does not change the status. The order stays READY with `rider_id` set.
- An authorised actor repeating the current status gets 200 and nothing changes. A restaurant sending ACCEPTED on a paid, already ACCEPTED order falls under this rule.
- A restaurant sending ACCEPTED before payment gets 409 `PAYMENT_REQUIRED`.

## Lock order

Every transaction takes row locks in this order: **order, then offer, then rider**. One transaction locks at most one rider. This prevents deadlocks.

## Redis keys

| Key | Type | Use |
|---|---|---|
| `riders:geo` | GEO | Latest position. Redis takes longitude first |
| `riders:seen` | sorted set | Rider ID scored by last ping time in ms |
| `ch:order:<id>` | pub/sub | Status and assignment events |
| `ch:rider:<id>` | pub/sub | Position events |
| `queue:dispatch` | sorted set | Jobs scored by the time they are due, in ms |
| `turn:reconcile` | string, expires | The process that reconciles in this interval |
| `rl:<limit>:<caller>:<minute>` | counter | Rate limiting (B1); expires by itself |

Redis runs with `maxmemory-policy noeviction`, so queued jobs are never evicted, and AOF persistence where the host allows it.

An offline sweep every 10 seconds removes riders not seen for 60 seconds from both rider keys. It is a Lua script, so a ping arriving mid-sweep is not lost. Searches also check last-seen time, so the 60-second rule holds between sweeps.
