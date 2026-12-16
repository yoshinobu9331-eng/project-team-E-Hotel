// Pure functions for the manager page: no DOM, no network, so they are unit-tested
// (tests/js/report-logic.test.mjs). Every number here is an ESTIMATE built from the
// report API; nothing is invented.

const pad = (n) => String(n).padStart(2, "0");
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** A Date -> "2026-12-07" in the browser's local calendar. */
export function ymd(date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** Number of days in month `month` (1-12) of `year`. */
export function daysInMonth(year, month) {
  return new Date(year, month, 0).getDate();
}

/**
 * Turn the period picker into what the API needs.
 *   daily   -> one day                  -> {kind, from, to}          (YYYY-MM-DD)
 *   monthly -> that whole month         -> {kind, from, to}          (YYYY-MM-DD)
 *   yearly  -> months of that year      -> {kind, from, to}          (YYYY-MM)
 * Dates in the future are cut back to `todayText` (the API refuses the future).
 * Returns null when `dateText` is not a valid date.
 */
export function periodRange(kind, dateText, todayText) {
  const match = DATE_RE.exec(dateText || "");
  if (!match || !DATE_RE.test(todayText || "")) return null;
  const [year, month, day] = match.slice(1).map(Number);
  const probe = new Date(year, month - 1, day);
  if (probe.getFullYear() !== year || probe.getMonth() !== month - 1 || probe.getDate() !== day) return null;
  const [ty, tm] = todayText.split("-").map(Number);
  const picked = dateText > todayText ? todayText : dateText;
  const [py, pm] = picked.split("-").map(Number);

  if (kind === "daily") return { kind, from: picked, to: picked };
  if (kind === "monthly") {
    const last = `${py}-${pad(pm)}-${pad(daysInMonth(py, pm))}`;
    return { kind, from: `${py}-${pad(pm)}-01`, to: last > todayText ? todayText : last };
  }
  if (kind === "yearly") {
    const endMonth = py === ty ? tm : 12;
    return { kind, from: `${py}-01`, to: `${py}-${pad(endMonth)}` };
  }
  return null;
}

const round2 = (value) => Math.round(value * 100) / 100;

/** Add up the `months[]` of /reports/monthly (used for the yearly view). */
export function sumMonths(months) {
  const total = {
    prepared_g: 0, consumed_g: 0, refill_count: 0,
    waste_leftover_g: 0, waste_discarded_g: 0, customers_arrived: 0,
  };
  for (const month of months) {
    for (const key of Object.keys(total)) total[key] += Number(month[key]) || 0;
  }
  for (const key of Object.keys(total)) total[key] = round2(total[key]);
  return total;
}

/** Add up the per-dish rows of /reports/summary. */
export function sumFoods(foods) {
  const total = {
    initial_g: 0, refilled_g: 0, prepared_g: 0, consumed_g: 0,
    waste_leftover_g: 0, waste_discarded_g: 0, refill_count: 0,
  };
  for (const food of foods) {
    for (const key of Object.keys(total)) total[key] += Number(food[key]) || 0;
  }
  for (const key of Object.keys(total)) total[key] = round2(total[key]);
  return total;
}

/**
 * Ranking rows.
 *   "consumption": most eaten first.
 *   "depletion":   fewest minutes to the refill level first; dishes with no data go last.
 */
export function sortRanking(foods, mode) {
  const rows = [...foods];
  if (mode === "depletion") {
    const key = (food) => (food.average_minutes_to_refill_level === null || food.average_minutes_to_refill_level === undefined
      ? Number.POSITIVE_INFINITY : food.average_minutes_to_refill_level);
    return rows.sort((a, b) => key(a) - key(b) || b.consumed_g - a.consumed_g);
  }
  return rows.sort((a, b) => b.consumed_g - a.consumed_g);
}

/** "2026-12-03T04:25:40.528Z" -> "13:25" in the browser's local time. */
export function localHm(isoText) {
  const date = new Date(isoText);
  if (Number.isNaN(date.getTime())) return "";
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/**
 * Search by dish name and by local time of day ("HH:MM", either end may be empty).
 * `rows` need `food_name` and `recorded_at`.
 */
export function filterHistory(rows, { keyword = "", from = "", to = "" } = {}) {
  const needle = keyword.trim().toLowerCase();
  return rows.filter((row) => {
    if (needle && !String(row.food_name || "").toLowerCase().includes(needle)) return false;
    const time = localHm(row.recorded_at);
    if (from && time < from) return false;
    if (to && time > to) return false;
    return true;
  });
}

/** Newest or oldest first, by recorded_at. Does not change the input. */
export function sortHistory(rows, order) {
  const sign = order === "oldest" ? 1 : -1;
  return [...rows].sort((a, b) => sign * (Date.parse(a.recorded_at) - Date.parse(b.recorded_at)));
}

export const HIGH_WASTE_PERCENT = 10;
export const FAST_RUN_OUT_MINUTES = 60;

/**
 * Preparation hints derived from the figures (rules, not a forecast).
 * Each hint: {food, kind, ja, en}. Empty when there is nothing to say.
 */
export function planningHints(foods) {
  const hints = [];
  for (const food of foods) {
    const waste = food.discarded_percent_of_prepared;
    if (waste !== null && waste !== undefined && waste >= HIGH_WASTE_PERCENT) {
      hints.push({
        food: food.name, kind: "high_waste",
        ja: `廃棄率が ${waste}% です。次回の準備量を見直しましょう。`,
        en: `${waste}% of what was prepared was discarded. Review the next preparation amount.`,
      });
    }
    const minutes = food.average_minutes_to_refill_level;
    if (minutes !== null && minutes !== undefined && minutes < FAST_RUN_OUT_MINUTES) {
      hints.push({
        food: food.name, kind: "runs_out_fast",
        ja: `補充レベルまで平均 ${minutes} 分で減ります。早めの補充を準備しましょう。`,
        en: `It reaches the refill level in ${minutes} minutes on average. Prepare refills earlier.`,
      });
    }
  }
  const top = sortRanking(foods, "consumption")[0];
  if (top && top.consumed_g > 0) {
    hints.push({
      food: top.name, kind: "most_eaten",
      ja: "最も多く消費された料理です（推定）。準備量と補充計画を確認しましょう。",
      en: "The most eaten dish (estimated). Check its preparation amount and refill plan.",
    });
  }
  return hints;
}
