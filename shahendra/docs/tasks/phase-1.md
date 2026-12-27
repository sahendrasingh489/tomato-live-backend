# Phase 1: Foundation, orders, payments

**Goal:** a paid order reaches READY on the live URL.

## Setup

- [x] **1.1 Project skeleton.** FastAPI app factory, config validation, JSON logging, pytest, ruff, mypy, `.gitignore`, `.env.example`.
  Check: starting without a required variable fails with a clear message.
- [x] **1.2 Docker Compose.** Postgres and Redis (`noeviction`).
  Check: `GET /healthz` reports both healthy.
- [x] **1.3 Schema and migrations.** All tables, constraints and partial indexes from [03](../specs/03-data-model.md).
  Check: tests show the database itself rejects load above capacity and a second ACCEPTED offer.
- [ ] **1.4 Public GitHub repo and CI.** CI runs ruff, mypy and tests.
  Check: CI is green, and no secrets are in the history.

## Auth (M1)

- [x] **1.5 Error format and validation.** One error handler, including 404 and 500.
  Check: M1.3, M1.4.
- [x] **1.6 Register, login, role guards, seeded admin.**
  Check: M1.1, M1.2, M1.5.
- [x] **1.7 OpenAPI at `/docs`.**
  Check: M1.6.
- [x] **1.8 Test hook `POST /api/eval/actors`.** Position seeding is connected in task 2.1.
  Check: exact response shape; 404 when the flag is off.

## Orders (M2)

- [x] **1.9 State machine as a pure function.** Input: status, target, role, payment and assignment facts.
  Check: table test over every combination.
- [x] **1.10 Create order with idempotency.** Insert with `ON CONFLICT DO NOTHING`, then compare the request hash.
  Check: M2.6, M2.7, M2.8.
- [x] **1.11 Get order, change status, menu.** Lock the row, write `order_events` in the same transaction.
  Check: M2.2 to M2.4, M2.9.

## Payments (M6)

- [x] **1.12 Signature check on raw bytes.** Timestamp window, then `hmac.compare_digest`.
  Check: M6.1, M6.2.
- [x] **1.13 Process the event once.**
  Check: M6.3 to M6.5 and every row of the webhook table in [05](../specs/05-api-contract.md).

## Deploy

- [ ] **1.14 First deployment.** Follow the [deployment guide](../guides/deployment.md).
  Check: **Gate 1** passes on the live URL.
