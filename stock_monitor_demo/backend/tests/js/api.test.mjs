import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError, createApi, startPolling, withQuery } from "../../app/static/js/api.js";

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}
function htmlResponse(status) {
  return { ok: false, status, json: async () => { throw new SyntaxError("not json"); } };
}

/** A fake server: `routes` is a function (path, init) -> response. Records every call. */
function harness(routes) {
  const calls = [];
  const redirects = [];
  const api = createApi({
    fetch: async (path, init) => {
      calls.push({ path, init });
      return routes(path, init, calls);
    },
    redirect: (path) => redirects.push(path),
  });
  return { api, calls, redirects };
}

const csrfOk = (token = "tok-1") => jsonResponse(200, { csrf_token: token });

test("GET sends no CSRF header and fetches no token", async () => {
  const { api, calls } = harness(() => jsonResponse(200, { ok: 1 }));
  assert.deepEqual(await api.get("/api/v1/dashboard"), { ok: 1 });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].init.headers["X-CSRFToken"], undefined);
  assert.equal(calls[0].init.credentials, "same-origin");
  assert.equal(calls[0].init.cache, "no-store");
});

test("POST fetches a token first, sends it with a JSON body, and reuses it", async () => {
  const { api, calls } = harness((path) => (path === "/api/v1/auth/csrf" ? csrfOk("abc") : jsonResponse(201, { done: true })));
  await api.post("/api/v1/waste", { food_id: 1 });
  await api.post("/api/v1/waste", { food_id: 2 });
  assert.deepEqual(calls.map((c) => c.path), ["/api/v1/auth/csrf", "/api/v1/waste", "/api/v1/waste"]);
  assert.equal(calls[1].init.headers["X-CSRFToken"], "abc");
  assert.equal(calls[2].init.headers["X-CSRFToken"], "abc");
  assert.equal(calls[1].init.headers["Content-Type"], "application/json");
  assert.equal(calls[1].init.body, JSON.stringify({ food_id: 1 }));
});

test("a changing request without a body still sends an empty JSON object", async () => {
  const { api, calls } = harness((path) => (path === "/api/v1/auth/csrf" ? csrfOk() : jsonResponse(200, {})));
  await api.del("/api/v1/foods/1");
  assert.equal(calls[1].init.method, "DELETE");
  assert.equal(calls[1].init.body, "{}");
});

test("a token from login is used without another round trip", async () => {
  const { api, calls } = harness(() => jsonResponse(200, {}));
  api.setCsrfToken("from-login");
  await api.post("/api/v1/customers/walk-ins", { party_size: 1 });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].init.headers["X-CSRFToken"], "from-login");
});

test("an expired token is refreshed and the request retried exactly once", async () => {
  let tokenFetches = 0;
  const { api, calls } = harness((path, init) => {
    if (path === "/api/v1/auth/csrf") return csrfOk(`t${++tokenFetches}`);
    return init.headers["X-CSRFToken"] === "t2"
      ? jsonResponse(201, { ok: true })
      : jsonResponse(400, { error: { code: "csrf_failed", message: "expired" } });
  });
  assert.deepEqual(await api.post("/api/v1/waste", {}), { ok: true });
  assert.equal(calls.filter((c) => c.path === "/api/v1/waste").length, 2);
});

test("if the retry also fails the error is thrown, not retried forever", async () => {
  const { api, calls } = harness((path) =>
    path === "/api/v1/auth/csrf" ? csrfOk() : jsonResponse(400, { error: { code: "csrf_failed", message: "bad" } }));
  await assert.rejects(api.post("/api/v1/waste", {}), (e) => e instanceof ApiError && e.code === "csrf_failed");
  assert.equal(calls.filter((c) => c.path === "/api/v1/waste").length, 2);
});

test("401 sends the browser to the login page and still throws", async () => {
  const { api, redirects } = harness(() => jsonResponse(401, { error: { code: "unauthorized", message: "Authentication is required." } }));
  await assert.rejects(api.get("/api/v1/dashboard"), (e) => e.status === 401);
  assert.deepEqual(redirects, ["/login"]);
});

test("a wrong password (401 from login) does not redirect", async () => {
  const { api, redirects } = harness((path) =>
    path === "/api/v1/auth/csrf" ? csrfOk() : jsonResponse(401, { error: { code: "invalid_credentials", message: "Invalid ID or password." } }));
  await assert.rejects(api.post("/api/v1/auth/login", { login_id: "a", password: "b" }), (e) => e.code === "invalid_credentials");
  assert.deepEqual(redirects, []);
});

test("validation errors expose per-field messages and the request id", async () => {
  const { api } = harness((path) =>
    path === "/api/v1/auth/csrf"
      ? csrfOk()
      : jsonResponse(400, { error: { code: "validation_error", message: "Invalid input.", request_id: "abc123", details: { fields: { name: "Required." } } } }));
  await assert.rejects(api.post("/api/v1/foods", {}), (e) => {
    assert.deepEqual(e.fieldErrors, { name: "Required." });
    assert.equal(e.requestId, "abc123");
    return true;
  });
});

test("a non-JSON error page (for example from a proxy) never leaks its text", async () => {
  const { api } = harness(() => htmlResponse(502));
  await assert.rejects(api.get("/api/v1/dashboard"), (e) => {
    assert.equal(e.status, 502);
    assert.equal(e.message, "The request failed. Please try again.");
    return true;
  });
});

