# 06: Dispatch module

The highest-value module (20 points) and the easiest to get subtly wrong.

## Guarantees

| Promise | First line | Backstop in the database |
|---|---|---|
| One rider per order | Order row lock | Unique index on ACCEPTED offers |
| One open offer per order | Order row lock | Unique index on PENDING offers |
| Never above capacity | Conditional update of `load` | `CHECK (load <= capacity)` |

A bug in our code produces an error, not a double assignment.

## Settings

| Setting | Default |
|---|---|
| Offer timeout | 30 s |
| Search radius | 10 km, nearest first |
| Candidates per search | 1,000 |
| Re-offer cooldown for the same rider and order | 30 s |
| Reconciler interval | 2 s |
| Jobs at once per process | 8 |
| Processes in the Docker image | 4 |
| Batching: largest distance between drops | 1.5 km |

## The queue

A Redis sorted set. The member is the job (`dispatch:<orderId>` or `expire:<offerId>`) and the score is the time it is due.

- **Add:** `ZADD NX`, so a job that is already waiting is not added twice.
- **Take:** a Lua script reads due jobs and removes them in one step, so two workers never take the same job.
- **Delay:** an expiry job is simply added with a score 30 seconds ahead.
- **Crash:** a job taken by a worker that dies is lost from Redis. That is acceptable because the reconciler finds the work again in Postgres.

## Offer the order

Job `dispatch:<orderId>`.

1. Read the order. Stop unless it is READY with no rider and no open offer.
2. `GEOSEARCH` around the restaurant, nearest first. Drop riders not seen for 60 seconds.
3. Drop riders whose offer for this order expired within the cooldown.
4. Read which candidates have a free slot, to skip full riders cheaply. This is only a filter; step 5 is the real check.
   If waiting orders outnumber free slots, this order may have to let others go first (see Surge). Riders who can batch this order move to the front.
5. Take the rest one at a time, **each in its own short transaction**:
   1. Lock the order row and repeat the checks from step 1.
   2. `UPDATE riders SET load = load + 1 WHERE user_id = $1 AND load < capacity`.
   3. If no row changed, roll back and try the next candidate.
   4. Insert the PENDING offer with `expires_at = clock_timestamp() + 30 s`, then commit.
6. After commit, add the job `expire:<offerId>` with a 30-second delay.
7. If nobody was available, stop; the reconciler tries again.

Why this is safe:

- The offer reserves the slot, so an accept can never fail for lack of capacity.
- When two workers update the same rider, PostgreSQL makes the second wait and then re-checks `load < capacity` against the new value.
- One transaction per candidate means a transaction never holds two rider locks, so workers cannot deadlock.

## Accept

One transaction:

1. Lock the order, then the offer.
2. Offer missing or belongs to another rider: 404.
3. Already ACCEPTED by this rider: 200, no change.
4. EXPIRED or REVOKED: 409.
5. PENDING but `expires_at <= clock_timestamp()`: mark EXPIRED, reduce load, **commit**, queue a dispatch job, return 409.
6. Otherwise: offer to ACCEPTED, set `orders.rider_id` and `assigned_at`, commit. Load stays the same, because the reservation becomes the assignment.

After commit, publish the assignment to `ch:order:<id>`.

`clock_timestamp()` matters. `now()` is fixed at the start of the transaction, so a request that waited for a lock could accept an offer that had already expired.

## Expire

One transaction: lock the order and the offer. If the offer is still PENDING and overdue, mark it EXPIRED and reduce load. After commit, queue a dispatch job. If the rider accepted first, do nothing.

## Cancel and deliver

- **Cancel:** lock the order. An open offer becomes REVOKED. Reduce load once if there was an open offer or an assigned rider.
- **Deliver:** set DELIVERED, reduce load, then wake the reconciler, because a slot is now free.

## Changes to `load`

| Event | Load |
|---|---|
| Offer created | +1 |
| Offer accepted | 0 |
| Offer expired or revoked | -1 |
| Order delivered | -1 |
| Assigned order cancelled | -1 |

Test invariant after every race test: `load = open offers + undelivered assigned orders` for every rider.

