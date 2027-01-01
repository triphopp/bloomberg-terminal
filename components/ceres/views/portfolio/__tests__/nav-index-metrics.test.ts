import assert from "node:assert/strict";
import test from "node:test";
import {
  dayTicks,
  indexRiskMetrics,
  navHistoryQuery,
  runningDrawdownPct,
  windowIndex,
} from "../ui/nav-index-metrics.ts";

test("underwater series resets at a new high and preserves missing benchmark dates", () => {
  const values = runningDrawdownPct([100, 120, 90, null, 110, 130, 117]);
  assert.deepEqual(values.slice(0, 2), [0, 0]);
  assert.equal(values[2], -25);
  assert.equal(values[3], null);
  assert.ok(Math.abs((values[4] as number) - -8.333333333333332) < 1e-10);
  assert.equal(values[5], 0);
  assert.ok(Math.abs((values[6] as number) - -10) < 1e-10);
});

test("worst plotted underwater point equals max drawdown KPI", () => {
  const levels = [100, 120, 90, 110, 105];
  const underwater = runningDrawdownPct(levels).filter((v): v is number => v !== null);
  assert.equal(-Math.min(...underwater), indexRiskMetrics(levels).maxDrawdownPct);
});

test("max drawdown uses the previous peak, including a recovery", () => {
  const metrics = indexRiskMetrics([100, 120, 90, 110, 105]);
  assert.equal(metrics.maxDrawdownPct, 25);
  assert.ok(metrics.stdAnnualPct !== null && metrics.stdAnnualPct > 0);
});

test("annualized standard deviation uses sample daily returns, not index levels", () => {
  const metrics = indexRiskMetrics([100, 110, 99]); // returns +10%, then -10%
  assert.ok(metrics.stdAnnualPct !== null);
  assert.ok(Math.abs(metrics.stdAnnualPct - Math.sqrt(0.02 * 252) * 100) < 1e-10);
  assert.equal(metrics.maxDrawdownPct, 10);
});

test("missing benchmark and short series display unavailable values", () => {
  assert.deepEqual(indexRiskMetrics([null, null]), {
    maxDrawdownPct: null,
    stdAnnualPct: null,
  });
  assert.deepEqual(indexRiskMetrics([100, 95]), {
    maxDrawdownPct: 5,
    stdAnnualPct: null,
  });
  assert.equal(indexRiskMetrics([null, 100, 110, 99]).maxDrawdownPct, 10);
});

// ── windowIndex: the INDEX chart's range ─────────────────────────────────────

const curve = (
  rows: [string, number, number | null, Partial<{ suspect: boolean; restate_gap_pct: number }>?][]
) => ({
  points: rows.map(([date, port_index, bench_index, extra]) => ({
    date,
    port_index,
    bench_index,
    suspect: false,
    observed: true,
    ...extra,
  })),
  start: rows[0][0],
  end: rows[rows.length - 1][0],
  n_days: rows.length,
  suspect_days: 0,
  port_twr_pct: rows[rows.length - 1][1] - 100,
  bench_pct: (rows[rows.length - 1][2] ?? 100) - 100,
  excess_pct: null,
  observed_days: rows.length,
  gap_days: 0,
});

test("ALL and a range wider than the data leave the curve untouched", () => {
  const d = curve([
    ["2026-11-20", 100, 100],
    ["2026-12-07", 110, 105],
  ]);
  assert.equal(windowIndex(d, "ALL"), d);
  assert.equal(windowIndex(d, "3M"), d);
});

test("a window rebases both lines to 100 and recomputes the headline figures", () => {
  const d = curve([
    ["2026-01-02", 100, 100],
    ["2026-10-01", 120, 110],
    ["2026-11-10", 132, 121, { suspect: true, restate_gap_pct: 3 }],
    ["2026-12-07", 125.4, 133.1],
  ]);
  const w = windowIndex(d, "1M");
  assert.deepEqual(
    w.points.map((p) => p.date),
    ["2026-11-10", "2026-12-07"]
  );
  assert.equal(w.points[0].port_index, 100);
  assert.equal(w.points[0].bench_index, 100);
  assert.ok(Math.abs(w.points[1].port_index - 95) < 1e-9);
  assert.equal(w.port_twr_pct, -5);
  assert.equal(w.bench_pct, 10);
  assert.equal(w.excess_pct, -15);
  assert.equal(w.start, "2026-11-10");
  assert.equal(w.n_days, 2);
  assert.equal(w.suspect_days, 1);
  assert.equal(w.gap_days, 1);
  // The window's TWR is the chained daily returns inside it: 132 → 125.4.
  assert.equal(w.port_twr_pct, Math.round((125.4 / 132 - 1) * 10000) / 100);
});

test("YTD starts on 1 January of the last point's year", () => {
  const d = curve([
    ["2025-12-30", 90, 95],
    ["2026-01-02", 100, 100],
    ["2026-06-01", 108, 104],
  ]);
  const w = windowIndex(d, "YTD");
  assert.equal(w.start, "2026-01-02");
  assert.equal(w.port_twr_pct, 8);
  assert.equal(w.bench_pct, 4);
});

test("the benchmark rebases on its first priced day inside the window", () => {
  const d = curve([
    ["2026-01-02", 100, 100],
    ["2026-11-10", 100, null],
    ["2026-11-11", 102, 200],
    ["2026-12-07", 104, 210],
  ]);
  const w = windowIndex(d, "1M");
  assert.equal(w.points[0].bench_index, null);
  assert.equal(w.points[1].bench_index, 100);
  assert.equal(w.bench_pct, 5);
  assert.equal(w.port_twr_pct, 4);
});

test("every account asks for its whole history, never the routes' 365 days", () => {
  for (const accountId of ["all", "a", "fund:f"]) {
    const qs = new URLSearchParams(
      navHistoryQuery({ accountId, currency: "THB", basis: "OBSERVED", benchmark: "^SET.BK" })
    );
    assert.ok(Number(qs.get("days")) >= 36500);
    assert.equal(qs.get("account_id"), accountId === "all" ? null : accountId);
    assert.equal(qs.get("benchmark"), "^SET.BK");
    assert.equal(qs.get("basis"), "observed");
  }
  assert.ok(
    !navHistoryQuery({ accountId: "a", currency: "THB", basis: "X" }).includes("benchmark")
  );
});

test("the axis names the year once a day could come twice", () => {
  assert.equal(dayTicks("2026-01-01", "2026-12-31")("2026-03-14"), "03-14");
  assert.equal(dayTicks("2026-10-01", "2027-01-01")("2027-01-01"), "01-01");
  assert.equal(dayTicks("2026-01-01", "2027-01-01")("2027-01-01"), "Jan 27");
  assert.equal(dayTicks("2024-12-31", "2025-12-31")("2025-03-14"), "03-14");
  assert.equal(dayTicks("2024-12-31", "2026-12-31")("2025-03-14"), "Mar 25");
  assert.equal(dayTicks(undefined, undefined)("2026-03-14"), "03-14");
});
