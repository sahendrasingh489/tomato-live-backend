// Pieces used by several screens.
import { html, useEffect, useRef, useState } from "./vendor/preact.js";
import { useAction } from "./lib.js";

const ICONS = {
  shop: "M4 4h16l1 6a3 3 0 0 1-2 2.8V20H5v-7.2A3 3 0 0 1 3 10zm4 10v4h4v-4z",
  home: "M12 3 2 11h3v9h5v-6h4v6h5v-9h3z",
  rider:
    "M15 4a2 2 0 1 0 0-.1zM5 13a4 4 0 1 0 .1 0zm0 2a2 2 0 1 1-.1 0zm14-2a4 4 0 1 0 .1 0zm0 2a2 2 0 1 1-.1 0zM12 6 8 10l3 3v5h2v-6l-2-2 2-2 2 3h4V9h-3l-2-3z",
};

function icon(kind) {
  return L.divIcon({
    className: `pin pin-${kind}`,
    html: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[kind]}"/></svg>`,
    iconSize: [34, 34],
    iconAnchor: [17, 17],
  });
}

/** marks: {name: {lat, lng, kind, label}}. onPick makes the map a place chooser. */
export function Map({ marks, onPick, label }) {
  const box = useRef(null);
  const map = useRef(null);
  const pins = useRef({});
  const shown = useRef("");
  const pick = useRef(onPick);
  pick.current = onPick;

  useEffect(() => {
    const m = L.map(box.current, { zoomControl: false, attributionControl: false });
    L.control.attribution({ prefix: false }).addTo(m);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
    }).addTo(m);
    m.on("click", (e) => {
      const at = e.latlng.wrap();
      pick.current?.({ lat: at.lat, lng: at.lng });
    });
    map.current = m;
    const resize = new ResizeObserver(() => {
      m.invalidateSize();
      shown.current = "";
      fit();
    });
    resize.observe(box.current);
    return () => {
      resize.disconnect();
      m.remove();
      pins.current = {};
    };
  }, []);

  function fit() {
    const m = map.current;
    const points = Object.values(pins.current).map((p) => p.getLatLng());
    if (!points.length || !box.current?.clientWidth) return;
    const key = Object.keys(pins.current).sort().join();
    // Move the view only when something appears or leaves it, not on every step of the rider.
    if (key === shown.current && points.every((p) => m.getBounds().contains(p))) return;
    shown.current = key;
    if (points.length === 1) m.setView(points[0], 14, { animate: false });
    else m.fitBounds(L.latLngBounds(points), { padding: [36, 36], maxZoom: 16, animate: false });
  }

  useEffect(() => {
    const wanted = Object.entries(marks).filter(([, at]) => at);
    for (const name of Object.keys(pins.current)) {
      if (!wanted.some(([n]) => n === name)) {
        pins.current[name].remove();
        delete pins.current[name];
      }
    }
    for (const [name, at] of wanted) {
      if (pins.current[name]) pins.current[name].setLatLng(at);
      else {
        const options = { icon: icon(at.kind), title: at.label, alt: at.label, keyboard: false };
        pins.current[name] = L.marker(at, { ...options, interactive: false }).addTo(map.current);
      }
    }
    fit();
  }, [JSON.stringify(marks)]);

  return html`<div class="map ${onPick ? "map-pick" : ""}" ref=${box} role="img" aria-label=${label}></div>`;
}

/** Ask for a place: device location, or a click on the map. */
export function PlacePicker({ title, start, button, kind, onDone }) {
  const [at, setAt] = useState(start);
  const [busy, error, act] = useAction();
  const locate = () =>
    act("gps", async () => {
      if (!navigator.geolocation) throw new Error("This browser cannot share its location. Use the map.");
      const found = await new Promise((ok, fail) =>
        navigator.geolocation.getCurrentPosition(ok, fail, { enableHighAccuracy: true, timeout: 10000 }),
      ).catch(() => {
        throw new Error("Location was not shared. Click the map instead.");
      });
      setAt({ lat: found.coords.latitude, lng: found.coords.longitude });
    });
  return html`<div class="stack">
    <h3>${title}</h3>
    <${Map} marks=${{ here: { ...at, kind, label: "Chosen place" } }} onPick=${setAt} label="Map: click to choose a place" />
    <p class="hint">Click the map to move the marker.</p>
    <${Problem} text=${error} />
    <div class="row">
      <button class="primary" onClick=${() => onDone(at)}>${button}</button>
      <button onClick=${locate} disabled=${busy}>${busy ? "Finding you…" : "Use my location"}</button>
    </div>
  </div>`;
}

export const Problem = ({ text }) => text && html`<p class="problem" role="alert">${text}</p>`;

export const Stale = ({ error }) =>
  error && html`<p class="stale" role="status">${error.message} Trying again…</p>`;

export const Empty = ({ title, children }) =>
  html`<div class="empty"><strong>${title}</strong><span>${children}</span></div>`;

const STEPS = [
  ["PLACED", "Placed"],
  ["ACCEPTED", "Cooking"],
  ["READY", "Ready"],
  ["PICKED_UP", "On the way"],
  ["DELIVERED", "Delivered"],
];

export function Steps({ status }) {
  const now = STEPS.findIndex(([s]) => s === status);
  return html`<ol class="steps">
    ${STEPS.map(
      ([key, label], n) =>
        html`<li
          key=${key}
          class=${n < now || status === "DELIVERED" ? "done" : n === now ? "now" : ""}
          aria-current=${n === now ? "step" : null}
        >
          ${label}
        </li>`,
    )}
  </ol>`;
}
