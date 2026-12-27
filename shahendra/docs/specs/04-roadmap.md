# 04: Roadmap

Three phases, and a web page added afterwards. Each ends with something deployed and testable. We deploy in phase 1, because deployment problems are cheapest to find early.

| Phase | Result | Requirements | Points covered |
|---|---|---|---|
| [1](../tasks/phase-1.md) | A paid order reaches READY on the live URL | M1, M2, M6, test hook, `/docs` | 35 |
| [2](../tasks/phase-2.md) | Riders are assigned safely and tracked live | M3, M4, M5, G1, G2 | 45 |
| [3](../tasks/phase-3.md) | AI support, bonus, final verification | M7, B1, B2, B3 | 10 + 30 bonus |
| [4](../tasks/phase-4.md) | A web page that shows it all | None; optional in the brief | 0 |

The remaining 10 points (tests, deployment, docs) are earned across all phases.

## Gates

Do not start the next phase until its gate passes.

- **Gate 1:** on the live URL, a script creates actors, places an order twice with one key, pays, and marks READY. Forged and stale webhooks are rejected.
- **Gate 2:** the simulator runs 300 orders and 100 riders in 2 minutes against the live URL with zero violations, and a tracked order shows moving ETAs.
- **Gate 3:** the full checklist in [phase-3](../tasks/phase-3.md) passes on the live URL.

## If time runs short

Cut in this order: B3 surge, B2 batching, the menu endpoints, order listing. Keep B1 rate limiting, because it is the cheapest bonus. Never cut race tests, the reconciler or the live deployment.

## Risks

| Risk | Effect | Response |
|---|---|---|
| Unknown order body in the grader's tests | Many tests fail at once | Ask the organisers (Q1); accept both item forms for test-hook restaurants |
| Host sleeps when idle | Worker and timers stop | Always-on plan; see the deployment guide |
| Rate limits block the grader | Load test fails | Limit per user, well above test rates; prove it with the simulator |
| Silent riders left from an earlier test run | Offers wait 30 s on riders who never answer | They go offline after 60 s without pings |
| LLM slow or without credit | Support fails | Template fallback |
