# Tomato Live: planning docs

Spec-driven project: the specs are written first, and code follows them. If code and spec disagree, fix one of them in the same change.

**Status:** all phases are built and tested locally. Nothing is deployed yet, and the support answers have not been run against the real model. Progress is ticked in [tasks/](tasks/phase-4.md).

## Reading order

| File | What it answers |
|---|---|
| [Tomato Live.pdf](Tomato%20Live.pdf) | The original brief. It wins over everything here. |
| [REPORT.md](REPORT.md) | What was built, how it was tested, what remains |
| [specs/00-overview.md](specs/00-overview.md) | What are we building, and what does success mean? |
| [specs/01-requirements.md](specs/01-requirements.md) | What exactly must work, and how do we check it? |
| [specs/02-architecture.md](specs/02-architecture.md) | Which parts exist and how do they talk? |
| [specs/03-data-model.md](specs/03-data-model.md) | Tables, constraints, Redis keys, state machine |
| [specs/04-roadmap.md](specs/04-roadmap.md) | In what order do we build? |
| [specs/05-api-contract.md](specs/05-api-contract.md) | Endpoints, bodies, errors, events |
| [specs/06-dispatch.md](specs/06-dispatch.md) | Deep dive on the riskiest module |
| [specs/DECISIONS.md](specs/DECISIONS.md) | What we chose and why, plus open questions |
| [specs/PARKING-LOT.md](specs/PARKING-LOT.md) | What we are deliberately not building |
| [tasks/phase-1.md](tasks/phase-1.md) | Foundation, auth, orders, payments |
| [tasks/phase-2.md](tasks/phase-2.md) | Locations, dispatch, tracking |
| [tasks/phase-3.md](tasks/phase-3.md) | AI support, bonus, load test, final deploy |
| [tasks/phase-4.md](tasks/phase-4.md) | Web page and demo |
| [guides/deployment.md](guides/deployment.md) | Where and how it is deployed |
| [guides/walkthrough.md](guides/walkthrough.md) | Answers to the walkthrough questions |

## Working rules

1. Take tasks in order. A task is done only when its check passes.
2. Every requirement has an ID (M1.1, M4.3). Use it in test names and commits.
3. A new choice goes in DECISIONS. A new idea goes in PARKING-LOT, not in the code.
