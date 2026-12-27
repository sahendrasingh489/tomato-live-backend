import { html } from "./vendor/preact.js";
import { api, clock, FINAL, itemText, minutes, rupees, setStatus, shortId, sureToCancel, useAction, usePoll } from "./lib.js";
import { Empty, Problem, Stale } from "./parts.js";

const REASONS = {
  PAYMENT_PENDING: "Payment missing",
  RESTAURANT_SLOW: "Slow restaurant",
  NO_RIDER_AVAILABLE: "No rider available",
  OFFERS_EXPIRED: "Riders did not answer",
  RIDER_OFFLINE: "Rider offline",
  SLOW_PICKUP: "Slow pickup",
  SLOW_TRANSIT: "Slow trip",
};

export function Admin({ session }) {
  const [report, error] = usePoll(() => api(session, "GET", "/api/ops/delays?limit=50"), 15000, [session.id]);
  const [orders, orderError, reload] = usePoll(
    async () => (await api(session, "GET", "/api/orders?limit=50")).orders, 5000, [session.id],
  );
  const counts = Object.entries(report?.counts ?? {}).sort((a, b) => b[1] - a[1]);
  const most = counts[0]?.[1] ?? 1;
  return html`<div class="admin">
    <section class="stack">
      <h2>Late orders, last 24 hours</h2>
      <${Stale} error=${error} />
      ${report && !counts.length && html`<${Empty} title="Nothing is late">Reasons appear here when an order runs late.</${Empty}>`}
      <dl class="bars">
        ${counts.map(
          ([reason, n]) => html`<div key=${reason}>
            <dt>${REASONS[reason] ?? reason}</dt>
            <dd><meter max=${most} value=${n}></meter><b>${n}</b></dd>
          </div>`,
        )}
      </dl>
      ${report?.orders.length > 0 &&
      html`<div class="scroll">
        <table>
          <thead><tr><th>Order</th><th>Main reason</th><th>Status</th><th class="n">Late by</th></tr></thead>
          <tbody>
            ${report.orders.map(
              (o) => html`<tr key=${o.order_id}>
                <td>${shortId(o.order_id)}</td><td>${REASONS[o.reason] ?? o.reason}</td><td>${label(o.status)}</td>
                <td class="n">${o.seconds_late ? `${minutes(o.seconds_late)} min` : "Not paid"}</td>
              </tr>`,
            )}
          </tbody>
        </table>
      </div>`}
    </section>
    <section class="stack">
      <h2>Latest orders</h2>
      <${Stale} error=${orderError} />
      ${orders?.length === 0 && html`<${Empty} title="No orders yet">They appear here as customers order.</${Empty}>`}
      <ul class="list">
        ${orders?.map((o) => html`<${Row} key=${o.id} session=${session} order=${o} onChange=${reload} />`)}
      </ul>
    </section>
  </div>`;
}

const label = (status) => (status[0] + status.slice(1).toLowerCase()).replace("_", " ");

function Row({ session, order, onChange }) {
  const [busy, problem, act] = useAction();
  const cancel = () =>
    sureToCancel() &&
    act("cancel", async () => {
      await setStatus(session, order, "CANCELLED");
      await onChange();
    });
  return html`<li class="line">
    <span>
      <b>${itemText(order.items)}</b>
      <small>${shortId(order.id)}, ${clock(order.created_at)}, ${rupees(order.total)}</small>
      <${Problem} text=${problem} />
    </span>
    <span class="row">
      ${!FINAL.includes(order.status) &&
      order.status !== "PICKED_UP" &&
      html`<button class="link" disabled=${busy} onClick=${cancel}>Cancel</button>`}
      <span class="tag tag-${order.status}">${label(order.status)}</span>
    </span>
  </li>`;
}
