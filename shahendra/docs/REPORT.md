# Tomato Live: project report

25 December 2026

## Summary

Tomato Live is a food delivery backend with a web page. When a restaurant marks an order ready, the system offers it to the nearest free rider, passes it on if the rider does not answer, and shows the customer the delivery live.

- **Built:** every feature the brief asks for, all three bonus features, and a web page, which the brief calls optional.
- **Load test:** 300 of 300 orders delivered with 100 riders in the brief's two-minute scenario. No order had two riders and no rider went over capacity.
- **Still open:** the app is not deployed, the code is not yet in a public repository, and support answers have not been tested with the real Claude model.

## What was built

| Part of the brief | Points | Result |
|---|---|---|
| Dispatch under concurrency | 20 | Nearest free rider, 30-second offers, then the next rider. Double assignment is also blocked by the database |
| Order states and idempotency | 15 | Strict order of statuses. The same request sent twice creates one order |
| Live tracking and arrival time | 15 | Live stream of status, rider position and arrival time |
| API design and sign-in | 10 | Four roles, checked inputs, one error format, API docs at `/docs` |
| Rider locations | 10 | Kept in Redis; a position update never writes to Postgres. Silent for 60 seconds means offline |
| Payment webhook | 10 | Forged, old, repeated and wrong-amount events are handled |
| AI support | 10 | Answers from real order data, and seven delay reasons for the operations team. Open: a run with the real model |
| Engineering | 10 | Tests, specs and Docker image are ready. Open: deployment and public repository |
| Bonus | 30 | Rate limits, two nearby orders for one rider, longest wait first when riders are short |

The points are those the brief offers, not a score.

The web page has screens for customers, restaurants, riders and admins. A demo button shows three of them side by side with nothing to fill in. How to start and use it is in the [README](../README.md).

## Main design choices

| Choice | Why |
|---|---|
| Postgres decides every assignment; Redis only suggests riders | Two requests at the same moment cannot both win, because one database transaction locks the order and reserves the rider's slot |
| A check every 2 seconds finds overdue offers and waiting orders | No order is lost if the app or Redis stops at a bad moment |
| Rider positions stay in Redis | They change every 5 seconds and only the latest one matters |
| Server-sent events for tracking | Data flows only from server to customer, and browsers support it directly |
| The database decides facts in support answers; AI only words them | The answer cannot carry a wrong status. If the AI disagrees with the database, a template answers |
| One app for the API, the worker and the page | One thing to deploy, enough for this load |

All 22 decisions with reasons are in [DECISIONS](specs/DECISIONS.md).

## Test results

Measured on 25 December 2026 on a 4-core laptop that was also running other programs.

| Test | Setup | Result |
|---|---|---|
| Automatic tests | Real Postgres and Redis | 301 of 301 passed |
| Checks taken from the brief, in Chrome | Docker image, 4 processes | 37 of 37 passed |
| Web page: whole demo in Chrome | Windows, and Docker image | 25 of 25 passed on both |
| Web page: three separate accounts, phone width, GPS position | Windows, 1 process | Passed |
| 300 orders in 2 minutes, 100 riders, 10% of offers ignored | Docker image, 4 processes | 300 delivered, no rule broken |

In the load test, the server made the first offer this long after an order was ready:

| | Seconds |
|---|---|
| Half of the orders | up to 0.16 |
| 95% of the orders | up to 0.86 |
| Slowest order | 4.36 |

Our own target was 3 seconds for 95% of orders. 38 riders tried to accept too late, and all were refused correctly.

## Problems found and fixed

| Problem | Cause | Fix |
|---|---|---|
| A load test delivered only 198 of 300 orders in time | Mainly suspected: four processes kept retrying 77 old orders that had no rider nearby. The laptop was busy too, and the next problem probably added to it | One process per turn does this check and skips orders with no rider in range. Later runs delivered 300 of 300 |
| About 1 in 20 connections got no answer on Windows | uvicorn, the web server, with several processes on Windows. An empty app without our code did the same. The Linux image had none in 2,600 | On Windows the app always runs as one process |
| New demo riders received orders left over from an earlier demo | Both demos were in the same city | Demos start in random places, and ending one cancels its open orders |
| A rider's live position stopped after a brief GPS error | The page treated every error as final | It stops only if location access is refused |

## Known limits

- Payments are a test. No money moves, and refunds are only marked as due.
- Arrival time uses straight-line distance and a fixed speed of 20 km/h, not roads or traffic.
- If an assigned rider disappears before pickup, the restaurant or an admin must cancel the order.
- With the test hook on, anyone who finds the address can create test accounts. It must be off in real use.

## What remains

| Task | What it needs |
|---|---|
| Public GitHub repository, with the automatic checks running there | The owner's approval |
| Deployment, then the same checks and load test on the live address | A Railway account, about $5 a month plus extra usage |
| 16 support questions with the real Claude model | An Anthropic API key and approval of the cost |
