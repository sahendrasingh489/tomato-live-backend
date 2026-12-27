import { html, useEffect, useMemo, useRef, useState } from "./vendor/preact.js";
import {
  api, clock, FINAL, itemText, kilometres, minutes, rupees, serverNow, setStatus, shortId, store, sureToCancel, useAction, usePoll,
} from "./lib.js";
import { Empty, Map, PlacePicker, Problem, Stale, Steps } from "./parts.js";

const DELHI = { lat: 28.6139, lng: 77.209 };

export function Customer({ session, demo }) {
  const saved = session.lat == null ? null : { lat: session.lat, lng: session.lng };
  const [home, setHome] = useState(store.get(`home:${session.id}`) ?? saved);
  const [view, setView] = useState({ name: "shops" });
  const [orders, error, reload] = usePoll(
    async () => (await api(session, "GET", "/api/orders?limit=20")).orders, 5000, [session.id],
  );

  // After a reload, go back to the order that is still on its way.
  const resumed = useRef(false);
  useEffect(() => {
    if (!orders || resumed.current) return;
    resumed.current = true;
    const active = orders.find((o) => !FINAL.includes(o.status));
    if (active) setView({ name: "order", id: active.id });
  }, [orders]);

  if (!home || view.name === "home") {
    const done = (at) => {
      store.set(`home:${session.id}`, at);
      setHome(at);
      setView({ name: "shops" });
    };
    return html`<${PlacePicker}
      title="Where should we deliver?" kind="home" start=${home ?? DELHI} button="Deliver here" onDone=${done}
    />`;
  }
  if (view.name === "order") {
    const back = () => {
      reload();
      setView({ name: "shops" });
    };
    return html`<${Tracking} key=${view.id} session=${session} id=${view.id} demo=${demo} onBack=${back} />`;
  }
  if (view.name === "menu") {
    const placed = (order) => {
      reload();
      setView({ name: "order", id: order.id });
    };
    return html`<${Menu} session=${session} shop=${view.shop} home=${home} onBack=${() => setView({ name: "shops" })} onPlaced=${placed} />`;
  }
  return html`<div class="stack">
    <${Stale} error=${error} />
    <${Shops} session=${session} home=${home} onOpen=${(shop) => setView({ name: "menu", shop })} onMove=${() => setView({ name: "home" })} />
    ${orders?.length > 0 &&
    html`<section class="stack">
      <h3>Your orders</h3>
      <ul class="list">
        ${orders.map(
          (o) => html`<li key=${o.id}>
            <button class="line" onClick=${() => setView({ name: "order", id: o.id })}>
              <span><b>${itemText(o.items)}</b><small>${shortId(o.id)}, ${clock(o.created_at)}</small></span>
              <span class="tag tag-${o.status}">${LABEL[o.status]}</span>
            </button>
          </li>`,
        )}
      </ul>
    </section>`}
  </div>`;
}

const LABEL = {
  PLACED: "To pay", ACCEPTED: "Cooking", READY: "Ready", PICKED_UP: "On the way",
  DELIVERED: "Delivered", CANCELLED: "Cancelled",
};

function Shops({ session, home, onOpen, onMove }) {
  const [shops, error] = usePoll(
    async () =>
      (await api(session, "GET", `/api/restaurants?lat=${home.lat}&lng=${home.lng}`)).restaurants,
    30000, [session.id, home.lat, home.lng],
  );
  return html`<section class="stack">
    <div class="row spread">
      <h3>Restaurants near you</h3>
      <button class="link" onClick=${onMove}>Change address</button>
    </div>
    <${Stale} error=${error} />
    ${!shops && !error && html`<p class="hint">Looking around…</p>`}
    ${shops?.length === 0 &&
    html`<${Empty} title="No restaurants within 10 km">Choose another address to see more.</${Empty}>`}
    <ul class="list">
      ${shops?.map(
        (s) => html`<li key=${s.id}>
          <button class="line" onClick=${() => onOpen(s)}>
            <b>${s.name}</b><small>${kilometres(s.distance_m)}</small>
          </button>
        </li>`,
      )}
    </ul>
  </section>`;
}

