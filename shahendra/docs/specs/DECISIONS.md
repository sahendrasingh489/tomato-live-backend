# Decisions

Add new entries at the end. To change one, add a new entry that replaces it.

## Open questions

Ask the organisers if possible. Work continues on the default.

| # | Question | Default until answered |
|---|---|---|
| Q1 | What body will tests send to `POST /api/orders`? | Body in [05](05-api-contract.md); test-hook restaurants also accept `name`, `quantity`, `price` |
| Q2 | After payment, is the order ACCEPTED automatically or by the restaurant? | Automatically; a later ACCEPTED from the restaurant returns 200 |
| Q3 | Should a repeated webhook event get 200 or an error? | 200 with `duplicate: true` and no effect; stale timestamps get 401 |
| Q4 | Is `amount` in rupees or paise? | Same unit as our `total`, which is paise |
| Q5 | When is the submission deadline? | Not in the PDF; needed to plan phase 3 |

## D1: Python and FastAPI

**Chosen by the project owner on 2026-12-24**, replacing the earlier Node.js plan before any code was written. FastAPI gives validation, types and `/docs` from one set of Pydantic models. The database design, contract and safety guarantees did not change.

## D2: One deployable, modular

The brief allows it. Splitting services adds network failures and no points. `RUN_MODE=api` keeps a later split cheap.

## D3: PostgreSQL decides assignments

Row locks and constraints give both promises in one place. Redis locks were rejected: a lock can expire while its holder is still working, and there is no constraint to catch the mistake.

## D4: Redis GEO for positions, not PostGIS

Only the latest position matters, and it is overwritten every 5 seconds. In Postgres that means constant row versions and vacuum work. `GEOSEARCH` answers nearest-first within a radius directly. Cost: positions are lost if Redis restarts, and pings restore them in about 5 seconds.

## D5: Reserve capacity when offering

A single `load` counter covers open offers and assigned orders. The alternative, checking capacity at accept, lets a rider hold offers they cannot take. Cost: a silent rider blocks a slot for 30 seconds.

## D6: A small Redis queue plus a reconciler

The queue is a sorted set with about 60 lines of code. ARQ, the closest ready-made async library, is in maintenance-only mode. Celery is built around synchronous workers, while our database and Redis code is async.

We can keep the queue simple because Postgres holds the real to-do list: READY orders without an offer, and offers past their deadline. The reconciler reads that list every 2 seconds, so a lost job costs time and never an order. This also replaces a transactional outbox.

## D7: One offer at a time

The brief says the order "moves to the next rider". Broadcasting to several riders would be faster but contradicts it.

## D8: SSE, not WebSocket

One-way data, plain HTTP, and the endpoint named in the brief.

## D9: Payment accepts the order automatically

This satisfies both readings of Q2. The restaurant can still cancel.

## D10: Money as integer paise

Avoids rounding errors when comparing the paid amount with the total.

## D11: 200 for duplicate webhooks

Payment providers retry until they get a success code. An error would cause endless retries of an event we already handled. A replay outside the 5-minute window is rejected.

## D12: AI support uses the Messages API with local tools

Each question needs one or two reads from our own database, inside one HTTP request. A hosted agent platform would add sessions and latency for no gain.

**Model:** `claude-opus-5-6` at low effort by default, set through `SUPPORT_MODEL`. Its price is $4 per million input tokens and $20 per million output tokens. `claude-haiku-5-5` costs $0.10 and $0.50 and may be enough for these short answers; that is the owner's choice, best made by running the golden questions on both. Opus 5.6 requires 30-day data retention at Anthropic.

## D13: Delay reasons use rules, not the LLM

Ops needs repeatable, testable results.

## D14: Railway for hosting

Recommended, awaiting the owner's confirmation. See [deployment](../guides/deployment.md).

## D15: Client prices only for test-hook restaurants

Accepting client prices in general would let a customer choose what to pay. The exception is limited to accounts created by the flagged hook.

## D16: Several processes instead of tuning one

The first load test showed that one Python process runs out of CPU and dispatch then competes with rider polling. The image runs 4 processes. No locking was added, because the database already makes parallel workers safe.

## D17: Idle connections stay open for 75 seconds

Uvicorn closes idle connections after 5 seconds, exactly the interval between rider pings. The load test lost requests that arrived as the server hung up. 75 seconds also outlasts the 60 seconds after which Railway closes idle connections.

## D18: Rate limits well above the first plan

The first plan had 120 pings and 300 orders per user and minute. A simulated rider delivering two orders sends about 115 pings a minute, and a tester may place all 300 orders as one customer and then repeat some. Limits are now 2 to 2.5 times higher. They still stop runaway clients, and login and support stay at 20.

Fixed one-minute windows were chosen over sliding ones because they need one Redis round trip. A burst across a window edge can reach twice the limit, which is acceptable here.

## D19: The caller's address comes from a named header

Behind a proxy all requests share the proxy's address, so per-address limits would hit everyone together. `CLIENT_IP_HEADER` names the header to trust. Railway staff say that their edge overwrites `X-Real-IP` on every public request, but not as a guaranteed contract, and some users have reported wrong values. Check the real header after deploying. Without a proxy leave it empty, because callers could fake the header.

## D20: Load the Anthropic SDK only when a key is set

It was by far the slowest import on the development machine (about 17 seconds, against 4 for FastAPI and SQLAlchemy together), and each of the 4 processes would pay for it.

## D21: A web page without a build step

Added after everything else was done. It is served by the same app at `/`, so there is one thing to deploy and no cross-origin setup. It uses Preact and Leaflet, stored in `app/web/vendor/`, and plain JavaScript modules, so nobody needs Node. A larger team or app would justify a build tool.

- The page uses only the public API. Payment in it is a test: see `POST /api/eval/checkout`. The secret never reaches the browser.
- The demo creates ordinary accounts in a random place, because two demos within 10 km would receive each other's offers. "End demo" cancels open orders. A closed tab does not, so a later demo nearby can still get an old offer.
- Map pictures come from OpenStreetMap's public server. That is fine for a demo; a real product needs a paid provider.
- Tokens are kept in the browser's local storage. A strict content security policy blocks foreign scripts, which is the usual way such tokens are stolen.

## D22: One process on Windows

With 4 processes sharing a port on Windows, 19 of 400 new connections were accepted and never answered. An empty uvicorn app without our code had the same fault (43 of 600). The Linux image with 4 processes answered 2,600 of 2,600, and Windows with 1 process 800 of 800. So `python -m app` ignores a higher `WEB_CONCURRENCY` on Windows. To load test on Windows, run the Docker image.

## Sources

- Client address on Railway: [spoofing protection](https://station.railway.com/questions/title-x-real-ip-header-trust-and-spoo-a8007be6), [which header to use](https://station.railway.com/questions/which-header-should-i-rely-on-for-real-c-d78a6f96)
- [ARQ package page mirror](https://simple-repository.app.cern.ch/project/arq) for its maintenance status
- [Redis GEOSEARCH](https://redis.io/docs/latest/commands/geosearch/)
- [PostgreSQL transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html) for the WHERE re-check
- [Render free tier](https://render.com/docs/free); [Railway plans](https://docs.railway.com/pricing/plans); [Railway network limits](https://docs.railway.com/networking/public-networking/specs-and-limits)
