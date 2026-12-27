# 01: Requirements

"Brief" means the PDF asks for it. "Ours" means the brief is silent and we chose the rule; reasons are in [DECISIONS.md](DECISIONS.md).

## M1: Auth and roles

| ID | Requirement | Source | Check |
|---|---|---|---|
| M1.1 | JWT login for customer, restaurant, rider and admin | Brief | Login returns a token that works |
| M1.2 | Missing or bad token gives 401; wrong role or someone else's resource gives 403 | Ours | Role matrix test over every endpoint |
| M1.3 | Body, params and headers are validated | Brief | Bad input gives 400 naming the field |
| M1.4 | Every error has the same shape, including 404 and 500 | Brief | Contract test on each error path |
| M1.5 | Admins cannot self-register; they are seeded | Ours | Registering as admin gives 400 |
| M1.6 | OpenAPI docs at `/docs`, generated from the validation schemas | Brief | Page loads and lists all endpoints |

## M2: Orders

| ID | Requirement | Source | Check |
|---|---|---|---|
| M2.1 | Only PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED, plus cancellation | Brief | Table test over every from/to pair |
| M2.2 | Illegal transitions give 409 and change nothing | Brief | Row unchanged after the call |
| M2.3 | Each transition is limited to the right role | Ours | See the matrix in 03 |
| M2.4 | Customers cancel before READY; restaurants and admins before PICKED_UP; nobody afterwards | Ours | Table test |
| M2.5 | Cancelling frees the rider's slot and ends any open offer | Ours | Rider load returns to its earlier value |
| M2.6 | Same `Idempotency-Key` and same body returns the original order | Brief | 20 parallel identical calls create 1 order |
| M2.7 | Same key with a different body gives 422; missing key gives 400 | Ours | Test |
| M2.8 | Order JSON includes `id`, `status` and `total` | Brief | Contract test |
| M2.9 | Two racing transitions on one order cannot both win | Ours | Parallel cancel and READY test |

## M3: Rider locations

| ID | Requirement | Source | Check |
|---|---|---|---|
| M3.1 | A ping updates the rider's position without a Postgres write | Brief ("efficiently") | Query count is zero for a ping |
| M3.2 | Nearest riders in a radius, closest first | Brief | Known coordinates return in the right order |
| M3.3 | A rider silent for 60 seconds is offline and gets no offers | Brief | Rider last seen 61 seconds ago is skipped |
| M3.4 | A new ping brings the rider back online | Ours | Test |
| M3.5 | A rider can only post their own location | Ours | Other rider's id gives 403 |

## M4: Dispatch

| ID | Requirement | Source | Check |
|---|---|---|---|
| M4.1 | READY queues a job; no dispatch work in the HTTP request | Brief | READY responds even with the worker stopped |
| M4.2 | The offer goes to the nearest available rider in a radius | Brief | Test with three riders at known distances |
| M4.3 | An offer lasts 30 seconds, then moves to the next rider | Brief | Test with a short configured timeout, once live with 30 seconds |
| M4.4 | Never two riders for one order | Brief | Race test and database constraint |
| M4.5 | Never more than capacity for one rider | Brief | Race test and database constraint |
| M4.6 | Accepting after the timeout gives 409, even if the expiry job is late | Ours | Test with the expiry job disabled |
| M4.7 | Repeating a successful accept gives 200 with no new effect | Ours | Test |
| M4.8 | No order gets stuck after a crash, a Redis restart or a period with no riders | Ours | Kill the worker mid-run; all orders still get offered |
| M4.9 | First offer is created within 3 seconds of READY when a rider is available | Ours, from "within seconds" | p95 measured by the simulator |

## M5: Live tracking

| ID | Requirement | Source | Check |
|---|---|---|---|
| M5.1 | SSE stream of status and rider location | Brief | Status change and ping both arrive within 1 second |
| M5.2 | An ETA that updates | Brief | ETA falls as the rider approaches |
| M5.3 | The first event is a full snapshot | Ours | Connecting mid-delivery shows current state |
| M5.4 | Only the order's customer, restaurant, assigned rider and admin can subscribe | Ours | Other customer gets 403 |
| M5.5 | Rider location is shared only between assignment and delivery | Ours | No location events before or after |
| M5.6 | The stream closes itself on DELIVERED or CANCELLED | Ours | Test |

## M6: Payments

| ID | Requirement | Source | Check |
|---|---|---|---|
| M6.1 | Signature is verified over the raw body, in constant time | Brief | One changed byte gives 401 |
| M6.2 | Timestamps more than 5 minutes off are rejected | Brief ("replayed") | Old but correctly signed event gives 401 |
| M6.3 | The same event ID is processed once | Brief | 20 parallel copies give one effect |
| M6.4 | An order cannot be ACCEPTED before payment | Brief | Restaurant attempt gives 409 |
| M6.5 | The amount must equal the order total | Ours | Mismatch gives 422 and the order stays PLACED |

## M7: AI support

| ID | Requirement | Source | Check |
|---|---|---|---|
| M7.1 | `POST /api/support/ask` answers "where is my order?" and "why is it late?" | Brief | Golden question set |
| M7.2 | Facts come from tool calls on real data | Brief | Model without a tool result cannot produce an answer |
| M7.3 | It never invents a status | Brief | Claimed status is compared with the database; mismatch uses the template |
| M7.4 | Customers can only ask about their own orders, even by prompt injection | Ours | Injection tests; tool is scoped by server-side user ID |
| M7.5 | Delay reasons are classified for ops | Brief | Each reason has a fixture |
| M7.6 | Still answers correctly if the LLM is down or has no key | Ours | Test with no key |

## Good to have and bonus

| ID | Requirement | Phase |
|---|---|---|
| G1 | Integration tests for dispatch races | 2 |
| G2 | Simulator: 200 orders, 100 moving riders; also a 300-order mode | 2 |
| B1 | Rate limiting | 3 |
| B2 | Batching 2 orders on one route to one rider | 3 |
| B3 | Surge-aware assignment | 3 |

## Non-functional

- **Restart-safe:** Postgres holds the truth. Losing Redis costs a few seconds of location data and no orders.
- **Stateless process:** a second instance can run without code changes.
- **Observable:** JSON logs with request, order and rider IDs. `GET /healthz` checks Postgres and Redis.
- **Secrets:** environment variables only. The repo is public, so it contains `.env.example` and never `.env`.
