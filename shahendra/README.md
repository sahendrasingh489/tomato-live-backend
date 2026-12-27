# Tomato Live

Food delivery backend that assigns each ready order to the nearest free rider and shows the customer the delivery live. It includes a web page for customers, restaurants, riders and admins.

![The demo: customer, restaurant and riders side by side](docs/images/demo.png)

**Status:** built and tested locally. It is not deployed yet, so there is no live URL. Results and open points are in the [project report](docs/REPORT.md).

**Contents:** [Features](#features) · [Tech stack](#tech-stack) · [Start the app](#start-the-app) · [Use the app](#use-the-app) · [Order life cycle](#order-life-cycle) · [API](#api) · [How it works](#how-it-works) · [Settings](#settings) · [Tests](#tests) · [Project structure](#project-structure) · [Deployment](#deployment) · [Troubleshooting](#troubleshooting) · [Known limits](#known-limits)

## Features

| Who | What they can do |
|---|---|
| **Customer** | Find restaurants within 10 km, order, make a test payment, follow the rider on a live map with an arrival time, cancel, ask support questions |
| **Restaurant** | See incoming orders and their payment state, mark food ready, cancel an order, add dishes to the menu |
| **Rider** | Go online, share location, accept offers within 30 seconds, mark orders picked up and delivered |
| **Admin** | See which orders are late and why, see the latest orders, cancel an order |

What the backend takes care of:

- **Safe assignment.** An order never gets two riders, and a rider never gets more orders than their capacity, even when many requests arrive at once.
- **Offers that move on.** If a rider does not accept within 30 seconds, the next nearest free rider gets the offer.
- **No duplicate orders or payments.** Repeating the same request or payment event changes nothing.
- **Signed payments.** Forged or old payment messages are rejected.
- **Live updates.** Status, rider position and arrival time reach the customer without refreshing.
- **Support answers from real data.** Status and arrival time always come from the database. Claude can word the answer if an API key is set; otherwise templates do.
- **Batching.** Two nearby orders from one restaurant can go to the same rider.
- **Fair queue in busy hours.** When there are more orders than free riders, the longest-waiting order goes first.
- **Rate limits** on every API route.

## Tech stack

| Part | Technology | Used for |
|---|---|---|
| Language | Python 3.12 | Backend |
| Web framework | FastAPI, Pydantic 2, Uvicorn | API, input checks, automatic API docs |
| Database | PostgreSQL 17 | Users, orders, offers, payments; decides every assignment |
| Database access | SQLAlchemy 2 (async), asyncpg, Alembic | Queries and migrations |
| Fast data | Redis 7 | Rider positions, job queue, live messages, rate limits |
| Live updates | Server-sent events (SSE) | Order tracking |
| Sign-in | JWT (PyJWT), scrypt password hashes | Accounts and roles |
| AI, optional | Claude through the Anthropic SDK | Wording of support answers |
| Web page | JavaScript modules, Preact with htm, Leaflet, OpenStreetMap | The page and its maps; no Node or build step |
| Tests and checks | pytest, ruff, mypy, GitHub Actions | Quality checks |
| Containers | Docker, Docker Compose | Postgres and Redis locally; the whole app in production |

Exact versions are in [requirements.txt](requirements.txt).

## Start the app

You need **Python 3.12** and **Docker Desktop** (running). Run all commands in the project folder.

### First time

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
docker compose up -d --wait
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app
```

macOS or Linux:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cp .env.example .env
docker compose up -d --wait
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m app
```

What the last three commands do: start Postgres and Redis, create the tables, start the app.

Then open:

| Address | What you get |
|---|---|
| http://localhost:3000 | The web page |
| http://localhost:3000/docs | API docs where you can try every endpoint |
| http://localhost:3000/healthz | Health of the app, Postgres and Redis |

If port 3000 is taken, change `PORT` in `.env` and use that number in the addresses.

### Next time

```powershell
docker compose up -d --wait
.venv\Scripts\python -m app
```

On macOS or Linux, use `.venv/bin/python -m app`.

### Stop

Press `Ctrl+C` in the app's window, then run `docker compose stop`. Your data is kept. `docker compose down -v` deletes all data.

## Use the app

### The demo, about two minutes

Open the page and press **Start the demo**. It creates a customer (Asha), a restaurant (Paratha Junction) and two riders (Ravi and Meena), side by side. No sign-up and no real money.

1. **Customer:** open Paratha Junction, add dishes, press **Place order**, then **Pay**.
2. **Restaurant:** the order appears under "To cook". Press **Food is ready**.
3. **Riders:** the nearest rider gets a **New offer** with a 30-second countdown. Press **Accept**. If you wait instead, the offer moves to the other rider.
4. **Riders:** press **Simulate the drive**, then **Picked up** at the restaurant. Drive again and press **Delivered**.
5. **Customer:** meanwhile the rider moves on the map and the arrival time falls.

Try **Where is my order?** under the order, too. **End demo** in the top bar cancels any open order.

The demo button and the test payment need `EVAL_HOOKS_ENABLED=true`, which `.env.example` already sets.

### With your own accounts

<img src="docs/images/phone.png" alt="A delivered order on a phone" width="260" align="right">

Use a separate browser or private window for each person, because one browser keeps one sign-in.

1. **Restaurant:** Create an account → Restaurant → choose the place on the map → **Menu** → add dishes.
2. **Rider:** Create an account → Rider → **Go online** → choose your place. **Use my real location** follows the device's GPS.
3. **Customer:** Create an account → Customer → choose the delivery address → order and pay.

The rider and the customer must be within 10 km of the restaurant. Browsers share location only on `localhost` or `https`.

### Admin

Sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from `.env`. Admins cannot be created on the page.

<br clear="right">

## Order life cycle

```mermaid
stateDiagram-v2
  [*] --> PLACED: customer orders
  PLACED --> ACCEPTED: payment confirmed
  ACCEPTED --> READY: restaurant
  READY --> PICKED_UP: assigned rider
  PICKED_UP --> DELIVERED: assigned rider
  PLACED --> CANCELLED
  ACCEPTED --> CANCELLED
  READY --> CANCELLED
  DELIVERED --> [*]
  CANCELLED --> [*]
```

- The search for a rider starts at READY.
- A customer can cancel until the food is ready. The restaurant and an admin can cancel until pickup.
- Any other change is refused with `409 ILLEGAL_TRANSITION`.
- Cancelling a paid order sets `refund_due`.

## API

Try everything at `/docs`. Bodies, errors and events are described in the [API contract](docs/specs/05-api-contract.md).

| Method and path | Who | Purpose |
|---|---|---|
| `POST /api/auth/register`, `POST /api/auth/login` | Anyone | Get an account and a token |
| `GET /api/auth/me` | Signed in | Own profile |
| `GET /api/restaurants?lat=&lng=` | Signed in | Restaurants that deliver to a place |
| `GET /api/restaurants/{id}/menu` | Signed in | Read a menu |
| `POST /api/restaurants/{id}/menu` | That restaurant | Add a dish |
| `POST /api/orders` | Customer | Place an order; needs an `Idempotency-Key` header |
| `GET /api/orders` | Signed in | Own orders |
| `GET /api/orders/{id}` | People on the order, admin | One order |
| `POST /api/orders/{id}/status` | People on the order, admin | Move the order to its next status, or cancel it |
| `GET /api/orders/{id}/track` | People on the order, admin | Live stream |
| `POST /api/payments/webhook` | Payment provider | Signed payment event |
| `POST /api/riders/{id}/location` | That rider | Send position |
| `GET /api/riders/{id}/offers` | That rider | Open offers |
| `POST /api/riders/{id}/offers/{offerId}/accept` | That rider | Accept an offer |
| `POST /api/support/ask` | Customer | Ask about an order |
| `GET /api/ops/delays` | Admin | Late orders with reasons |
| `POST /api/eval/actors`, `POST /api/eval/checkout` | Test hook only | Create test accounts; sign a test payment |
| `GET /healthz` | Anyone | Health check |

Send the token as `Authorization: Bearer <token>`. Money is in paise: `25000` is ₹250.00.

### Example

These use Bash. Create test accounts and copy the IDs and tokens from the reply:

```bash
curl -X POST http://localhost:3000/api/eval/actors -H "Content-Type: application/json" \
  -d '{"riders": 2, "restaurants": 1, "customers": 1, "near": {"lat": 28.6, "lng": 77.2}, "rider_capacity": 2}'
```

Place an order. Sending it again with the same key returns the same order:

```bash
curl -X POST http://localhost:3000/api/orders \
  -H "Authorization: Bearer $CUSTOMER_TOKEN" -H "Idempotency-Key: my-first-order" \
  -H "Content-Type: application/json" \
  -d '{"restaurant_id": "'$RESTAURANT_ID'", "items": [{"name": "Paneer Roll", "quantity": 2, "price": 12500}]}'
```

Items with a name and price work only for test accounts. Real restaurants need `menu_item_id` and `quantity`, and the price comes from the menu.

Follow it live:

```bash
curl -N -H "Authorization: Bearer $CUSTOMER_TOKEN" http://localhost:3000/api/orders/$ORDER_ID/track
```

The stream sends `snapshot` once, then `status` and `location` events. Browsers can use `new EventSource("/api/orders/<id>/track?token=<token>")`.

Ask support:

```bash
curl -X POST http://localhost:3000/api/support/ask \
  -H "Authorization: Bearer $CUSTOMER_TOKEN" -H "Content-Type: application/json" \
  -d '{"question": "why is it late?"}'
```

In the reply, `source` is `llm` if Claude worded the answer and `template` if not.

## How it works

```mermaid
flowchart LR
  B[Web page or API client] --> A[FastAPI app]
  P[Payment provider] -->|signed webhook| A
  A -->|orders, offers| D[(PostgreSQL)]
  A -->|positions, jobs, live messages| R[(Redis)]
  R --> W[Dispatch worker, inside the app]
  W -->|reserve a rider, create the offer| D
  A -->|support questions, optional| C[Claude]
```

1. The restaurant marks an order ready. A job goes into the Redis queue.
2. The worker asks Redis for riders within 10 km who were seen in the last 60 seconds, nearest first.
3. One Postgres transaction locks the order, reserves a slot on the rider and creates a 30-second offer.
4. The rider accepts and the order is assigned. If not, the offer expires and the worker tries the next rider.
5. Rider positions go to Redis only, and from there to the customer's live stream.

Three rules keep this correct:

- **Redis suggests, Postgres decides.** Unique indexes and a capacity check in the database also block a double assignment if the code has a bug.
- **Nothing depends on one timer or message.** Every 2 seconds a check finds overdue offers and waiting orders in Postgres, so work continues after a crash.
- **The AI never decides facts.** If its answer disagrees with the database, a template answers instead.

More in [architecture](docs/specs/02-architecture.md), [data model](docs/specs/03-data-model.md), [dispatch](docs/specs/06-dispatch.md) and [decisions](docs/specs/DECISIONS.md).

## Settings

The app reads `.env`. The values in [.env.example](.env.example) work for local use.

| Setting | Required | Meaning |
|---|---|---|
| `DATABASE_URL` | Yes | Postgres address |
| `REDIS_URL` | Yes | Redis address |
| `JWT_SECRET` | Yes | Signs sign-in tokens; at least 32 characters |
| `PAYMENT_WEBHOOK_SECRET` | Yes | Checks payment signatures |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | No | Admin account, created at start |
| `EVAL_HOOKS_ENABLED` | No | Demo, test payment and test accounts. Off by default. **Keep it off in real use**, because anyone can then create accounts and mark their own order as paid |
| `PORT` | No | Default 3000 |
| `WEB_CONCURRENCY` | No | Number of processes. Default 1, and 4 in the Docker image |
| `ANTHROPIC_API_KEY` | No | Lets Claude word support answers. This costs money |
| `SUPPORT_MODEL` | No | Claude model for support |
| `CLIENT_IP_HEADER` | No | Behind a proxy: the header with the caller's address |
| `LOG_LEVEL` | No | Default `INFO` |

Offer time, search radius and other tuning values are in [app/config.py](app/config.py). Never commit `.env`.

## Tests

The commands below are for Windows. On macOS or Linux, replace `.venv\Scripts\python` with `.venv/bin/python`. Postgres and Redis must be running.

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m mypy app
```

These also need the app running:

```powershell
.venv\Scripts\python scripts/gate1.py http://localhost:3000
.venv\Scripts\python scripts/gate3.py http://localhost:3000
.venv\Scripts\python scripts/simulator.py --orders 300 --minutes 2 --url http://localhost:3000
```

`gate1.py` checks orders and payments. `gate3.py` checks support, batching, the busy-hour queue and rate limits. `simulator.py` plays 100 moving riders who accept, ignore or answer too late.

Results on 2026-12-25, on a 4-core laptop:

| Check | Result |
|---|---|
| Automatic tests | 301 passed |
| 300 orders, 100 riders, 2 minutes (Docker image, 4 processes) | 300 delivered, no double assignment, no rider over capacity |
| Time from ready to first offer in that run | Half within 0.16 s, 95% within 0.86 s, longest 4.36 s |
| Web page in Chrome | Whole flow passed, desktop and phone width |

Support answers have been tested with templates and a fake model, not yet with the real Claude model. To do that (it costs money), set `GOLDEN_LLM=1` and `ANTHROPIC_API_KEY`, then run `pytest tests/integration/test_golden.py -s`.

## Project structure

```text
app/
  main.py, config.py    app start-up and settings
  modules/
    auth/               accounts, sign-in, roles
    menu/               restaurants and menus
    orders/             orders and allowed status changes
    payments/           signed payment webhook
    locations/          rider positions
    dispatch/           queue, worker, offers
    tracking/           live stream
    support/            support answers, delay reasons
    evals/              test accounts and test payment
  db/, redis/, shared/  database models, Redis keys, errors, distances, rate limits
  web/                  the web page
migrations/             database tables
scripts/                checks and load test against a running app
tests/                  unit and integration tests
docs/                   the brief, report, specs, decisions, guides
```

## Deployment

The [Dockerfile](Dockerfile) runs the migrations and then the app with 4 processes. It needs PostgreSQL, Redis and a host that never sleeps, because the dispatch worker runs all the time. Steps, settings and a comparison of hosts are in the [deployment guide](docs/guides/deployment.md).

## Troubleshooting

| Problem | What to do |
|---|---|
| `Invalid environment` at start | `.env` is missing or incomplete. Copy `.env.example` to `.env` |
| Cannot connect to Postgres or Redis | Start Docker Desktop, then `docker compose up -d --wait` |
| `relation "users" does not exist` | Run `python -m alembic upgrade head` with the project's Python |
| Port 3000 is in use | Change `PORT` in `.env` |
| No **Start the demo** button | Set `EVAL_HOOKS_ENABLED=true` in `.env` and restart |
| A rider gets no offers | The rider must be online, within 10 km of the restaurant and below capacity, and the order must be ready |
| Map is grey | Map pictures need an internet connection. Everything else works without them |
| Only one process on Windows | Intended: several are not reliable there ([D22](docs/specs/DECISIONS.md)). Use the Docker image for load tests |

## Known limits

- Payments are a test. No money moves, and refunds are only flagged.
- Arrival times use straight-line distance and a fixed speed, not roads or traffic.
- If an assigned rider disappears before pickup, an admin or the restaurant must cancel the order.
- There is no password reset and no push notification.
