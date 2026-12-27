# Phase 2: Locations, dispatch, tracking

**Goal:** riders are assigned safely and tracked live. Starts after Gate 1.

## Locations (M3)

- [x] **2.1 Ping endpoint.** One Redis pipeline, no Postgres. Connect test-hook position seeding.
  Check: M3.1, M3.5.
- [x] **2.2 Nearest search with last-seen filter.**
  Check: M3.2, M3.3, including swapped latitude and longitude being caught.
- [x] **2.3 Offline sweep.** Lua script every 10 seconds.
  Check: M3.4; a ping during the sweep is kept.

## Dispatch (M4)

Read [06-dispatch.md](../specs/06-dispatch.md) first.

- [x] **2.4 Offer transaction.** Reserve load and create the offer.
  Check: races 1 and 2.
- [x] **2.5 Queue and worker.** READY adds a job after commit.
  Check: M4.1, M4.2.
- [x] **2.6 List and accept offers.**
  Check: M4.6, M4.7, race 3.
- [x] **2.7 Expiry and next rider.**
  Check: M4.3, races 4 and 6.
- [x] **2.8 Pickup, delivery and cancel release load.**
  Check: M2.5, race 5.
- [x] **2.9 Reconciler.**
  Check: M4.8, race 8.

## Tracking (M5)

- [x] **2.10 ETA as a pure function.**
  Check: one test per row of the ETA table in [02](../specs/02-architecture.md).
- [x] **2.11 SSE gateway.** Subscribe, then snapshot; heartbeat; cleanup on disconnect.
  Check: M5.1 to M5.6; 200 connects and disconnects leave no subscriptions behind.

## Prove it

- [x] **2.12 Full race suite (G1).** All eight races, with the load invariant checked after each.
  Check: 10 runs in a row pass.
- [x] **2.13 Simulator (G2).** Default 200 orders and 100 moving riders; `--orders 300 --minutes 2` copies the grader's test. It uses only the public API and reports violations and p50/p95 time to first offer.
  Check: zero violations; M4.9 met.
- [ ] **2.14 Deploy.**
  Check: **Gate 2** passes on the live URL.
