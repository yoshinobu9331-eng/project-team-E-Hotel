// Secure helpers for talking to the JSON API. Reuse these; do not re-implement them.
//
// What this file takes care of, so page code cannot forget it:
//   * only same-origin /api/ paths are ever called
//   * the CSRF token is fetched once and sent in X-CSRFToken on every changing request
//     (POST, PUT, PATCH, DELETE); if the server says it expired, it is refreshed and the
//     request is retried exactly once
//   * a 401 (session ended) sends the browser to /login
//   * every failure becomes an ApiError with a safe message, never raw server text
//   * polling never overlaps, pauses while the tab is hidden, and backs off on errors
//
// No tokens or passwords are ever stored in localStorage/sessionStorage/cookies by this code.

export class ApiError extends Error {
  constructor(status, code, message, details = null, requestId = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details; // for validation errors: {fields: {name: "message"}}
    this.requestId = requestId; // quote this when reporting a problem
  }

  /** Per-field messages of a 400 validation_error, or {}. */
  get fieldErrors() {
    return (this.details && this.details.fields) || {};
  }
}

const CHANGING = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const LOGIN_PATH = "/login";

export function createApi(env = {}) {
  const fetchImpl = env.fetch || ((...args) => globalThis.fetch(...args));
  const goTo = env.redirect || ((path) => globalThis.location.assign(path));
  let csrfToken = null;

  async function readJson(response) {
    try {
      return await response.json();
    } catch {
      return null;
    }
  }

  async function loadCsrfToken() {
    const response = await fetchImpl("/api/v1/auth/csrf", {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
      headers: { Accept: "application/json" },
    });
    const body = await readJson(response);
    if (!response.ok || !body || typeof body.csrf_token !== "string") {
      throw new ApiError(response.status, "csrf_unavailable", "Could not start a secure session. Reload the page.");
    }
    csrfToken = body.csrf_token;
    return csrfToken;
  }

  function toError(response, body) {
    const error = body && body.error ? body.error : {};
    return new ApiError(
      response.status,
      typeof error.code === "string" ? error.code : "http_error",
      typeof error.message === "string" ? error.message : "The request failed. Please try again.",
      error.details || null,
      typeof error.request_id === "string" ? error.request_id : null,
    );
  }

  async function send(method, path, body, retryOnCsrf) {
    const changing = CHANGING.has(method);
    const headers = { Accept: "application/json" };
    if (changing) {
      headers["X-CSRFToken"] = csrfToken || (await loadCsrfToken());
    }
    const init = { method, headers, credentials: "same-origin", cache: "no-store" };
    if (body !== undefined && body !== null) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    } else if (changing) {
      headers["Content-Type"] = "application/json";
      init.body = "{}";
    }

    let response;
    try {
      response = await fetchImpl(path, init);
    } catch {
      throw new ApiError(0, "network_error", "Cannot reach the server. Check the connection.");
    }
    const payload = await readJson(response);
    if (response.ok) {
      return payload;
    }
    const error = toError(response, payload);
    if (error.code === "csrf_failed" && retryOnCsrf) {
      csrfToken = null;
      await loadCsrfToken();
      return send(method, path, body, false);
    }
    if (response.status === 401 && path !== "/api/v1/auth/login") {
      goTo(LOGIN_PATH);
    }
    throw error;
  }

  /**
   * Call the API. `path` must start with /api/. Returns the parsed JSON body.
   * Throws ApiError on any failure.
   */
  async function api(method, path, body) {
    if (typeof path !== "string" || !path.startsWith("/api/") || path.includes("//") || path.includes("..")) {
      throw new TypeError("api(): path must be a same-origin /api/ path");
    }
    return send(String(method).toUpperCase(), path, body, true);
  }

  return {
    api,
    get: (path) => api("GET", path),
    post: (path, body) => api("POST", path, body),
    patch: (path, body) => api("PATCH", path, body),
    del: (path) => api("DELETE", path),
    /** Use the token returned by the login response (the old one is invalid after login). */
    setCsrfToken(token) {
      csrfToken = typeof token === "string" ? token : null;
    },
    forgetCsrfToken() {
      csrfToken = null;
    },
  };
}

// The instance the pages use.
export const { api, get, post, patch, del, setCsrfToken, forgetCsrfToken } = createApi();

/**
 * Query string for an API path. Skips undefined/null/empty values.
 * Example: withQuery("/api/v1/reports/daily", {from: "2026-12-01"})
 */
export function withQuery(path, params) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params || {})) {
    if (value !== undefined && value !== null && value !== "") {
      query.set(name, String(value));
    }
  }
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

/**
 * Call `task` again and again, `intervalMs` after the previous call FINISHED.
 *  - never two calls at once
 *  - paused while the tab is hidden; refreshes as soon as it is visible again
 *  - after errors the wait doubles (up to 60 s) and returns to normal after a success
 * Returns stop(). `onError(error)` is called for every failure (e.g. to show "offline").
 */
export function startPolling(task, intervalMs, { onError, env = {} } = {}) {
  const doc = env.document || globalThis.document;
  const setTimer = env.setTimeout || globalThis.setTimeout.bind(globalThis);
  const clearTimer = env.clearTimeout || globalThis.clearTimeout.bind(globalThis);
  const MAX_WAIT_MS = 60_000;

  let stopped = false;
  let timer = null;
  let running = false;
  let failures = 0;

  const hidden = () => Boolean(doc && doc.hidden);

  function schedule(delay) {
    if (stopped) return;
    clearTimer(timer);
    timer = setTimer(tick, delay);
  }

  async function tick() {
    timer = null;
    if (stopped || running) return;
    if (hidden()) return; // resumes from the visibilitychange handler
    running = true;
    try {
      await task();
      failures = 0;
    } catch (error) {
      failures += 1;
      if (onError) {
        try {
          onError(error);
        } catch {
          /* a broken error handler must not stop polling */
        }
      }
    } finally {
      running = false;
    }
    schedule(Math.min(intervalMs * 2 ** failures, MAX_WAIT_MS));
  }

  function onVisibility() {
    if (!hidden() && !stopped && !running) {
      schedule(0);
    }
  }

  if (doc && doc.addEventListener) {
    doc.addEventListener("visibilitychange", onVisibility);
  }
  schedule(0);

  return function stop() {
    stopped = true;
    clearTimer(timer);
    if (doc && doc.removeEventListener) {
      doc.removeEventListener("visibilitychange", onVisibility);
    }
  };
}
