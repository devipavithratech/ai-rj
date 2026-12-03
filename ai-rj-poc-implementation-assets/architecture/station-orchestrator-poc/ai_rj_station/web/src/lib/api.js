/* Shared API helpers for the player and the admin console.
   The API is same-origin by default (nginx in production, the Vite proxy in dev). Point a page at
   another backend with ?api=http://host:8080 (and the player at another stream with ?stream=URL),
   or bake one in at build time with VITE_API_URL. */
const qs = new URLSearchParams(window.location.search);

export const API = (qs.get("api") || import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
export const STREAM_OVERRIDE = qs.get("stream");

const isJson = (r) => (r.headers.get("content-type") || "").includes("json");

/** Public (listener) API call: resolves to the JSON/text body, rejects with Error{status}. */
export async function publicApi(path, opts) {
  const r = await fetch(API + path, opts);
  const body = isJson(r) ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(new Error((body && body.detail) || r.statusText), { status: r.status });
  return body;
}

/* Admin auth (AIRJ-108/148). Normal sign-in is an email + password account: the API sets an httpOnly
   session cookie (path /api) that JavaScript never sees. Every admin call carries
   X-Requested-With: airj-admin, which the API requires for cookie-authenticated writes (CSRF).
   Break-glass: the station's ADMIN_TOKEN as a Bearer header (kept in sessionStorage for this tab). */
export const CSRF_HEADERS = { "X-Requested-With": "airj-admin" };

/** Headers for an admin request: CSRF marker, plus the Bearer token when signed in with the emergency token. */
export function authHeaders(auth) {
  const h = { ...CSRF_HEADERS };
  if (auth && auth.token) {
    h.Authorization = "Bearer " + auth.token;
    if (auth.actor) h["X-Actor"] = auth.actor;
  }
  return h;
}

function errorMessage(body, r) {
  const d = body && body.detail;
  return typeof d === "string" ? d : d && d.message ? d.message + (d.errors ? ": " + d.errors.join("; ") : "") : r.statusText;
}

/** /api/auth/* (login, logout, me, change-password). Rejects with Error{status, body}. */
export async function authApi(path, { json, auth, method } = {}) {
  const headers = authHeaders(auth);
  const opts = { method: method || (json !== undefined ? "POST" : "GET"), headers, credentials: "include" };
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(json);
  }
  const r = await fetch(API + "/api/auth" + path, opts);
  const body = isJson(r) ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(new Error(errorMessage(body, r)), { status: r.status, body });
  return body;
}

/** Admin API client. Resolves to parsed JSON, or the raw Response for non-JSON bodies (audio).
    401 -> onUnauthorised (back to sign-in); 403 password_change_required -> onPasswordChange. */
export function createAdminApi(getAuth, onUnauthorised, onPasswordChange) {
  return async function adminApi(path, { json, headers: extra, ...opts } = {}) {
    const headers = { ...authHeaders(getAuth()), ...(extra || {}) };
    if (json !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(json);
    }
    const r = await fetch(API + path, { ...opts, headers, credentials: "include" });
    if (r.status === 401) {
      onUnauthorised("Your session has ended. Please sign in again.");
      throw new Error("unauthorised");
    }
    const body = isJson(r) ? await r.json() : r;
    if (!r.ok) {
      if (r.status === 403 && body && body.detail && body.detail.code === "password_change_required" && onPasswordChange) {
        onPasswordChange();
        throw new Error("unauthorised");
      }
      throw Object.assign(new Error(errorMessage(body, r)), { status: r.status, body });
    }
    return body;
  };
}
