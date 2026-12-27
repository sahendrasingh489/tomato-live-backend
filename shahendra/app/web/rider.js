import { html, useEffect, useRef, useState } from "./vendor/preact.js";
import {
  api, distanceKm, itemText, kilometres, serverNow, setStatus, shortId, store, useAction, useNow, usePoll,
} from "./lib.js";
import { Empty, Map, PlacePicker, Problem, Stale } from "./parts.js";

const DELHI = { lat: 28.6139, lng: 77.209 };
const OFFER_SECONDS = 30;
const PING_MS = 5000;
const DRIVE_MS = 1000;
const DRIVE_STEPS = 15; // the pretend trip to any stop takes about this many seconds

// session.start is set only for the riders of the demo.
export function Rider({ session, demo, onAttention }) {
  const memory = `rider:${session.id}`;
  const [at, setAt] = useState(store.get(memory) ?? session.start ?? null);
  const [online, setOnline] = useState(Boolean(session.start));
  const [placing, setPlacing] = useState(false);
  const [gps, setGps] = useState(false);
  const [driving, setDriving] = useState(false);
  const [busy, problem, act] = useAction();
  const here = useRef(at);
  here.current = at;

  const [offers, offerError, reloadOffers] = usePoll(
    async () => (online ? (await api(session, "GET", `/api/riders/${session.id}/offers`)).offers : []),
    1500, [session.id, online],
  );
  const [orders, orderError, reloadOrders] = usePoll(
    async () => (await api(session, "GET", "/api/orders?limit=20")).orders, 4000, [session.id],
  );
  // Collect first, then deliver in the order the food was ready.
  const jobs = (orders ?? [])
    .filter((o) => o.status === "READY" || o.status === "PICKED_UP")
    .sort((a, b) => (a.status === "PICKED_UP") - (b.status === "PICKED_UP") || a.ready_at.localeCompare(b.ready_at));
  const next = jobs[0];
  const target = next && (next.status === "READY" ? next.pickup : next.drop);
  const arrived = Boolean(target && at && distanceKm(at, target) < 0.05);

  const ping = (point) => api(session, "POST", `/api/riders/${session.id}/location`, point).catch(() => {});
  const move = (point) => {
    here.current = point;
    setAt(point);
    store.set(memory, point);
  };

  // A rider who is silent for 60 seconds counts as offline, so send even when standing still.
  useEffect(() => {
    if (!online) return;
    const send = () => here.current && ping(here.current);
    send();
    const timer = setInterval(send, PING_MS);
    return () => clearInterval(timer);
  }, [online, session.id]);

  useEffect(() => {
    if (!online || !gps) return;
    const watch = navigator.geolocation.watchPosition(
      (p) => move({ lat: p.coords.latitude, lng: p.coords.longitude }),
      // A phone loses its position now and then and finds it again. Stop only if access was refused.
      (error) => error.code === error.PERMISSION_DENIED && setGps(false),
      { enableHighAccuracy: true },
    );
    return () => navigator.geolocation.clearWatch(watch);
  }, [online, gps]);

  useEffect(() => {
    if (!driving || !target) return setDriving(false);
    const from = here.current;
    let step = 0;
    const timer = setInterval(() => {
      step += 1;
      const part = Math.min(1, step / DRIVE_STEPS);
      const point = {
        lat: from.lat + (target.lat - from.lat) * part,
        lng: from.lng + (target.lng - from.lng) * part,
      };
      move(point);
      ping(point);
      if (part === 1) setDriving(false);
    }, DRIVE_MS);
    return () => clearInterval(timer);
  }, [driving, target?.lat, target?.lng]);

  useEffect(() => onAttention?.(offers?.length ?? 0), [offers?.length]);

  const accept = (offer) =>
    act(offer.offer_id, async () => {
      try {
        await api(session, "POST", `/api/riders/${session.id}/offers/${offer.offer_id}/accept`);
      } finally {
        await Promise.all([reloadOffers(), reloadOrders()]);
      }
    });
  const advance = () =>
    act("advance", async () => {
      await setStatus(session, next, next.status === "READY" ? "PICKED_UP" : "DELIVERED");
      await reloadOrders();
    });

  if (placing) {
    const done = (point) => {
      move(point);
      if (online) ping(point);
      setGps(false);
      setPlacing(false);
      setOnline(true);
    };
    return html`<${PlacePicker} title="Where are you now?" kind="rider" start=${at ?? DELHI} button="Go online here" onDone=${done} />`;
  }

  return html`<div class="stack">
    <div class="row spread">
      <span class="dot ${online ? "on" : ""}">${online ? "Online" : "Offline"}</span>
      ${online
        ? html`<button class="link" onClick=${() => setOnline(false)}>Go offline</button>`
        : html`<button class="primary" onClick=${() => (at ? setOnline(true) : setPlacing(true))}>Go online</button>`}
    </div>
    <${Stale} error=${offerError ?? orderError} />
    <${Problem} text=${problem} />

    ${offers?.map((o) => html`<${OfferCard} key=${o.offer_id} offer=${o} busy=${busy} onAccept=${() => accept(o)} />`)}

    ${next &&
    html`<article class="ticket small">
      <header>
        <b>${next.status === "READY" ? "Collect from the restaurant" : "Deliver to the customer"}</b>
        <span class="no">${shortId(next.id)}</span>
      </header>
      <p>${itemText(next.items)}</p>
      <p class="hint">${arrived ? "You have arrived." : at ? `${kilometres(distanceKm(at, target) * 1000)} away` : ""}</p>
      <div class="row">
        <button class=${arrived ? "primary" : ""} disabled=${busy || driving} onClick=${advance}>
          ${busy === "advance" ? "Saving…" : next.status === "READY" ? "Picked up" : "Delivered"}
        </button>
        ${demo &&
        !arrived &&
        !gps &&
        online &&
        html`<button class="primary" disabled=${driving} onClick=${() => setDriving(true)}>
          ${driving ? "Driving…" : "Simulate the drive"}
        </button>`}
      </div>
    </article>`}
    ${jobs.length > 1 &&
    html`<p class="hint">Then: ${jobs.slice(1).map((o) => `${shortId(o.id)} ${o.status === "READY" ? "to collect" : "to deliver"}`).join(", ")}</p>`}

    ${online && !next && !offers?.length &&
    html`<${Empty} title="Waiting for an order">Offers go to the nearest free rider. You have 30 seconds to accept.</${Empty}>`}
    ${!online && !next && html`<${Empty} title="You are offline">Go online to receive offers.</${Empty}>`}

    ${at &&
    html`<${Map}
      label="Map with your position and the next stop"
      marks=${{
        me: { ...at, kind: "rider", label: "You" },
        stop: target && { ...target, kind: next.status === "READY" ? "shop" : "home", label: "Next stop" },
      }}
    />`}
    ${online &&
    html`<div class="row">
      <button class="link" onClick=${() => setPlacing(true)}>Move me on the map</button>
      ${!session.start &&
      navigator.geolocation &&
      html`<button class="link" onClick=${() => setGps(!gps)}>${gps ? "Stop using my real location" : "Use my real location"}</button>`}
    </div>`}
  </div>`;
}

function OfferCard({ offer, busy, onAccept }) {
  useNow(250);
  const left = Math.max(0, (Date.parse(offer.expires_at) - serverNow()) / 1000);
  return html`<article class="offer">
    <div class="row spread">
      <span><b>New order</b><small>${kilometres(offer.distance_m)} to the restaurant</small></span>
      <span class="left" aria-label=${`${Math.ceil(left)} seconds left`}>${Math.ceil(left)} s</span>
    </div>
    <progress max=${OFFER_SECONDS} value=${left}></progress>
    <button class="primary wide" disabled=${busy || left <= 0} onClick=${onAccept}>
      ${busy === offer.offer_id ? "Accepting…" : left > 0 ? "Accept" : "Too late"}
    </button>
  </article>`;
}
