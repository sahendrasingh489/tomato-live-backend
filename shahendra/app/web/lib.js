// Talking to the API, and small helpers shared by all screens.
import { useCallback, useEffect, useRef, useState } from "./vendor/preact.js";

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

// Offers count down on the server's clock, so correct for a device whose clock is wrong.
let clockSkew = 0;
export const serverNow = () => Date.now() + clockSkew;

export async function api(session, method, path, body, headers = {}) {
  const sent = { ...headers };
  if (session) sent.Authorization = `Bearer ${session.token}`;
  if (body !== undefined) sent["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: sent,
      signal: AbortSignal.timeout(15000), // one lost reply must not stop a screen for good
      body: body === undefined || typeof body === "string" ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "OFFLINE", "The server did not answer. Check your connection.");
  }
  const date = Date.parse(response.headers.get("date"));
  // The header has whole seconds, so ignore differences that small.
  if (date) clockSkew = Math.abs(date - Date.now()) > 2000 ? date - Date.now() : 0;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = data?.error;
    const detail = error?.details?.[0]?.message;
    const message = error ? error.message + (detail ? `: ${detail}` : "") : `Server error ${response.status}`;
    throw new ApiError(response.status, error?.code, message);
  }
  return data;
}

/** Calls load() now and then again `ms` after each answer. Returns [data, error, reload]. */
export function usePoll(load, ms, deps = []) {
  const [state, setState] = useState([undefined, null]);
  const run = useRef(() => {});
  useEffect(() => {
    let stopped = false;
    let timer;
    let round = 0;
    run.current = async () => {
      clearTimeout(timer);
      const mine = ++round;
      let next;
      try {
        const data = await load();
        next = () => [data, null];
      } catch (error) {
        next = ([old]) => [old, error]; // keep showing the last good data
      }
      if (stopped || mine !== round) return;
      setState(next);
      timer = setTimeout(run.current, ms);
    };
    setState([undefined, null]);
    run.current();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, deps);
  const reload = useCallback(() => run.current(), []);
  return [state[0], state[1], reload];
}

/** For buttons: [busy, error, start]. A second press while busy does nothing. */
export function useAction() {
  const [state, setState] = useState({ busy: null, error: null });
  const busy = useRef(false);
  const start = async (name, work) => {
    if (busy.current) return;
    busy.current = true;
    setState({ busy: name, error: null });
    let error = null;
    try {
      await work();
    } catch (caught) {
      error = caught.message;
    }
    busy.current = false;
    setState({ busy: null, error });
  };
  return [state.busy, state.error, start];
}

export function useNow(ms) {
  const [now, setNow] = useState(serverNow());
  useEffect(() => {
    const timer = setInterval(() => setNow(serverNow()), ms);
    return () => clearInterval(timer);
  }, [ms]);
  return now;
}

export const store = {
  get(key) {
    try {
      return JSON.parse(localStorage.getItem(`tomato:${key}`));
    } catch {
      return null;
    }
  },
  set(key, value) {
    try {
      if (value === null) localStorage.removeItem(`tomato:${key}`);
      else localStorage.setItem(`tomato:${key}`, JSON.stringify(value));
    } catch {
      // Private windows may refuse storage. The page still works until it is reloaded.
    }
  },
};

export const rupees = (paise) =>
  "₹" + (paise / 100).toLocaleString("en-IN", { minimumFractionDigits: paise % 100 ? 2 : 0 });
export const shortId = (id) => "#" + id.slice(0, 4).toUpperCase();
export const minutes = (seconds) => Math.max(1, Math.round(seconds / 60));
export const clock = (when) =>
  new Date(when).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
export const kilometres = (m) => (m < 950 ? `${Math.round(m / 50) * 50} m` : `${(m / 1000).toFixed(1)} km`);
export const itemText = (items) => items.map((i) => `${i.quantity} × ${i.name}`).join(", ");

export const FINAL = ["DELIVERED", "CANCELLED"];

const KM = 111.32;
export function distanceKm(a, b) {
  const x = (b.lng - a.lng) * Math.cos((a.lat * Math.PI) / 180);
  return Math.hypot(b.lat - a.lat, x) * KM;
}

export const sureToCancel = () => confirm("Cancel this order? This cannot be undone.");

export const setStatus = (session, order, status) =>
  api(session, "POST", `/api/orders/${order.id}/status`, { status });
