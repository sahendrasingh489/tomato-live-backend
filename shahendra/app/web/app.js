import { html, render, useEffect, useState } from "./vendor/preact.js";
import { api, setStatus, store, useAction } from "./lib.js";
import { PlacePicker, Problem } from "./parts.js";
import { Admin } from "./admin.js";
import { Customer } from "./customer.js";
import { Restaurant } from "./restaurant.js";
import { Rider } from "./rider.js";

const SCREENS = { customer: Customer, restaurant: Restaurant, rider: Rider, admin: Admin };

async function signIn(path, body) {
  const { token } = await api(null, "POST", path, body);
  return { token, ...(await api({ token }, "GET", "/api/auth/me")) };
}

function App({ demo }) {
  // One session after signing in, or {customer, restaurant, riders} in the demo.
  const [session, setSession] = useState(store.get("session"));
  const [cast, setCast] = useState(store.get("cast"));
  const [ended, setEnded] = useState(false);
  const enter = (one) => {
    store.set("session", one);
    setSession(one);
    setEnded(false);
  };
  const play = (all) => {
    store.set("cast", all);
    setCast(all);
    setEnded(false);
  };
  const leave = () => {
    if (cast) closeOrders(cast).catch(() => {}); // the demo ends even if this fails
    enter(null);
    play(null);
  };

  // Tokens last 24 hours. Check once at the start instead of failing on every request.
  useEffect(() => {
    const first = session ?? cast?.customer;
    if (!first) return;
    api(first, "GET", "/api/auth/me").catch((error) => {
      if (error.status !== 401) return;
      leave();
      setEnded(true);
    });
  }, []);

  const Screen = session && SCREENS[session.role];
  return html`
    <header class="top">
      <span class="brand">Tomato Live</span>
      ${session && html`<span class="who">${session.name}</span>`}
      ${cast && !session && html`<span class="who">Demo</span>`}
      <a href="/docs">API</a>
      ${(session || cast) && html`<button class="link" onClick=${leave}>${session ? "Sign out" : "End demo"}</button>`}
    </header>
    ${Screen
      ? html`<main class=${session.role === "admin" ? "wide-page" : "page"}><${Screen} key=${session.id} session=${session} demo=${demo} /></main>`
      : cast
        ? html`<${Demo} cast=${cast} demo=${demo} />`
        : html`<${Welcome} demo=${demo} ended=${ended} onEnter=${enter} onPlay=${play} />`}
  `;
}

function Demo({ cast, demo }) {
  const [tab, setTab] = useState("customer");
  const [rider, setRider] = useState(0);
  const [waiting, setWaiting] = useState({});
  const calls = Object.values(waiting).some(Boolean);
  // All panels stay mounted: a hidden rider must keep sending its position.
  const panel = (name, title, body) =>
    html`<section class="panel ${tab === name ? "" : "off"}" key=${name}><h2>${title}</h2>${body}</section>`;
  return html`
    <nav class="tabs switch" aria-label="Demo screens">
      ${[["customer", "Customer"], ["restaurant", "Restaurant"], ["rider", "Riders"]].map(
        ([name, label]) => html`<button key=${name} aria-pressed=${tab === name} onClick=${() => setTab(name)}>
          ${label}${name === "rider" && calls && html`<i class="call">New offer</i>`}
        </button>`,
      )}
    </nav>
    <main class="demo">
      ${panel("customer", `Customer: ${cast.customer.name}`, html`<${Customer} session=${cast.customer} demo=${demo} />`)}
      ${panel("restaurant", `Restaurant: ${cast.restaurant.name}`, html`<${Restaurant} session=${cast.restaurant} />`)}
      ${panel(
        "rider",
        "Riders",
        html`<div class="tabs" role="group" aria-label="Rider">
            ${cast.riders.map(
              (r, n) => html`<button key=${r.id} aria-pressed=${rider === n} onClick=${() => setRider(n)}>
                ${r.name}${waiting[n] > 0 && html`<i class="call">New offer</i>`}
              </button>`,
            )}
          </div>
          ${cast.riders.map(
            (r, n) => html`<div key=${r.id} hidden=${rider !== n}>
              <${Rider} session=${r} demo=${demo} onAttention=${(count) => setWaiting((old) => ({ ...old, [n]: count }))} />
            </div>`,
          )}`,
      )}
    </main>
  `;
}

// Inland cities, so that a random shift of up to 20 km never lands in the sea. Riders get offers
// from any restaurant within 10 km, so demos must not start in the same place.
const CITIES = [
  [28.61, 77.21], [12.97, 77.59], [17.39, 78.49], [18.52, 73.86], [23.02, 72.57], [26.91, 75.79], [26.85, 80.95],
  [21.15, 79.09], [22.72, 75.86], [23.26, 77.41], [26.45, 80.33], [25.59, 85.14], [30.9, 75.86], [11.02, 76.96],
  [9.93, 78.12], [12.3, 76.64], [21.25, 81.63], [23.34, 85.31], [26.22, 78.18], [25.32, 82.97], [27.18, 78.01],
  [20.0, 73.79], [19.88, 75.34], [30.73, 76.78], [26.24, 73.02], [25.18, 75.83], [23.18, 79.99], [10.79, 78.7],
];

