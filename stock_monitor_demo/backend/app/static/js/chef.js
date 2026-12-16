import { ApiError, del, get, patch, post, startPolling } from "./api.js";
import { AlertTracker, createSoundPlayer } from "./alerts.js";
import { el, formatGrams, formatPercent, formatTime, setChildren, STATUS_LABELS } from "./dom.js";
import { describeError, runAction, showMessage, wireLogout } from "./ui.js";

const POLL_MS = 5000;
const $ = (id) => document.getElementById(id);
const STATUS_LABELS_JA = { normal: "正常", low: "残りわずか", refill_required: "補充してください", no_data: "データ待ち" };
const statusText = (status) => `${STATUS_LABELS_JA[status] || ""} / ${STATUS_LABELS[status] || status}`;

const tracker = new AlertTracker();
const sound = createSoundPlayer($("alert-sound"));
let latest = { foods: [], alerts: [] };

wireLogout($("logout-button"));

// ---- sound ---------------------------------------------------------------------------
function showSoundState() {
  const state = $("sound-state");
  state.textContent = sound.enabled ? "Sound is ON" : "Sound is OFF (browsers need one click)";
  state.className = sound.enabled ? "on" : "off";
  $("sound-button").textContent = sound.enabled ? "Turn sound off" : "Enable alert sound";
}
$("sound-button").addEventListener("click", async () => {
  if (sound.enabled) sound.disable();
  else await sound.enable();
  showSoundState();
});
showSoundState();

// ---- rendering -----------------------------------------------------------------------
function renderAlerts(alerts) {
  const banner = $("alert-banner");
  if (alerts.length === 0) {
    banner.hidden = true;
    return;
  }
  const items = alerts.map((alert) =>
    el("span", { class: "alert-item" },
      `${alert.name} (${formatPercent(alert.remaining_percent)})`,
      tracker.isAcknowledged(alert.food_id)
        ? el("em", {}, "muted")
        : el("button", { type: "button", "data-mute": alert.food_id }, "Mute")),
  );
  setChildren(banner, el("strong", {}, "⚠ 補充してください / REFILL REQUIRED: "), ...items);
  banner.hidden = false;
}

function renderSummary(data) {
  const counts = data.summary.status_counts;
  $("count-total").textContent = data.summary.foods_total;
  $("count-normal").textContent = counts.normal || 0;
  $("count-low").textContent = counts.low || 0;
  $("count-refill").textContent = counts.refill_required || 0;
  $("count-nodata").textContent = counts.no_data || 0;
  $("count-offline").textContent = data.summary.devices_offline;
}

function dishRow(food) {
  const device = food.device;
  const tray = device
    ? [device.code, " ", el("span", { class: device.online ? "badge" : "badge offline" }, device.online ? "online" : "OFFLINE")]
    : "none";
  const age = device && !device.online && device.reading_age_seconds !== null
    ? el("div", { class: "note" }, `Last data ${Math.round(device.reading_age_seconds / 60)} min ago: the % may be old`)
    : null;
  return el("tr", { class: `status-${food.status}` },
    el("td", {}, food.name),
    el("td", {}, food.remaining_percent === null
      ? "-"
      : [el("progress", { max: 100, value: Math.min(food.remaining_percent, 100), "aria-label": "remaining" }), " ", formatPercent(food.remaining_percent)]),
    el("td", {}, el("span", { class: "status-label" }, statusText(food.status))),
    el("td", { class: "num" }, formatGrams(food.net_weight_g)),
    el("td", { class: "num" }, formatGrams(food.baseline_weight_g)),
    el("td", {}, tray, age),
    el("td", {}, formatTime(food.last_reading_at)),
    el("td", { class: "actions" },
      el("button", { type: "button", class: "primary", "data-refill": food.id }, "補充 Refill"),
      el("button", { type: "button", "data-waste": food.id }, "Loss"),
      el("button", { type: "button", "data-edit": food.id }, "Edit"),
      el("button", { type: "button", class: "danger", "data-delete": food.id }, "Delete")),
  );
}