test("a network failure becomes a clear ApiError", async () => {
  const api = createApi({ fetch: async () => { throw new TypeError("Failed to fetch"); }, redirect: () => {} });
  await assert.rejects(api.get("/api/v1/dashboard"), (e) => e.code === "network_error" && e.status === 0);
});

test("only same-origin /api/ paths are accepted", async () => {
  const { api, calls } = harness(() => jsonResponse(200, {}));
  for (const bad of ["https://evil.example/api/x", "//evil.example/api/x", "/etc/passwd", "/api/../secret", "/api//x", "api/v1/x", "", null, 5]) {
    await assert.rejects(api.get(bad), TypeError, String(bad));
  }
  assert.equal(calls.length, 0);
});

test("withQuery skips empty values and encodes the rest", () => {
  assert.equal(withQuery("/api/v1/reports/daily", { from: "2026-12-01", to: "", x: undefined, y: null }), "/api/v1/reports/daily?from=2026-12-01");
  assert.equal(withQuery("/api/v1/x", {}), "/api/v1/x");
  assert.equal(withQuery("/api/v1/x", { q: "a b&c=d" }), "/api/v1/x?q=a+b%26c%3Dd");
});

// ---- polling ----------------------------------------------------------------------------
function fakeTimers() {
  const timers = new Map();
  let nextId = 1;
  return {
    setTimeout: (fn, ms) => { const id = nextId++; timers.set(id, { fn, ms }); return id; },
    clearTimeout: (id) => timers.delete(id),
    pending: () => [...timers.values()],
    /** Run the earliest pending timer; returns its delay. */
    async fire() {
      const [id, timer] = [...timers.entries()][0];
      timers.delete(id);
      await timer.fn();
      return timer.ms;
    },
  };
}
function fakeDocument() {
  const listeners = new Set();
  return {
    hidden: false,
    addEventListener: (_, fn) => listeners.add(fn),
    removeEventListener: (_, fn) => listeners.delete(fn),
    listeners,
    emit() { listeners.forEach((fn) => fn()); },
  };
}
const settle = () => new Promise((resolve) => setImmediate(resolve));

test("polling runs at once, then waits for the previous run to finish", async () => {
  const timers = fakeTimers();
  const document = fakeDocument();
  let runs = 0;
  const stop = startPolling(async () => { runs += 1; }, 5000, { env: { ...timers, document } });
  assert.equal(timers.pending()[0].ms, 0);
  await timers.fire();
  assert.equal(runs, 1);
  assert.equal(timers.pending().length, 1);
  assert.equal(timers.pending()[0].ms, 5000);
  stop();
  assert.equal(timers.pending().length, 0);
  assert.equal(document.listeners.size, 0);
});

test("polling never runs two tasks at the same time", async () => {
  const timers = fakeTimers();
  const document = fakeDocument();
  let running = 0;
  let peak = 0;
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  startPolling(async () => { running += 1; peak = Math.max(peak, running); await gate; running -= 1; }, 1000, { env: { ...timers, document } });
  const first = timers.fire();
  await settle();
  document.emit(); // becoming visible while a run is in flight must not start another
  assert.equal(timers.pending().length, 0);
  release();
  await first;
  assert.equal(peak, 1);
});

test("polling backs off after errors, reports them, and recovers after a success", async () => {
  const timers = fakeTimers();
  const document = fakeDocument();
  const errors = [];
  let fail = true;
  startPolling(async () => { if (fail) throw new Error("down"); }, 5000, { onError: (e) => errors.push(e.message), env: { ...timers, document } });
  await timers.fire();
  assert.equal(timers.pending()[0].ms, 10_000);
  await timers.fire();
  assert.equal(timers.pending()[0].ms, 20_000);
  await timers.fire();
  assert.equal(timers.pending()[0].ms, 40_000);
  await timers.fire();
  assert.equal(timers.pending()[0].ms, 60_000); // capped
  fail = false;
  await timers.fire();
  assert.equal(timers.pending()[0].ms, 5000);
  assert.equal(errors.length, 4);
});

test("a throwing error handler does not stop polling", async () => {
  const timers = fakeTimers();
  startPolling(async () => { throw new Error("x"); }, 1000, { onError: () => { throw new Error("handler bug"); }, env: { ...timers, document: fakeDocument() } });
  await timers.fire();
  assert.equal(timers.pending().length, 1);
});

test("polling pauses while the tab is hidden and resumes immediately when visible", async () => {
  const timers = fakeTimers();
  const document = fakeDocument();
  let runs = 0;
  startPolling(async () => { runs += 1; }, 5000, { env: { ...timers, document } });
  await timers.fire();
  assert.equal(runs, 1);
  document.hidden = true;
  await timers.fire(); // the scheduled tick finds the tab hidden and does nothing
  assert.equal(runs, 1);
  assert.equal(timers.pending().length, 0);
  document.hidden = false;
  document.emit();
  assert.equal(timers.pending()[0].ms, 0);
  await timers.fire();
  assert.equal(runs, 2);
});

test("PATCH is a changing request: it carries the CSRF token and a JSON body", async () => {
  const { api, calls } = harness((path) => (path === "/api/v1/auth/csrf" ? csrfOk("tok-p") : jsonResponse(200, { food: {} })));
  await api.patch("/api/v1/foods/3", { name: "New" });
  assert.equal(calls[1].init.method, "PATCH");
  assert.equal(calls[1].init.headers["X-CSRFToken"], "tok-p");
  assert.equal(calls[1].init.body, JSON.stringify({ name: "New" }));
});