/** Orders left open would be offered to the riders of a later demo nearby. */
async function closeOrders({ customer, restaurant }) {
  const { orders } = await api(customer, "GET", "/api/orders?limit=100");
  for (const order of orders) {
    if (order.status === "PLACED") await setStatus(customer, order, "CANCELLED");
    if (["ACCEPTED", "READY"].includes(order.status)) await setStatus(restaurant, order, "CANCELLED");
  }
}

async function startDemo() {
  const shift = () => (Math.random() - 0.5) * 0.36;
  const city = CITIES[Math.floor(Math.random() * CITIES.length)];
  const [lat, lng] = [city[0] + shift(), city[1] + shift()];
  const near = (km) => {
    const angle = Math.random() * 2 * Math.PI;
    return { lat: lat + (km * Math.sin(angle)) / 111, lng: lng + (km * Math.cos(angle)) / (111 * Math.cos((lat * Math.PI) / 180)) };
  };
  const random = () => Array.from(crypto.getRandomValues(new Uint32Array(3)), (n) => n.toString(36)).join("");
  const join = (role, name, at = {}) =>
    signIn("/api/auth/register", { role, name, email: `${random()}@demo.example`, password: random(), ...at });
  const [customer, restaurant, first, second] = await Promise.all([
    join("customer", "Asha", near(1.8)),
    join("restaurant", "Paratha Junction", near(0.2)),
    join("rider", "Ravi"),
    join("rider", "Meena"),
  ]);
  const dishes = [["Aloo Paratha", 9000], ["Paneer Tikka Roll", 14000], ["Masala Chai", 3000]];
  await Promise.all(
    dishes.map(([name, price]) => api(restaurant, "POST", `/api/restaurants/${restaurant.id}/menu`, { name, price })),
  );
  return { customer, restaurant, riders: [{ ...first, start: near(1) }, { ...second, start: near(1.6) }] };
}

function Welcome({ demo, ended, onEnter, onPlay }) {
  const [busy, problem, act] = useAction();
  return html`<main class="welcome">
    <section class="pitch">
      <h1>Follow your food from the kitchen to your door</h1>
      ${demo &&
      html`<p>Play the customer, the restaurant and two riders side by side. Nothing to fill in, and no real money.</p>
        <button class="primary big" disabled=${busy} onClick=${() => act("demo", async () => onPlay(await startDemo()))}>
          ${busy ? "Setting up the demo…" : "Start the demo"}
        </button>
        <${Problem} text=${problem} />`}
    </section>
    <${Account} ended=${ended} onEnter=${onEnter} />
  </main>`;
}

function Account({ ended, onEnter }) {
  const [create, setCreate] = useState(false);
  const [form, setForm] = useState({ role: "customer", name: "", email: "", password: "" });
  const [placing, setPlacing] = useState(false);
  const [busy, problem, act] = useAction();
  const field = (name) => ({ name, value: form[name], onInput: (e) => setForm({ ...form, [name]: e.target.value }) });
  const { email, password } = form;
  const register = (at = {}) =>
    act("send", async () => {
      setPlacing(false);
      onEnter(await signIn("/api/auth/register", { ...form, ...at }));
    });
  const submit = (e) => {
    e.preventDefault();
    if (!create) act("send", async () => onEnter(await signIn("/api/auth/login", { email, password })));
    else if (form.role === "restaurant") setPlacing(true);
    else register();
  };
  if (placing)
    return html`<section class="card"><${PlacePicker}
      title="Where is your restaurant?" kind="shop" start=${{ lat: 28.6139, lng: 77.209 }} button="Create account" onDone=${register}
    /></section>`;
  return html`<section class="card">
    <form class="stack" onSubmit=${submit}>
      <h2>${create ? "Create an account" : "Sign in"}</h2>
      ${ended && html`<p class="stale" role="status">Your last session ended. Please sign in again.</p>`}
      ${create &&
      html`<label>I am a
          <select ...${field("role")}>
            <option value="customer">Customer</option>
            <option value="restaurant">Restaurant</option>
            <option value="rider">Rider</option>
          </select>
        </label>
        <label>${form.role === "restaurant" ? "Restaurant name" : "Name"}<input required maxlength="200" autocomplete="name" ...${field("name")} /></label>`}
      <label>Email<input required type="email" autocomplete="email" ...${field("email")} /></label>
      <label>Password<input required type="password" minlength=${create ? 8 : null} autocomplete=${create ? "new-password" : "current-password"} ...${field("password")} /></label>
      <${Problem} text=${problem} />
      <button class="primary wide" disabled=${busy}>
        ${busy ? "One moment…" : !create ? "Sign in" : form.role === "restaurant" ? "Next: choose the place" : "Create account"}
      </button>
      <button type="button" class="link" onClick=${() => setCreate(!create)}>
        ${create ? "I already have an account" : "Create an account"}
      </button>
    </form>
  </section>`;
}

const config = await api(null, "GET", "/ui/config").catch(() => ({ demo: false }));
const root = document.getElementById("app");
root.textContent = "";
render(html`<${App} demo=${config.demo} />`, root);
