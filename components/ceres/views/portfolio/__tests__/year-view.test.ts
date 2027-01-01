import assert from "node:assert/strict";
import test from "node:test";
import { indexRiskMetrics, windowIndex, yearIndex } from "../ui/nav-index-metrics.ts";
import { noNavNote, startedLate, yearChoices, yearSpan } from "../year-view.ts";

const day = (d: string) => d;

test("a year is led by the last day before it, and only that one", () => {
  const days = ["2025-12-30", "2025-12-31", "2026-01-02", "2026-12-30", "2027-01-04"];
  assert.deepEqual(yearSpan(days, "2026", day), ["2025-12-31", "2026-01-02", "2026-12-30"]);
  assert.deepEqual(yearSpan(days, "2025", day), ["2025-12-30", "2025-12-31"]);
  assert.deepEqual(yearSpan(days, "2027", day), ["2026-12-30", "2027-01-04"]);
  assert.deepEqual(yearSpan(days, "2024", day), []);
});

test("the choices are ALL and the years, newest first; closes stand in until the years are read", () => {
  assert.deepEqual(yearChoices([{ year: "2026" }, { year: "2027" }], ["2024"]), [
    "ALL",
    "2027",
    "2026",
  ]);
  assert.deepEqual(yearChoices(undefined, ["2024", "2026"]), ["ALL", "2026", "2024"]);
});

test("a record that starts inside a year says from when; a holiday start does not", () => {
  const row = { year: "2026", start: "2026-09-27", from_first_day: true };
  assert.equal(startedLate(row), "NAV from 27 Sep");
  assert.equal(startedLate({ ...row, start: "2026-01-02" }), "");
  assert.equal(startedLate({ ...row, from_first_day: false }), "");
  assert.equal(startedLate({ ...row, year: "ALL" }), "NAV from 27 Sep 2026");
});

test("a year without a NAV says why: not kept then, or not reached yet", () => {
  assert.match(noNavNote("2025", "2026-12-31"), /no daily NAV on record/);
  assert.match(noNavNote("2027", "2026-12-31"), /no NAV for 2027 yet.*31 Dec 2026/);
  assert.match(noNavNote("2025", null), /no daily NAV on record/);
});

const curve = {
  points: (
    [
      ["2026-01-02", 100, null],
      ["2026-06-01", 110, 100],
      ["2026-12-30", 121, 110],
      ["2027-01-04", 114.95, 121],
    ] as [string, number, number | null][]
  ).map(([date, port_index, bench_index]) => ({
    date,
    port_index,
    bench_index,
    suspect: false,
    observed: true,
  })),
  start: "2026-01-02" as string | null,
  end: "2027-01-04" as string | null,
  n_days: 4,
  suspect_days: 0,
  port_twr_pct: 14.95 as number | null,
  bench_pct: 21 as number | null,
  excess_pct: -6.05 as number | null,
};

// The same curve as bt_core/src/years.rs: the chart and the table must say one figure.
test("a year's curve starts at 100 on the last day before it, with the table's figures", () => {
  const y27 = yearIndex(curve, "2027");
  assert.equal(y27.start, "2026-12-30");
  assert.equal(y27.points[0].port_index, 100);
  assert.deepEqual([y27.port_twr_pct, y27.bench_pct, y27.excess_pct], [-5, 10, -15]);
  const y26 = yearIndex(curve, "2026");
  assert.deepEqual([y26.start, y26.end, y26.n_days], ["2026-01-02", "2026-12-30", 3]);
  assert.deepEqual([y26.port_twr_pct, y26.bench_pct], [21, 10]);
});

test("a year's spread is the one the table shows", () => {
  const d = { ...curve, points: curve.points.map((p) => ({ ...p })) };
  d.points[2].port_index = 99;
  const std = indexRiskMetrics(yearIndex(d, "2026").points.map((p) => p.port_index)).stdAnnualPct;
  assert.equal(std?.toFixed(2), "224.50");
});

test("days rebuilt before the year are not said to be in it", () => {
  const d = { ...curve, estimated_until: "2026-07-02" as string | null };
  assert.equal(yearIndex(d, "2027").estimated_until, null);
  assert.equal(yearIndex(d, "2026").estimated_until, "2026-07-02");
});

test("a year with no day on record has no points, no figures and a reason", () => {
  const y = yearIndex(curve, "2025") as typeof curve & { note?: string };
  assert.deepEqual([y.points.length, y.port_twr_pct, y.excess_pct], [0, null, null]);
  assert.match(y.note ?? "", /no daily NAV on record/);
  assert.equal(windowIndex(curve, "ALL"), curve);
});
