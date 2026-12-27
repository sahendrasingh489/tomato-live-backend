# Deployment

## Host

The dispatch worker, timers and SSE streams need a process that never sleeps. That rules out most free tiers.

| Option | Fit | Notes |
|---|---|---|
| **Railway Hobby (recommended)** | Good | $5 a month including $5 of usage; more usage is billed. Runs the app, Postgres and Redis together |
| Railway free | Poor | Services sleep when idle |
| Render free | Poor | Web service sleeps after 15 minutes; free Postgres expires after 30 days; free Redis can lose its data |

Prices and limits were checked on 2026-12-24. Check them again before paying.

## Services

1. App: built from the repo's Dockerfile, one instance, sleeping turned off.
2. PostgreSQL.
3. Redis with `maxmemory-policy noeviction`.

Keep all three in the same region, since each order makes several database calls. Migrations run before the new version starts.

## Environment

| Variable | Value |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | From the host |
| `JWT_SECRET` | Random, at least 32 bytes |
| `PAYMENT_WEBHOOK_SECRET` | `whsec_aiopen_r2_test` (required by the brief) |
| `EVAL_HOOKS_ENABLED` | `true` during evaluation |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | For the seeded admin |
| `ANTHROPIC_API_KEY` | Optional; without it, support uses templates |
| `SUPPORT_MODEL` | `claude-opus-5-6` |
| `BATCHING_ENABLED` | `true` (default) |
| `CLIENT_IP_HEADER` | `X-Real-IP` on Railway. Without it, per-address limits count all callers together |
| `RATE_LIMITS_ENABLED` | `true` (default) |
| `WEB_CONCURRENCY` | 4 (set in the image). Each process opens up to `DB_POOL_SIZE` (10) Postgres connections |
| `PORT`, `LOG_LEVEL` | From the host, `INFO` |

## Know the risk

With the test hook enabled, anyone who finds the URL can create test accounts, and the webhook secret is public in the brief. This is acceptable for an evaluation with no real data. Turn the hook off and change the secret afterwards. Set a spending limit on the Anthropic key.

## After each deployment

1. `GET /healthz` is healthy and `/docs` loads.
2. The current phase's gate passes.
3. Logs show no errors from the worker and reconciler.
4. 21 wrong logins in a minute from one network give 429, and a login from another network (such as a phone) still works. This proves `CLIENT_IP_HEADER` is right.
