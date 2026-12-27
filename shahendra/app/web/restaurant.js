import { html, useState } from "./vendor/preact.js";
import { api, clock, itemText, rupees, setStatus, shortId, sureToCancel, useAction, usePoll } from "./lib.js";
import { Empty, Problem, Stale } from "./parts.js";

const GROUPS = [
  ["ACCEPTED", "To cook"],
  ["READY", "Ready for pickup"],
  ["PICKED_UP", "With the rider"],
  ["PLACED", "Waiting for payment"],
];

export function Restaurant({ session }) {
  const [tab, setTab] = useState("orders");
  return html`<div class="stack">
    <div class="tabs" role="group" aria-label="View">
      <button aria-pressed=${tab === "orders"} onClick=${() => setTab("orders")}>Orders</button>
      <button aria-pressed=${tab === "menu"} onClick=${() => setTab("menu")}>Menu</button>
    </div>
    ${tab === "orders" ? html`<${Kitchen} session=${session} />` : html`<${EditMenu} session=${session} />`}
  </div>`;
}

function Kitchen({ session }) {
  const [orders, error, reload] = usePoll(
    async () => (await api(session, "GET", "/api/orders?limit=100")).orders, 2500, [session.id],
  );
  const open = orders?.filter((o) => GROUPS.some(([s]) => s === o.status)) ?? [];
  const done = orders?.filter((o) => o.status === "DELIVERED").length ?? 0;
  return html`<div class="stack">
    <${Stale} error=${error} />
    ${!orders && !error && html`<p class="hint">Loading orders…</p>`}
    ${orders && !open.length && html`<${Empty} title="No open orders">New orders appear here by themselves.</${Empty}>`}
    ${GROUPS.map(([status, title]) => {
      const group = open.filter((o) => o.status === status).reverse(); // longest wait first
      return (
        group.length > 0 &&
        html`<section class="stack" key=${status}>
          <h3>${title} <span class="num">${group.length}</span></h3>
          ${group.map((o) => html`<${KitchenTicket} key=${o.id} session=${session} order=${o} onChange=${reload} />`)}
        </section>`
      );
    })}
    ${done > 0 && html`<p class="hint">${done} delivered among the last 100 orders.</p>`}
  </div>`;
}

function KitchenTicket({ session, order, onChange }) {
  const [busy, problem, act] = useAction();
  const move = (status) =>
    act(status, async () => {
      await setStatus(session, order, status);
      await onChange();
    });
  return html`<article class="ticket small ${order.status === "PLACED" ? "dim" : ""}">
    <header><b>${itemText(order.items)}</b><span class="no">${shortId(order.id)}</span></header>
    <div class="row spread bill"><span>${clock(order.created_at)}</span><b>${rupees(order.total)}</b></div>
    ${order.status === "READY" &&
    html`<p class="says">${order.rider_id ? "A rider is coming to collect it" : "Finding the nearest rider"}</p>`}
    <${Problem} text=${problem} />
    <div class="row">
      ${order.status === "ACCEPTED" &&
      html`<button class="primary" disabled=${busy} onClick=${() => move("READY")}>
        ${busy === "READY" ? "Saving…" : "Food is ready"}
      </button>`}
      ${order.status !== "PICKED_UP" &&
      html`<button class="link" disabled=${busy} onClick=${() => sureToCancel() && move("CANCELLED")}>
        ${busy === "CANCELLED" ? "Cancelling…" : "Cancel order"}
      </button>`}
    </div>
  </article>`;
}

function EditMenu({ session }) {
  const path = `/api/restaurants/${session.id}/menu`;
  const [items, error, reload] = usePoll(async () => (await api(session, "GET", path)).items, 60000, [session.id]);
  const [name, setName] = useState("");
  const [price, setPrice] = useState("");
  const [busy, problem, act] = useAction();
  const add = (e) => {
    e.preventDefault();
    act("add", async () => {
      await api(session, "POST", path, { name, price: Math.round(Number(price) * 100) });
      setName("");
      setPrice("");
      await reload();
    });
  };
  return html`<div class="stack">
    <${Stale} error=${error} />
    ${items?.length === 0 && html`<${Empty} title="Your menu is empty">Add a dish so that customers can order.</${Empty}>`}
    <ul class="list">
      ${items?.map((i) => html`<li key=${i.id} class="line"><b>${i.name}</b><span>${rupees(i.price)}</span></li>`)}
    </ul>
    <form class="stack" onSubmit=${add}>
      <h3>Add a dish</h3>
      <label>Name<input required maxlength="200" value=${name} onInput=${(e) => setName(e.target.value)} /></label>
      <label>Price in rupees<input required type="number" min="0" max="1000000" step="0.01" value=${price} onInput=${(e) => setPrice(e.target.value)} /></label>
      <${Problem} text=${problem} />
      <button class="primary" disabled=${busy}>${busy ? "Adding…" : "Add dish"}</button>
    </form>
  </div>`;
}