function Menu({ session, shop, home, onBack, onPlaced }) {
  const [menu, error] = usePoll(
    async () => (await api(session, "GET", `/api/restaurants/${shop.id}/menu`)).items, 60000, [shop.id],
  );
  const [cart, setCart] = useState({});
  const [busy, problem, act] = useAction();
  // One key per cart: pressing again after a lost connection cannot order twice.
  const key = useMemo(() => newKey(), [JSON.stringify(cart)]);
  const chosen = (menu ?? []).filter((i) => cart[i.id]);
  const total = chosen.reduce((sum, i) => sum + i.price * cart[i.id], 0);
  const change = (id, by) => setCart({ ...cart, [id]: Math.min(20, Math.max(0, (cart[id] ?? 0) + by)) });
  const order = () =>
    act("order", async () => {
      const items = chosen.map((i) => ({ menu_item_id: i.id, quantity: cart[i.id] }));
      const body = { restaurant_id: shop.id, items, drop: home };
      onPlaced(await api(session, "POST", "/api/orders", body, { "Idempotency-Key": key }));
    });
  return html`<div class="stack">
    <button class="link back" onClick=${onBack}>All restaurants</button>
    <h3>${shop.name}</h3>
    <${Stale} error=${error} />
    ${menu?.length === 0 && html`<${Empty} title="Nothing on the menu yet">Try another restaurant.</${Empty}>`}
    <ul class="list">
      ${menu?.map(
        (i) => html`<li key=${i.id} class="line">
          <span><b>${i.name}</b><small>${rupees(i.price)}</small></span>
          ${i.available
            ? html`<span class="count">
                <button aria-label=${`Remove one ${i.name}`} disabled=${!cart[i.id]} onClick=${() => change(i.id, -1)}>−</button>
                <output>${cart[i.id] ?? 0}</output>
                <button aria-label=${`Add one ${i.name}`} onClick=${() => change(i.id, 1)}>+</button>
              </span>`
            : html`<small>Sold out</small>`}
        </li>`,
      )}
    </ul>
    <${Problem} text=${problem} />
    <button class="primary wide" disabled=${!total || busy} onClick=${order}>
      ${busy ? "Placing order…" : total ? `Place order, ${rupees(total)}` : "Add something to order"}
    </button>
  </div>`;
}

// crypto.randomUUID exists only on https and localhost.
const newKey = () => Array.from(crypto.getRandomValues(new Uint32Array(4)), (n) => n.toString(16)).join("-");

/** Follows one order through the live stream. */
function useTracking(session, id) {
  const [live, setLive] = useState(null);
  const [lost, setLost] = useState(false);
  useEffect(() => {
    let source;
    let timer;
    const connect = () => {
      source = new EventSource(`/api/orders/${id}/track?token=${encodeURIComponent(session.token)}`);
      const whole = (e) => {
        const data = JSON.parse(e.data);
        setLost(false);
        setLive(data);
        if (FINAL.includes(data.status)) source.close();
      };
      source.addEventListener("snapshot", whole);
      source.addEventListener("status", whole);
      source.addEventListener("location", (e) => {
        const { lat, lng, eta_seconds, eta_at } = JSON.parse(e.data);
        setLive((old) => old && { ...old, rider: { ...old.rider, lat, lng }, eta_seconds, eta_at });
      });
      source.onerror = () => {
        setLost(true);
        // The browser reconnects by itself, except after an error reply.
        if (source.readyState === EventSource.CLOSED) timer = setTimeout(connect, 3000);
      };
    };
    connect();
    return () => {
      clearTimeout(timer);
      source.close();
    };
  }, [id, session.token]);
  return [live, lost];
}

const SAYS = {
  PLACED: "Pay to send your order to the kitchen",
  ACCEPTED: "The restaurant is cooking your food",
  PICKED_UP: "Your food is on its way",
  DELIVERED: "Delivered. Enjoy your meal!",
  CANCELLED: "This order was cancelled",
};

