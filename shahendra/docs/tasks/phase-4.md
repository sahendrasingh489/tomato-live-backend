# Phase 4: Web page

**Goal:** anyone can see the system work in a browser, without `curl`. The brief calls a frontend optional, so the API stays the same for graders. Reasons are in [D21](../specs/DECISIONS.md).

- [x] **4.1 Endpoints the page needs.** `GET /api/auth/me`, `GET /api/restaurants`, `POST /api/eval/checkout`, in [05](../specs/05-api-contract.md).
  Check: `tests/integration/test_web.py`.
- [x] **4.2 Screens for customer, restaurant, rider and admin.** Ordering, test payment, live map with ETA, offers with a countdown, support questions, late orders.
  Check: new accounts complete an order in three separate browsers at phone width, with the rider's position from GPS.
- [x] **4.3 Demo.** One button creates a customer, a restaurant and two riders and shows them side by side.
  Check: in Chrome, order to delivery; an ignored offer moves to the second rider; a reload returns to the same order; ending the demo leaves no open order; no console errors.
- [x] **4.4 Same checks against the Linux image with 4 processes.**
  Check: 4.2, 4.3, the brief's checks and the 300-order load test all pass there.
- [ ] **4.5 On the live URL.** Repeat 4.3, and check that live updates are not held back by the proxy.
  Open: nothing is deployed yet.