function renderDishes() {
  const needle = $("dish-search").value.trim().toLowerCase();
  const wanted = $("status-filter").value;
  const rows = latest.foods
    .filter((food) => (wanted === "all" || food.status === wanted) && food.name.toLowerCase().includes(needle))
    .map(dishRow);
  setChildren($("dish-rows"), ...(rows.length
    ? rows
    : [el("tr", {}, el("td", { colspan: 8, class: "empty" }, latest.foods.length ? "No matching food found." : "No food registered yet."))]));
}

function renderReservations(reservations) {
  setChildren($("reservation-list"), ...reservations.map((r) =>
    el("li", {},
      el("span", {}, `#${r.id}: ${r.party_size} people ${r.reference_label || ""} ${r.reservation_time ? formatTime(r.reservation_time) : ""}`),
      el("button", { type: "button", "data-checkin": r.id }, "Check in"),
      el("button", { type: "button", "data-cancel": r.id }, "Cancel"))));
}

async function refresh() {
  const data = await get("/api/v1/dashboard");
  latest = data;
  renderSummary(data);
  renderDishes();
  $("current-count").textContent = data.customers.current_count;
  $("expected-count").textContent = data.customers.expected_count;
  renderReservations(data.reservations);
  const { play } = tracker.update(data.alerts, Date.now());
  renderAlerts(data.alerts);
  if (play) {
    const played = await sound.play();
    if (!played) showSoundState();
  }
  showMessage($("connection-state"), "");
}

const stopPolling = startPolling(refresh, POLL_MS, {
  onError: (error) => showMessage($("connection-state"), `Connection problem: ${error.message}`, { error: true }),
});
globalThis.addEventListener("pagehide", stopPolling);
// Show the effect of an action at once instead of waiting for the next poll.
const reloadSoon = () => refresh().catch(() => {});

$("dish-search").addEventListener("input", renderDishes);
$("status-filter").addEventListener("change", renderDishes);

// ---- dialogs ---------------------------------------------------------------------------
const message = $("action-message");

function clearErrors(form) {
  for (const node of form.querySelectorAll("[data-error-for]")) {
    node.textContent = "";
    node.hidden = true;
  }
}

/** Show the server's per-field messages next to the fields; anything else goes to the form. */
function showErrors(form, error) {
  clearErrors(form);
  const fields = error instanceof ApiError ? error.fieldErrors : {};
  let shown = 0;
  for (const [field, text] of Object.entries(fields)) {
    const node = form.querySelector(`[data-error-for="${field}"]`);
    if (node) {
      node.textContent = text;
      node.hidden = false;
      shown += 1;
    }
  }
  if (shown < Object.keys(fields).length || shown === 0) {
    const general = form.querySelector('[data-error-for="_form"]');
    general.textContent = describeError(error);
    general.hidden = false;
  }
}

/** Send a dialog's form; close the dialog on success. Returns {ok, error}. */
async function submitDialog(dialog, form, send, successText) {
  clearErrors(form);
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await send();
    dialog.close();
    showMessage(message, successText);
    await reloadSoon();
    return { ok: true, error: null };
  } catch (error) {
    showErrors(form, error);
    return { ok: false, error };
  } finally {
    submit.disabled = false;
  }
}

for (const dialog of document.querySelectorAll("dialog")) {
  dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close());
}

const number = (text) => (text === null || text.trim() === "" ? null : Number(text));
let editingId = null;
let refillingId = null;
let wastingId = null;

const editForm = $("edit-form");
editForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = { name: editForm.elements.name.value.trim() };
  const low = number(editForm.elements.low_threshold_percent.value);
  const refill = number(editForm.elements.refill_threshold_percent.value);
  if (low !== null) body.low_threshold_percent = low;
  if (refill !== null) body.refill_threshold_percent = refill;
  await submitDialog($("edit-dialog"), editForm, () => patch(`/api/v1/foods/${editingId}`, body), "Dish updated.");
});

const refillForm = $("refill-form");
refillForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = { baseline_weight_g: number(refillForm.elements.baseline_weight_g.value) };
  const amount = number(refillForm.elements.amount_g.value);
  if (amount !== null) body.amount_g = amount;
  const note = refillForm.elements.note.value.trim();
  if (note) body.note = note;
  const { ok, error } = await submitDialog(
    $("refill-dialog"), refillForm, () => post(`/api/v1/foods/${refillingId}/refills`, body), "Refill recorded.",
  );
  // The sensor could not tell how much was added: let the chef type it.
  if (!ok && error instanceof ApiError && ["no_increase_detected", "sensor_unavailable"].includes(error.code)) {
    $("refill-amount-field").hidden = false;
    refillForm.elements.amount_g.focus();
  }
});