function Tracking({ session, id, demo, onBack }) {
  const [live, lost] = useTracking(session, id);
  const [order, error] = usePoll(() => api(session, "GET", `/api/orders/${id}`), 60000, [id, live?.status]);
  const [busy, problem, act] = useAction();
  if (!order) return html`<p class="hint">${error ? error.message : "Opening your order…"}</p>`;

  const status = live?.status ?? order.status;
  const says =
    status === "READY"
      ? live?.rider_id ? "A rider is coming to collect it" : "Your food is ready. Finding a rider"
      : SAYS[status];
  const eta = live ? live.eta_seconds : order.eta_seconds;
  const pay = () =>
    act("pay", async () => {
      const signed = await api(session, "POST", "/api/eval/checkout", { order_id: id });
      // The page delivers the event to the same webhook a payment provider would call.
      await api(null, "POST", "/api/payments/webhook", signed.payload, { "X-Signature": signed.signature });
    });
  const cancel = () => sureToCancel() && act("cancel", () => setStatus(session, order, "CANCELLED"));

  return html`<div class="stack">
    <button class="link back" onClick=${onBack}>All restaurants</button>
    <article class="ticket">
      <header>
        <span class="eta">
          ${eta > 0
            ? html`<b>${minutes(eta)}</b> min<small>around ${clock(serverNow() + eta * 1000)}</small>`
            : html`<b>${LABEL[status]}</b>`}
        </span>
        <span class="no">${shortId(id)}</span>
      </header>
      <p class="says" aria-live="polite">${says}</p>
      ${status !== "CANCELLED" && html`<${Steps} status=${status} />`}
      ${lost && !FINAL.includes(status) && html`<p class="stale" role="status">Live updates paused. Reconnecting…</p>`}
      ${status !== "PLACED" &&
      status !== "CANCELLED" &&
      html`<${Map}
        label="Map with the restaurant, your address and the rider"
        marks=${{
          shop: { ...order.pickup, kind: "shop", label: "Restaurant" },
          home: { ...order.drop, kind: "home", label: "Your address" },
          rider: live?.rider?.lat != null && !FINAL.includes(status)
            ? { lat: live.rider.lat, lng: live.rider.lng, kind: "rider", label: "Rider" }
            : null,
        }}
      />`}
      <div class="row spread bill"><span>${itemText(order.items)}</span><b>${rupees(order.total)}</b></div>
      <${Problem} text=${problem} />
      ${status === "PLACED" &&
      (demo
        ? html`<button class="primary wide" disabled=${busy} onClick=${pay}>
            ${busy === "pay" ? "Paying…" : `Pay ${rupees(order.total)}`}
          </button>
          <p class="hint">Test payment. No money moves.</p>`
        : html`<p class="hint">Waiting for the payment provider to confirm.</p>`)}
      ${["PLACED", "ACCEPTED"].includes(status) &&
      html`<button class="link" disabled=${busy} onClick=${cancel}>
        ${busy === "cancel" ? "Cancelling…" : "Cancel order"}
      </button>`}
      ${status === "CANCELLED" && order.refund_due && html`<p class="hint">A refund is due for this order.</p>`}
    </article>
    <${Support} session=${session} id=${id} />
  </div>`;
}

function Support({ session, id }) {
  const [text, setText] = useState("");
  const [talk, setTalk] = useState([]);
  const [busy, problem, act] = useAction();
  const ask = (question) =>
    act("ask", async () => {
      const reply = await api(session, "POST", "/api/support/ask", { question, order_id: id });
      setTalk((old) => [...old, { question, ...reply }]);
      setText("");
    });
  const submit = (e) => {
    e.preventDefault();
    if (text.trim()) ask(text.trim());
  };
  return html`<section class="stack support">
    <h3>Need help with this order?</h3>
    <div class="talk" aria-live="polite">
      ${talk.map(
        (t, n) => html`<p class="mine" key=${`q${n}`}>${t.question}</p>
          <p class="theirs" key=${`a${n}`}>${t.answer}<small>${t.source === "llm" ? "AI answer" : "Automatic answer"}</small></p>`,
      )}
    </div>
    <div class="row">
      ${["Where is my order?", "Why is it late?"].map(
        (q) => html`<button class="chip" key=${q} disabled=${busy} onClick=${() => ask(q)}>${q}</button>`,
      )}
    </div>
    <form class="row" onSubmit=${submit}>
      <input aria-label="Your question" placeholder="Ask in English or Hindi" maxlength="500" value=${text} onInput=${(e) => setText(e.target.value)} />
      <button disabled=${busy || !text.trim()}>${busy ? "Asking…" : "Ask"}</button>
    </form>
    <${Problem} text=${problem} />
  </section>`;
}
