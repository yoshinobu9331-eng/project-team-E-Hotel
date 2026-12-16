import { get, startPolling, withQuery } from "./api.js";
import { el, formatGrams, formatPercent, formatTime, setChildren, STATUS_LABELS } from "./dom.js";
import {
  filterHistory, periodRange, planningHints, sortHistory, sortRanking, sumFoods, sumMonths, ymd,
} from "./report-logic.js";
import { describeError, showMessage, wireLogout } from "./ui.js";

const $ = (id) => document.getElementById(id);
const message = $("action-message");
const STATUS_LABELS_JA = { normal: "正常", low: "残りわずか", refill_required: "補充してください", no_data: "データ待ち" };
const NO_DATA = "データなし / No data in this period";
const PAGE_TITLES = {
  dashboard: "ダッシュボード / Dashboard",
  analytics: "食品分析 / Food Analytics",
  records: "管理記録 / Management Records",
  planning: "準備計画 / Preparation Planning",
};

wireLogout($("logout-button"));

// ---- pages -----------------------------------------------------------------------------
function showPage(pageId) {
  for (const page of document.querySelectorAll(".page")) page.classList.toggle("active", page.id === pageId);
  for (const button of document.querySelectorAll(".nav-btn")) {
    const active = button.dataset.page === pageId;
    button.classList.toggle("active", active);
    button.setAttribute("aria-current", active ? "page" : "false");
  }
  $("page-title").textContent = PAGE_TITLES[pageId];
  globalThis.scrollTo({ top: 0 });
}
for (const button of document.querySelectorAll(".nav-btn")) {
  button.addEventListener("click", () => showPage(button.dataset.page));
}

// ---- small renderers ---------------------------------------------------------------------
function fillRows(id, rows, columns, emptyText = NO_DATA) {
  setChildren($(id), ...(rows.length
    ? rows.map((row) => el("tr", {}, ...columns.map((c) => el("td", { class: c.cls }, c.value(row) ?? "-"))))
    : [el("tr", {}, el("td", { colspan: columns.length, class: "empty" }, emptyText))]));
}

function renderBars(id, items, labelOf, valueOf, barClass = "") {
  const container = $(id);
  if (items.length === 0) {
    container.textContent = NO_DATA;
    return;
  }
  const max = Math.max(...items.map(valueOf), 1);
  setChildren(container, ...items.map((item) => {
    const fill = el("div", { class: `bar-fill ${barClass}`.trim() });
    fill.style.width = `${Math.round((valueOf(item) / max) * 1000) / 10}%`; // allowed: set from script
    return el("div", { class: "bar-row" },
      el("div", { class: "bar-label" }, el("span", {}, labelOf(item)), el("strong", {}, formatGrams(valueOf(item)))),
      el("div", { class: "bar-background", "aria-hidden": "true" }, fill));
  }));
}

const kpi = (id, value) => {
  $(id).textContent = value === null ? "-" : Number(value).toLocaleString("en-US");
  if (value !== null) $(id).append(" ", el("span", { class: "unit" }, "g"));
};

// ---- live status (polled) ------------------------------------------------------------------
let liveFoods = [];
async function refreshLive() {
  const data = await get("/api/v1/dashboard");
  liveFoods = data.foods;
  $("current-count").textContent = data.customers.current_count;
  $("expected-count").textContent = data.customers.expected_count;
  setChildren($("live-rows"), ...data.foods.map((food) =>
    el("tr", { class: `status-${food.status}` },
      el("td", {}, food.name),
      el("td", {}, formatPercent(food.remaining_percent)),
      el("td", {}, el("span", { class: "status-label" }, `${STATUS_LABELS_JA[food.status] || ""} / ${STATUS_LABELS[food.status] || food.status}`)),
      el("td", { class: "num" }, formatGrams(food.net_weight_g)),
      el("td", {}, food.device ? (food.device.online ? "online" : el("span", { class: "badge offline" }, "OFFLINE")) : "-"))));
  if (data.foods.length === 0) setChildren($("live-rows"), el("tr", {}, el("td", { colspan: 5, class: "empty" }, "No food registered yet.")));
  const banner = $("alert-banner");
  banner.hidden = data.alerts.length === 0;
  banner.textContent = data.alerts.length ? "⚠ 補充してください / REFILL REQUIRED: " + data.alerts.map((a) => a.name).join(", ") : "";
  showMessage($("connection-state"), "");
  renderFoodRecords(); // "remaining now" follows the live data
}
const stop = startPolling(refreshLive, 10_000, {
  onError: (error) => showMessage($("connection-state"), `Connection problem: ${error.message}`, { error: true }),
});
globalThis.addEventListener("pagehide", stop);