const wasteForm = $("waste-form");
wasteForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = {
    food_id: wastingId,
    leftover_weight_g: number(wasteForm.elements.leftover_weight_g.value),
    discarded_weight_g: number(wasteForm.elements.discarded_weight_g.value),
    reason: wasteForm.elements.reason.value,
  };
  const note = wasteForm.elements.note.value.trim();
  if (note) body.note = note;
  await submitDialog($("waste-dialog"), wasteForm, () => post("/api/v1/waste", body), "Food loss recorded.");
});

function openDialog(dialog, form) {
  form.reset();
  clearErrors(form);
  dialog.showModal();
}

// ---- actions (event delegation: one listener, no inline handlers) --------------------------
const foodById = (id) => latest.foods.find((food) => food.id === Number(id));

document.addEventListener("click", async (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const data = button.dataset;

  if (data.mute) {
    tracker.acknowledge(Number(data.mute));
    renderAlerts(latest.alerts);
  } else if (data.edit) {
    const food = foodById(data.edit);
    if (!food) return;
    editingId = food.id;
    openDialog($("edit-dialog"), editForm);
    $("edit-title").textContent = `Edit: ${food.name}`;
    editForm.elements.name.value = food.name;
    editForm.elements.low_threshold_percent.value = food.thresholds.low_percent;
    editForm.elements.refill_threshold_percent.value = food.thresholds.refill_percent;
  } else if (data.refill) {
    const food = foodById(data.refill);
    if (!food) return;
    refillingId = food.id;
    openDialog($("refill-dialog"), refillForm);
    $("refill-amount-field").hidden = true;
    $("refill-title").textContent = `Refill: ${food.name}`;
    refillForm.elements.baseline_weight_g.value = food.baseline_weight_g;
  } else if (data.waste) {
    const food = foodById(data.waste);
    if (!food) return;
    wastingId = food.id;
    openDialog($("waste-dialog"), wasteForm);
    $("waste-title").textContent = `Record food loss: ${food.name}`;
  } else if (data.delete) {
    if (!globalThis.confirm("Delete this dish? Record any food loss first. History is kept.")) return;
    await runAction(message, () => del(`/api/v1/foods/${data.delete}`), "Dish deleted.");
    await reloadSoon();
  } else if (data.checkin) {
    await runAction(message, () => post(`/api/v1/reservations/${data.checkin}/check-in`), "Checked in.");
    await reloadSoon();
  } else if (data.cancel) {
    await runAction(message, () => post(`/api/v1/reservations/${data.cancel}/cancel`), "Reservation cancelled.");
    await reloadSoon();
  }
});

$("walk-in-button").addEventListener("click", async () => {
  await runAction(message, () => post("/api/v1/customers/walk-ins", { party_size: Number($("party-size").value) }), "Walk-in recorded.");
  await reloadSoon();
});
$("checkout-button").addEventListener("click", async () => {
  await runAction(message, () => post("/api/v1/customers/checkouts", { party_size: Number($("party-size").value) }), "Check-out recorded.");
  await reloadSoon();
});

$("add-dish-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const body = { name: form.elements.name.value.trim(), baseline_weight_g: Number(form.elements.baseline_weight_g.value) };
  const code = form.elements.device_code.value.trim();
  if (code) body.device_code = code;
  try {
    await post("/api/v1/foods", body);
    form.reset();
    showMessage($("add-error"), "");
    showMessage(message, "Dish added.");
  } catch (error) {
    showMessage($("add-error"), describeError(error), { error: true });
  }
  await reloadSoon();
});

$("reservation-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const body = { party_size: Number(form.elements.party_size.value) };
  const label = form.elements.reference_label.value.trim();
  if (label) body.reference_label = label;
  const result = await runAction(message, () => post("/api/v1/reservations", body), "Reservation added.");
  if (result) form.reset();
  await reloadSoon();
});
