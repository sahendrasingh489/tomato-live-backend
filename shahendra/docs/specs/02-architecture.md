# 02: Architecture

One deployable with clear modules, which the brief explicitly allows.

```mermaid
flowchart LR
  C[Customer] -->|orders, track SSE| API
  R[Restaurant] -->|status| API
  D[Rider] -->|pings, accept| API
  P[Payment provider] -->|signed webhook| API
  API[FastAPI app and SSE gateway] -->|orders, offers| PG[(PostgreSQL)]
  API -->|location, publish| RD[(Redis)]
  API -->|enqueue| Q[Job queue on Redis]
  Q --> W[Dispatch worker]
  W -->|nearest riders| RD
  W -->|reserve, offer| PG
  W -->|publish| RD
  RD -->|subscribe| API
  API -->|support questions| LLM[Claude API]
```

## Stack

Exact versions are pinned in `requirements.txt`.

| Part | Choice |
|---|---|
| Runtime | Python 3.12 |
| HTTP, validation, OpenAPI | FastAPI, Pydantic 2, Uvicorn |
| Auth | PyJWT; passwords with the standard library's scrypt, run in a thread |
| Database | PostgreSQL 17 with SQLAlchemy 2 (async), asyncpg and Alembic |
| Queue | Our own small queue on a Redis sorted set (D6) |
| Location and pub/sub | Redis 7 with redis-py (async); GEOSEARCH needs 6.2 or later |
| AI | anthropic (async client) |
| Tests | pytest and httpx against real Postgres and Redis in Docker Compose |
| Checks | ruff and mypy |

**One rule for async code:** nothing may block the event loop. A blocking call would freeze every request and live stream in the process. Slow CPU work, such as password hashing, runs in a thread. FastAPI dependencies are `async def` even when they await nothing, because plain functions cost a thread hop on every request.

## Who owns what

| Data | Lives in | Why |
|---|---|---|
| Users, orders, offers, payments, rider load | PostgreSQL | Needs transactions and constraints |
| Rider position and last-seen time | Redis | Changes every 5 seconds; only the latest value matters |
| Jobs and timers | Redis sorted set | Can be rebuilt from Postgres by the reconciler |
| Live events | Redis pub/sub | Temporary; the snapshot covers losses |

**Rule:** Redis suggests, Postgres decides. Redis proposes nearby riders, but only a Postgres transaction can create an offer or an assignment.

## Modules

```text
app/
  main.py            app factory, startup and shutdown of worker tasks
  config.py          environment validated at startup
  db/                models, session
  redis/             client, key names
  modules/
    auth/            register, login, role guards
    orders/          routes, state machine, idempotency
    menu/            restaurant menus
    payments/        signature check, webhook
    locations/       ping, nearest search, offline sweep
    dispatch/        queue, worker, offers, reconciler
    tracking/        SSE gateway, ETA
    support/         ask endpoint, tools, delay classifier, ops report
    evals/           test-hook actors, behind a flag
  shared/            errors, logging, geo maths, rate limiting
  web/               the page at `/`: plain JavaScript modules, no build step
migrations/          Alembic
scripts/             gate1.py, gate3.py, simulator.py
tests/unit, tests/integration
```

Modules call each other through exported service functions and never touch another module's tables. `WEB_CONCURRENCY` sets the number of processes (always 1 on Windows, see [D22](DECISIONS.md)). Each one serves requests and runs the worker, which is safe because Postgres decides every assignment. `RUN_MODE=api` leaves the worker out.

## Main flows

### READY to assigned

1. The API changes the order to READY in a transaction and commits.
2. It adds a `dispatch` job and responds. If adding the job fails, the reconciler finds the order within 2 seconds.
3. The worker finds candidates in Redis, then reserves one in Postgres and creates the offer.
4. It schedules an `expire` job 30 seconds ahead.
5. The rider polls `GET /offers` and accepts. The accept transaction assigns the order.

Details and races: [06-dispatch.md](06-dispatch.md).

### Rider ping to customer screen

1. The API validates the ping and sends one Redis pipeline: `GEOADD`, `ZADD`, `PUBLISH`.
2. Each process listens to all event channels once and routes messages in memory to the streams that want them.
3. It recalculates the ETA and sends a `location` event.

