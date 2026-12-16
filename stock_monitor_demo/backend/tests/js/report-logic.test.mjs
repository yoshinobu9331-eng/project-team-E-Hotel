import assert from "node:assert/strict";
import { test } from "node:test";
import {
  filterHistory, localHm, periodRange, planningHints, sortHistory, sortRanking, sumFoods, sumMonths,
} from "../../app/static/js/report-logic.js";

const TODAY = "2026-12-07";

test("daily period is one day, cut back to today when it is in the future", () => {
  assert.deepEqual(periodRange("daily", "2026-12-01", TODAY), { kind: "daily", from: "2026-12-01", to: "2026-12-01" });
  assert.deepEqual(periodRange("daily", "2027-01-05", TODAY), { kind: "daily", from: TODAY, to: TODAY });
});

test("monthly period is the whole month, but never past today", () => {
  assert.deepEqual(periodRange("monthly", "2026-11-15", TODAY), { kind: "monthly", from: "2026-11-01", to: "2026-11-30" });
  assert.deepEqual(periodRange("monthly", "2026-12-02", TODAY), { kind: "monthly", from: "2026-12-01", to: TODAY });
  assert.deepEqual(periodRange("monthly", "2024-02-10", TODAY), { kind: "monthly", from: "2024-02-01", to: "2024-02-29" });
});

test("yearly period uses months and stops at the current month", () => {
  assert.deepEqual(periodRange("yearly", "2025-06-01", TODAY), { kind: "yearly", from: "2025-01", to: "2025-12" });
  assert.deepEqual(periodRange("yearly", "2026-03-01", TODAY), { kind: "yearly", from: "2026-01", to: "2026-12" });
  assert.deepEqual(periodRange("yearly", "2026-12-07", "2026-08-20"), { kind: "yearly", from: "2026-01", to: "2026-08" });
});

test("bad dates and unknown kinds give null", () => {
  for (const bad of ["", "2026-13-01", "2026-02-30", "26-12-01", "2026-12-1", null, undefined]) {
    assert.equal(periodRange("daily", bad, TODAY), null, String(bad));
  }
  assert.equal(periodRange("weekly", "2026-12-01", TODAY), null);
  assert.equal(periodRange("daily", "2026-12-01", "nonsense"), null);
});

test("sumMonths adds the monthly figures and avoids float noise", () => {
  const total = sumMonths([
    { prepared_g: 0.1, consumed_g: 100.1, refill_count: 2, waste_leftover_g: 5, waste_discarded_g: 1, customers_arrived: 10 },
    { prepared_g: 0.2, consumed_g: 200.2, refill_count: 1, waste_leftover_g: 5, waste_discarded_g: 2, customers_arrived: 20 },
  ]);
  assert.deepEqual(total, {
    prepared_g: 0.3, consumed_g: 300.3, refill_count: 3, waste_leftover_g: 10, waste_discarded_g: 3, customers_arrived: 30,
  });
  assert.equal(sumMonths([]).consumed_g, 0);
});

test("sumFoods totals initial and refill separately", () => {
  const total = sumFoods([
    { initial_g: 4000, refilled_g: 500, prepared_g: 4500, consumed_g: 900, waste_leftover_g: 300, waste_discarded_g: 120, refill_count: 1 },
    { initial_g: 2000, refilled_g: 0, prepared_g: 2000, consumed_g: 1500, waste_leftover_g: 0, waste_discarded_g: 0, refill_count: 0 },
  ]);
  assert.equal(total.initial_g, 6000);
  assert.equal(total.refilled_g, 500);
  assert.equal(total.consumed_g, 2400);
});

test("ranking by consumption and by speed of running out", () => {
  const foods = [
    { name: "A", consumed_g: 100, average_minutes_to_refill_level: 90 },
    { name: "B", consumed_g: 300, average_minutes_to_refill_level: null },
    { name: "C", consumed_g: 200, average_minutes_to_refill_level: 30 },
  ];
  assert.deepEqual(sortRanking(foods, "consumption").map((f) => f.name), ["B", "C", "A"]);
  assert.deepEqual(sortRanking(foods, "depletion").map((f) => f.name), ["C", "A", "B"]); // no data last
  assert.equal(foods[0].name, "A"); // input untouched
});

test("history search by name and by local time of day", () => {
  const at = (h, m) => new Date(2026, 11, 7, h, m).toISOString();
  const rows = [
    { food_name: "Roast Beef", recorded_at: at(9, 30) },
    { food_name: "Fresh Salad", recorded_at: at(11, 0) },
    { food_name: "Roast Beef", recorded_at: at(14, 5) },
  ];
  assert.equal(localHm(at(9, 5)), "09:05");
  assert.equal(filterHistory(rows, { keyword: " beef " }).length, 2);
  assert.equal(filterHistory(rows, { from: "10:00", to: "12:00" }).length, 1);
  assert.equal(filterHistory(rows, { from: "10:00" }).length, 2);
  assert.equal(filterHistory(rows, {}).length, 3);
  assert.equal(filterHistory(rows, { keyword: "nothing" }).length, 0);
});

test("history sorts newest or oldest first without changing the input", () => {
  const rows = [
    { recorded_at: "2026-12-07T01:00:00Z" }, { recorded_at: "2026-12-07T03:00:00Z" }, { recorded_at: "2026-12-07T02:00:00Z" },
  ];
  assert.deepEqual(sortHistory(rows, "newest").map((r) => r.recorded_at.slice(11, 13)), ["03", "02", "01"]);
  assert.deepEqual(sortHistory(rows, "oldest").map((r) => r.recorded_at.slice(11, 13)), ["01", "02", "03"]);
  assert.equal(rows[0].recorded_at.slice(11, 13), "01");
});

test("planning hints come only from the figures", () => {
  const hints = planningHints([
    { name: "Salad", consumed_g: 100, discarded_percent_of_prepared: 25, average_minutes_to_refill_level: null },
    { name: "Beef", consumed_g: 900, discarded_percent_of_prepared: 1, average_minutes_to_refill_level: 40 },
    { name: "Rice", consumed_g: 50, discarded_percent_of_prepared: null, average_minutes_to_refill_level: 120 },
  ]);
  assert.deepEqual(hints.map((h) => [h.food, h.kind]), [
    ["Salad", "high_waste"], ["Beef", "runs_out_fast"], ["Beef", "most_eaten"],
  ]);
  for (const hint of hints) assert.ok(hint.ja && hint.en);
  assert.deepEqual(planningHints([]), []);
  assert.deepEqual(planningHints([{ name: "X", consumed_g: 0, discarded_percent_of_prepared: null, average_minutes_to_refill_level: null }]), []);
});