## Reconciler

Every 2 seconds. A short-lived Redis key lets one process take each turn; running twice would be safe, only wasteful:

1. Queue `expire` for PENDING offers that are overdue.
2. Queue `dispatch` for READY orders with no rider and no open offer, oldest first. Orders with no rider in range are skipped, using one Redis round trip for all of them.

This covers a crash between commit and enqueue, a lost Redis, late timers, and orders waiting for a rider. Timers are an optimisation; correctness comes from the database.

## Measured

2026-12-24, `scripts/simulator.py --orders 300 --minutes 2`, 100 riders, 10% of offers ignored, 4 processes in Docker on a 4-core laptop:

- 300 of 300 delivered, no double assignment, no rider over capacity.
- READY to first offer on the server: p50 0.22 s, p95 0.60 s, max 0.76 s.
- With one process the same load works but is slower (p95 1.7 s at half the order rate), because Python uses one core per process.

After phase 3, on 2026-12-24, same load and image with rate limits on. The laptop was also running other heavy programs:

- 300 of 300 delivered, no double assignment, no rider over capacity, every `load` correct, no 429.
- READY to first offer, from the database: p50 0.39 s, p95 1.00 s, max 2.24 s.
- The simulator printed a higher maximum. It only knows offers its riders saw, so an offer that expired unseen makes the next one look like the first.

**A failed run, and the fix (2026-12-25).** On the same laptop a run delivered only 198 of 300 in time (still no double assignment). 77 old orders without any rider nearby were in the database, and each of the 4 processes retried all of them every 2 seconds: 178 transactions a second with no traffic. With one reconciler per turn and the skip above it is 1 a second, with the same 77 orders present, and the run passed: 300 of 300, p50 0.23 s, p95 0.85 s, max 2.87 s. Other programs were also loading the laptop, so the share of each cause is not known. Both runs used 4 processes directly on Windows, which we later found leaves some connections unanswered ([D22](DECISIONS.md)); that probably added to the failure.

The current code in the Linux image with 4 processes, on 2026-12-25, with old open orders still in the database: 300 of 300, no double assignment, no errors in the log, p50 0.16 s, p95 0.86 s, max 4.36 s.

## Races to test (G1)

| # | Race | Expected |
|---|---|---|
| 1 | 20 dispatch jobs for one order at once | One open offer |
| 2 | 50 orders, one rider with capacity 2 | Two offers, load 2 |
| 3 | Same accept sent 20 times in parallel | One assignment, all 200 |
| 4 | Accept against expiry at the deadline | Exactly one wins, load correct |
| 5 | Accept against cancel | Never a cancelled order holding load |
| 6 | Old rider accepts late while the next rider holds the offer | Old rider gets 409, new offer unaffected |
| 7 | 300 orders, 100 riders, random accept, ignore and deliver | No double assignment, invariant holds |
| 8 | Worker killed mid-run, then restarted | Every order still gets offered |

## Load arithmetic

100 riders with capacity 2 give 200 slots for the grader's 300 orders. The last 100 can only be assigned after deliveries free slots. If the grader's riders never deliver, orders must wait; that is correct behaviour.

## Bonus

**B2, batching.** If a candidate already holds an assigned order from the same restaurant that is not picked up, has a free slot, and the two drops are within 1.5 km of each other, that rider is tried first. This only applies within the normal search radius. It is the one exception to "nearest first" and can be turned off with `BATCHING_ENABLED=false`. If the rider collects the first order while the second is being offered, they get the offer anyway and must come back; the race is harmless.

**B3, surge.** `surge = waiting READY orders / free slots of nearby riders`. Above 1.0, the longest wait goes first:

1. The job for an order counts the orders that became READY earlier, still wait, and are in range of one of these free riders.
2. If there are at least as many as free slots, the job makes no offer. It queues the older orders and leaves this one to the reconciler.
3. An order that a rider ignored within the cooldown does not count, so it cannot hold up the rest. Neither does an order that none of these riders can reach.

This changes assignment only, not prices. The first version let every job serve older orders itself; workers then competed for the same oldest order, and race 7 needed three times as many rider searches.