A ping never needs to look up orders, because each stream already knows its rider.

### Payment

1. The route reads the raw bytes with `await request.body()` and declares no body model, so nothing parses them first.
2. It checks the timestamp and the HMAC, and only then parses JSON.
3. One transaction records the event ID and moves the order to ACCEPTED.

## Tracking design

- SSE rather than WebSocket: data flows one way, it works with `curl`, and the brief names the endpoint.
- On connect: start listening first, then read the snapshot. The other order could miss an event in between.
- A heartbeat goes out every 15 seconds. The gateway re-reads the order at the same time, which repairs any lost pub/sub message.
- Railway ends HTTP responses after 15 minutes even with heartbeats. Clients reconnect and get a new snapshot, so no event replay is needed.

### ETA

`travel time = straight-line distance × 1.4 / 20 km/h`. The factor and speed are configurable assumptions, not measured values.

| State | ETA |
|---|---|
| PLACED | `null`: not paid yet |
| ACCEPTED | Remaining preparation + 2 min to assign + 3 min pickup + restaurant to customer |
| READY, no rider | 2 min to assign + 3 min pickup + restaurant to customer |
| READY, rider assigned | Rider to restaurant + 3 min pickup + restaurant to customer |
| PICKED_UP | Rider to customer |
| DELIVERED | 0 |
| CANCELLED | `null` |

Remaining preparation starts at 15 minutes and never goes below zero.

When a rider carries several orders from one restaurant, the ones accepted earlier are assumed to be delivered first, and the ETA includes those stops. Orders from different restaurants are not combined: their ETAs ignore each other.

## AI support design

- **The server decides facts; the model writes sentences.** Status and ETA in the response are copied from the database, never from model output.
- The model gets two read-only tools: `get_order_status` and `get_delay_reason`. The user ID comes from the JWT and is not a tool parameter, so the model cannot ask for someone else's order.
- The model returns `answer` and `claimed_status`. If the claimed status differs from the database, or no tool was called, the reply uses a fixed template.
- The same template answers when there is no API key, on refusal, or after 15 seconds in total. SDK retries count towards that limit.
- This checks the structured claim, not every word of the sentence. The golden question set covers the wording.
- The order is read again after the model answers. If its status changed in the meantime, the template answers with the new one.
- Calls use the SDK's tool runner with at most 4 iterations. The model comes from `SUPPORT_MODEL`.
- If a safety check declines a harmless question, the API lets another Claude model answer it in the same call (server-side fallback). Haiku does not support this.
- Anthropic receives the question, status, ETA and delay reason. Our code adds no names, addresses or IDs; a customer may still type some into the question.

Delay classification uses plain rules, because ops needs the same answer every time:

| Reason | Rule |
|---|---|
| `NOT_LATE` | Not past the promised time |
| `PAYMENT_PENDING` | Still PLACED for more than 10 minutes |
| `RESTAURANT_SLOW` | Preparation overran its budget the most |
| `NO_RIDER_AVAILABLE` | Assignment overran the most, and no offers expired |
| `OFFERS_EXPIRED` | Assignment overran the most, with expired offers |
| `RIDER_OFFLINE` | Assigned rider has been silent for 60 seconds |
| `SLOW_PICKUP` | Assignment to pickup overran the most |
| `SLOW_TRANSIT` | Pickup to delivery overran the most |

`RIDER_OFFLINE` and `PAYMENT_PENDING` are checked first. After that, the stage furthest over its budget wins.

## Failure behaviour

| Failure | Result |
|---|---|
| Worker crashes mid-job | Transaction rolls back; the reconciler queues the order again within 2 seconds |
| Job runs twice | Second run finds an open offer or a rider, and exits |
| Redis restarts empty | Pings refill positions in about 5 seconds; the reconciler re-queues orders |
| Postgres is down | Requests give 503; nothing is assigned |
| Pub/sub message is lost | Corrected within 15 seconds by the heartbeat re-read |
| LLM is down | Template answer from database facts |
| Redis is down | The rate limiter lets requests through |