// ---- reports -----------------------------------------------------------------------------------
const state = { kind: "daily", foods: [], hourly: [], refills: [], wastes: [], months: [], detail: true };
let loadToken = 0;
let monthlyCache = { key: "", months: [] };

function monthsBack(todayText, count) {
  const [y, m] = todayText.split("-").map(Number);
  const index = y * 12 + (m - 1) - (count - 1);
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`;
}

async function loadMonthly(from, to) {
  const key = `${from}|${to}`;
  if (monthlyCache.key !== key) {
    const result = await get(withQuery("/api/v1/reports/monthly", { from, to }));
    monthlyCache = { key, months: result.months };
  }
  return monthlyCache.months;
}

async function loadReports() {
  const kind = $("period").value;
  const todayText = ymd(new Date());
  const range = periodRange(kind, $("report-date").value, todayText);
  if (!range) {
    showMessage(message, "Choose a valid date. / 有効な日付を選んでください。", { error: true });
    return;
  }
  const token = ++loadToken;
  showMessage(message, "Loading reports...");
  try {
    let result;
    if (kind === "yearly") {
      // Yearly = the monthly report added up (the per-dish report is limited to 93 days).
      const months = await loadMonthly(range.from, range.to);
      result = { kind, months, foods: [], hourly: [], refills: [], wastes: [], detail: false, label: `${range.from} - ${range.to}` };
    } else {
      const query = { from: range.from, to: range.to };
      const [summary, hourly, refills, wastes, months] = await Promise.all([
        get(withQuery("/api/v1/reports/summary", query)),
        get(withQuery("/api/v1/reports/hourly", query)),
        get(withQuery("/api/v1/reports/refills", { ...query, limit: 100 })),
        get(withQuery("/api/v1/reports/waste", { ...query, limit: 100 })),
        loadMonthly(monthsBack(todayText, 12), todayText.slice(0, 7)),
      ]);
      result = {
        kind, months, foods: summary.foods, hourly: hourly.hours, refills: refills.records, wastes: wastes.records, detail: true,
        label: `${summary.period.from} - ${summary.period.to} (${summary.period.timezone})`,
      };
    }
    if (token !== loadToken) return; // a newer choice replaced this one
    Object.assign(state, result);
    $("period-label").textContent = result.label;
    showMessage(message, "");
    renderAll();
  } catch (error) {
    if (token === loadToken) showMessage(message, describeError(error), { error: true });
  }
}

function renderKpis() {
  if (state.detail) {
    const total = sumFoods(state.foods);
    kpi("kpi-prepared", total.prepared_g);
    kpi("kpi-refilled", total.refilled_g);
    kpi("kpi-consumed", total.consumed_g);
    kpi("kpi-leftover", total.waste_leftover_g);
    kpi("kpi-discarded", total.waste_discarded_g);
  } else {
    const total = sumMonths(state.months);
    kpi("kpi-prepared", total.prepared_g);
    kpi("kpi-refilled", null); // the monthly report does not split initial and refill
    kpi("kpi-consumed", total.consumed_g);
    kpi("kpi-leftover", total.waste_leftover_g);
    kpi("kpi-discarded", total.waste_discarded_g);
  }
}

function filteredFoods() {
  const wanted = $("food-filter").value;
  return wanted === "all" ? state.foods : state.foods.filter((food) => food.name === wanted);
}

function renderFoodFilter() {
  const select = $("food-filter");
  const previous = select.value;
  const names = state.foods.map((food) => food.name);
  setChildren(select, el("option", { value: "all" }, "すべて / All Foods"),
    ...names.map((name) => el("option", { value: name }, name)));
  select.value = names.includes(previous) ? previous : "all";
}

function renderAnalytics() {
  const foods = filteredFoods();
  if (state.detail) {
    $("time-chart-title").textContent = "時間帯別消費量 / Consumption by Hour (estimated)";
    renderBars("food-chart", foods, (f) => f.name, (f) => f.consumed_g);
    renderBars("time-chart", state.hourly.filter((h) => h.consumed_g > 0), (h) => `${String(h.hour).padStart(2, "0")}:00`, (h) => h.consumed_g, "hour");
    fillRows("ranking-rows", sortRanking(foods, $("sort-ranking").value), [
      { value: (_f) => null }, // rank is filled below
      { value: (f) => f.name },
      { value: (f) => formatGrams(f.consumed_g), cls: "num" },
      { value: (f) => (f.average_minutes_to_refill_level === null ? "-" : `${f.average_minutes_to_refill_level} min`), cls: "num" },
    ]);
    // Rank numbers: 1, 2, 3 ... in the order shown.
    [...$("ranking-rows").querySelectorAll("tr")].forEach((row, index) => {
      if (foods.length) row.cells[0].textContent = index + 1;
    });
  } else {
    $("time-chart-title").textContent = "月別消費量 / Consumption by Month (estimated)";
    $("food-chart").textContent = "料理別は日別・月別（93日以内）で確認できます。 / Per-dish figures are available for daily and monthly periods (up to 93 days).";
    renderBars("time-chart", state.months, (m) => m.month, (m) => m.consumed_g, "hour");
    fillRows("ranking-rows", [], [{ value: () => null }], "Choose Daily or Monthly to see the ranking.");
  }
  fillRows("monthly-rows", state.months, [
    { value: (m) => m.month },
    { value: (m) => formatGrams(m.prepared_g), cls: "num" },
    { value: (m) => formatGrams(m.consumed_g), cls: "num" },
    { value: (m) => formatGrams(m.waste_discarded_g), cls: "num" },
    { value: (m) => m.refill_count, cls: "num" },
    { value: (m) => m.customers_arrived, cls: "num" },
  ]);
}

function recordFilters() {
  return { keyword: $("record-search").value, from: $("start-time").value, to: $("end-time").value };
}

function renderFoodRecords() {
  const needle = $("record-search").value.trim().toLowerCase();
  const rows = state.foods.filter((food) => food.name.toLowerCase().includes(needle));
  const liveById = new Map(liveFoods.map((food) => [food.id, food]));
  fillRows("food-records-rows", rows, [
    { value: (f) => f.name + (f.deleted ? " (deleted)" : "") },
    { value: (f) => formatGrams(f.initial_g), cls: "num" },
    { value: (f) => formatGrams(f.refilled_g), cls: "num" },
    { value: (f) => (liveById.has(f.food_id) ? formatGrams(liveById.get(f.food_id).net_weight_g) : "-"), cls: "num" },
    { value: (f) => formatGrams(f.waste_leftover_g), cls: "num" },
    { value: (f) => formatGrams(f.waste_discarded_g), cls: "num" },
  ], state.detail ? NO_DATA : "Choose Daily or Monthly.");
}

function renderRecords() {
  const note = $("records-note");
  note.hidden = state.detail;
  note.textContent = state.detail ? "" : "料理別の記録は日別・月別（93日以内）で確認できます。 / Per-dish records need a daily or monthly period (up to 93 days).";
  renderFoodRecords();
  const order = $("record-sort").value;
  fillRows("refill-rows", sortHistory(filterHistory(state.refills, recordFilters()), order), [
    { value: (r) => formatTime(r.recorded_at) }, { value: (r) => r.food_name }, { value: (r) => r.type },
    { value: (r) => formatGrams(r.amount_g), cls: "num" }, { value: (r) => formatGrams(r.baseline_weight_g), cls: "num" },
    { value: (r) => r.recorded_by },
  ], state.detail ? NO_DATA : "Choose Daily or Monthly.");
  fillRows("waste-rows", sortHistory(filterHistory(state.wastes, recordFilters()), order), [
    { value: (r) => formatTime(r.recorded_at) }, { value: (r) => r.food_name },
    { value: (r) => formatGrams(r.leftover_weight_g), cls: "num" }, { value: (r) => formatGrams(r.discarded_weight_g), cls: "num" },
    { value: (r) => r.reason }, { value: (r) => r.recorded_by },
  ], state.detail ? NO_DATA : "Choose Daily or Monthly.");
}

function renderPlanning() {
  if (!state.detail) {
    setChildren($("planning-list"), el("p", { class: "empty" }, "ヒントは日別・月別で表示されます。 / Hints are shown for daily and monthly periods."));
    return;
  }
  const hints = planningHints(state.foods);
  setChildren($("planning-list"), ...(hints.length
    ? hints.map((hint) => el("div", { class: hint.kind === "high_waste" ? "suggestion warn" : "suggestion" },
      el("strong", {}, hint.food), el("p", {}, hint.ja), el("p", {}, hint.en)))
    : [el("p", { class: "empty" }, "この期間のヒントはありません。 / No hints for this period.")]));
}

function renderAll() {
  renderKpis();
  renderFoodFilter();
  renderAnalytics();
  renderRecords();
  renderPlanning();
}

// ---- controls --------------------------------------------------------------------------------------
const dateInput = $("report-date");
dateInput.value = ymd(new Date());
dateInput.max = ymd(new Date());
$("period").addEventListener("change", loadReports);
dateInput.addEventListener("change", loadReports);
$("food-filter").addEventListener("change", renderAnalytics);
$("sort-ranking").addEventListener("change", renderAnalytics);
for (const id of ["record-search", "start-time", "end-time", "record-sort"]) {
  $(id).addEventListener(id === "record-search" ? "input" : "change", renderRecords);
}
$("clear-records").addEventListener("click", () => {
  $("record-search").value = "";
  $("start-time").value = "";
  $("end-time").value = "";
  renderRecords();
});

showPage("dashboard");
loadReports();
