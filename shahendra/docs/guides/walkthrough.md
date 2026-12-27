# Walkthrough answers

Each answer names the code and the test that proves it.

## How do you prevent double assignment?

- Redis only suggests nearby riders. A PostgreSQL transaction makes the decision.
- The transaction locks the order row, so two workers cannot act on one order at the same time.
- Capacity is reserved with one conditional update: add 1 to `load` only if `load < capacity`. If two workers want the last slot, the second waits, re-checks and gets nothing.
- If our code had a bug, the database would still refuse: one unique index allows a single accepted offer per order, and a check keeps load within capacity.

**Why not a Redis lock?** It can expire while the holder is still working, and then two workers both believe they hold it.

| Claim | Code | Test |
|---|---|---|
| One offer per order | `_try_offer` in [service.py](../../app/modules/dispatch/service.py) | `test_race_1_parallel_dispatch_makes_one_offer` |
| Capacity | `reserve` in [ledger.py](../../app/modules/dispatch/ledger.py) | `test_race_2_capacity_is_never_exceeded` |
| Database backstop | `Offer`, `Rider` in [models.py](../../app/db/models.py) | `test_database_refuses_broken_promises` |
| All together | | `test_race_7_everything_at_once`, [simulator.py](../../scripts/simulator.py) |

## What happens when a rider accepts after the timeout?

- They get 409 `OFFER_EXPIRED`, and the order is not assigned to them.
- The accept transaction compares `expires_at` with the database clock. It does not depend on the expiry job having run.
- If the job is late, the accept request itself expires the offer, frees the slot and queues the next rider.
- If the next rider already holds an offer, that offer is unaffected.
- When accept and expiry arrive together, both need the same row lock. One goes first, and the other sees the result.

| Claim | Code | Test |
|---|---|---|
| Late accept refused, next rider unaffected | `accept_offer` in [service.py](../../app/modules/dispatch/service.py) | `test_race_6_late_accept_without_the_expiry_job` |
| Accept against expiry | `expire_offer`, same file | `test_race_4_accept_against_expiry` |

## How do location writes scale?

- A ping makes no Postgres query. It is one Redis round trip, plus one for the rate limiter. We keep only the latest position.
- 2,000 riders pinging every 5 seconds is 400 pings a second, a small load for one Redis instance.
- API processes hold no location state, so more can be added.
- With more cities, split the location key by city.
- Losing Redis is cheap: the next round of pings rebuilds everything in about 5 seconds.

| Claim | Code | Test |
|---|---|---|
| No Postgres in a ping | `record_pings` in [locations/service.py](../../app/modules/locations/service.py) | `test_ping_makes_no_database_query` |
| Silent riders drop out | `nearest_riders`, `sweep_offline`, same file | `test_silent_riders_go_offline_and_return` |

The 400 pings a second is arithmetic, not a measurement. We have measured 100 riders.

## Likely follow-ups

| Question | Answer | Proof |
|---|---|---|
| What if the server crashes after READY but before queueing? | The reconciler looks for READY orders without an offer every 2 seconds | `test_reconciler_finds_lost_work`, `test_race_8_worker_dies_and_returns` |
| What if no rider is nearby? | We search 10 km around the restaurant every 2 seconds until someone is free | `test_waiting_order_gets_the_freed_rider` |
| How do you stop replayed webhooks? | 5-minute timestamp window, plus the event ID as a primary key | `test_old_event_is_rejected`, `test_parallel_copies_have_one_effect` |
| How do you know the AI is not inventing? | Status in the response comes from the database; if the model's claim differs, or it called no tool, a template replaces its answer. The check covers the claimed status, not every word | `test_bad_model_falls_back` |
| Can a customer trick the AI into showing another order? | No. Its tools have no parameters; the server fixed the order from the login token | `test_model_answers_from_tool_results`, `test_access` |
| Can batching or surge break the guarantees? | No. They only change which rider or order is tried first; the same transaction decides | `test_batching_prefers_the_rider_already_going_there`, `test_surge_serves_the_longest_wait_first` |
| What is the weakest point? | An assigned rider who disappears before pickup needs an admin; automatic reassignment is in the parking lot | |
