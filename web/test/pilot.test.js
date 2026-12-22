// Intent (DEP-14): the Piloto view reads the nightly record and shows pesos per store per day.
import assert from "node:assert/strict";
import test from "node:test";
import { trailingMean } from "../src/pilot-chart.js";
import { perStoreDay, seriesRows } from "../src/pilot-view.js";

test("a trailing mean averages the days seen so far, then the last seven", () => {
  assert.deepEqual(trailingMean([10, 20, 30]), [10, 15, 20]);
  const eight = trailingMean([0, 0, 0, 0, 0, 0, 0, 70]);
  assert.equal(eight[7], 10);
});

const record = {
  pilot: { arms: { pilot: ["a", "b"], control: ["c", "d", "e", "f"] }, before: [{ date: "2026-11-30", pilot: 100, control: 90 }] },
  days: [
    { date: "2026-12-01", arms: { pilot: { total_mxn: 180, lost_mxn: 100 }, control: { total_mxn: 400, lost_mxn: 240 } } },
    { date: "2026-12-02", arms: { pilot: { total_mxn: 220, lost_mxn: 140 }, control: { total_mxn: 400, lost_mxn: 240 } } },
  ],
};

test("pesos per store and day divide an arm's total by its stores and the live days", () => {
  assert.equal(perStoreDay(record.days, "pilot", "total_mxn", 2), 100);
  assert.equal(perStoreDay(record.days, "control", "lost_mxn", 4), 60);
});

test("the chart's rows are the days before the pilot followed by each live day's per-store cost", () => {
  assert.deepEqual(seriesRows(record).map((r) => [r.date, r.pilot, r.control]), [
    ["2026-11-30", 100, 90], ["2026-12-01", 90, 100], ["2026-12-02", 110, 100],
  ]);
});
