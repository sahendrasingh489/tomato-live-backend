# 00: Overview

## Problem

Tomato delivers 50,000 orders a day in one city. When food is ready, the nearest free rider must be assigned within seconds, and the customer must see that rider move live with an ETA.

We build the backend. The graders test the API. A small web page shows it working ([phase 4](../tasks/phase-4.md)).

## The three promises

1. An order never goes to two riders.
2. A rider never holds more orders than their capacity.
3. A customer never sees a status that is not true, including from the AI.

When speed or convenience conflicts with one of these, the promise wins.

## Life of an order

1. The customer creates an order: `PLACED`.
2. A signed payment webhook arrives: `ACCEPTED`.
3. The restaurant finishes cooking: `READY`. This queues a dispatch job.
4. The worker offers the order to the nearest available rider, who has 30 seconds to accept. Otherwise the next rider gets the offer.
5. The assigned rider collects the food: `PICKED_UP`.
6. The rider hands it over: `DELIVERED`.

From creation to delivery, the customer can hold a live stream open with status, rider location and ETA.

## Roles

| Role | Can do |
|---|---|
| Customer | Create, view, track and cancel own orders; ask support |
| Restaurant | View its own orders, mark them READY, cancel before pickup |
| Rider | Send own location, see and accept own offers, pick up and deliver assigned orders |
| Admin | View any order, cancel before pickup, see delay reports |

## Scale

| Quantity | Value | Basis |
|---|---|---|
| Average order rate | 0.6 per second | 50,000 / 86,400 |
| Peak order rate | about 3 per second | Assumption: 5 times average |
| Grader's load test | 2.5 orders per second, 100 riders | 300 orders in 2 minutes, from the brief |
| Location writes | about 400 per second | Assumption: 2,000 riders online, one ping per 5 seconds |

The order rate is small. The hard parts are **correctness under concurrency** and **frequent location writes**, so the design effort goes there.

## Where the points are

| Area | Points | Phase |
|---|---|---|
| Dispatch under concurrency | 20 | 2 |
| State machine and idempotency | 15 | 1 |
| Realtime tracking and ETA | 15 | 2 |
| API design and auth | 10 | 1 |
| Location store | 10 | 2 |
| Payment webhook | 10 | 1 |
| AI support | 10 | 3 |
| Engineering | 10 | All |
| Bonus | +30 | 3 |

## Definition of done

- Every mandatory requirement in [01-requirements.md](01-requirements.md) passes its check on the live deployment.
- Our own simulator completes 300 orders with 100 riders in 2 minutes with zero double assignments and zero capacity violations.
- At least one bonus feature works live.
- The GitHub repo is public and was created after the brief unlocked.
