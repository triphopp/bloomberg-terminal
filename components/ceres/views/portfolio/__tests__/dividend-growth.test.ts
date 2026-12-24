import assert from "node:assert/strict";
import test from "node:test";
import {
  type DividendPeriod,
  type DividendRow,
  OTHER_KEY,
  PENDING_KEY,
  dividendGrowth,
  growthWindows,
  rollingTtm,
  stackPeriods,
} from "../ui/dividend-growth.ts";

const row = (
  asset: string,
  pay: string,
  dps: number,
  units: number,
  fx = 1,
  currency = "THB"
): DividendRow => ({
  asset,
  ex_date: pay,
  pay_date: pay,
  amount_per_unit: dps,
  total_received: dps * units,
  total_received_base: dps * units * fx,
  currency,
});

const close = (a: number, b: number) => Math.abs(a - b) < 1e-9;

test("TTM and YTD windows: a year each, no gap, 29 Feb falls back", () => {
  assert.deepEqual(growthWindows("TTM", "2026-11-25"), {
    current: { start: "2025-11-26", end: "2026-11-25" },
    prior: { start: "2024-11-26", end: "2025-11-25" },
  });
  assert.deepEqual(growthWindows("YTD", "2026-11-25"), {
    current: { start: "2026-01-01", end: "2026-11-25" },
    prior: { start: "2025-01-01", end: "2025-11-25" },
  });
  assert.equal(growthWindows("YTD", "2028-02-29").prior.end, "2027-02-28");
});

test("bridge parts add up to the change, per asset and in total", () => {
  const rows = [
    // A: same 1,000 units, dividend per unit 1.00 → 1.20  → all DPS
    row("A", "2025-03-10", 1, 1000),
    row("A", "2026-03-10", 1.2, 1000),
    // B: dividend unchanged, 500 → 800 units          → all UNITS
    row("B", "2025-05-01", 2, 500),
    row("B", "2026-05-01", 2, 800),
    // C: USD stock, same dps and units, THB per USD 35 → 33 → all FX
    row("C", "2025-06-01", 0.5, 100, 35, "USD"),
    row("C", "2026-06-01", 0.5, 100, 33, "USD"),
    // D only now, E only before
    row("D", "2026-08-01", 3, 10),
    row("E", "2025-08-01", 4, 10),
  ];
  const g = dividendGrowth(rows, "TTM", "2026-11-25");
  const by = Object.fromEntries(g.assets.map((a) => [a.asset, a]));
  assert.equal(by.A.kind, "DPS_UP");
  assert.ok(close(by.A.dpsEffect, 200) && close(by.A.unitsEffect, 0));
  assert.equal(by.B.kind, "UNITS_UP");
  assert.ok(close(by.B.unitsEffect, 600) && close(by.B.dpsEffect, 0));
  assert.equal(by.C.kind, "FX");
  assert.ok(close(by.C.fxEffect, -100));
  assert.equal(by.D.kind, "NEW");
  assert.equal(by.E.kind, "STOPPED");
  for (const a of g.assets) {
    const parts = a.newEffect + a.stoppedEffect + a.fxEffect + a.unitsEffect + a.dpsEffect;
    assert.ok(close(parts, a.delta), a.asset);
  }
  const b = g.bridge;
  assert.ok(close(b.prior + b.newPayers + b.stopped + b.fx + b.units + b.dps, b.current));
  assert.equal(g.totalPrior, 1000 + 1000 + 1750 + 40);
  assert.equal(g.totalCurrent, 1200 + 1600 + 1650 + 30);
  assert.equal(g.dpsRaised, 1);
  assert.equal(g.dpsHeld, 2);
  assert.equal(g.payersCurrent, 4);
  assert.equal(g.payersPrior, 4);
});

test("mixed change on one asset splits exactly, including FX", () => {
  const g = dividendGrowth(
    [row("X", "2025-02-01", 0.4, 300, 34, "USD"), row("X", "2026-02-01", 0.5, 360, 31, "USD")],
    "TTM",
    "2026-11-25"
  );
  const x = g.assets[0];
  assert.ok(close(x.fxEffect + x.unitsEffect + x.dpsEffect, x.delta));
  assert.ok(close(x.dpsEffect, 31 * 0.1 * 300));
  assert.ok(close(x.unitsEffect, 31 * 60 * 0.5));
});

test("one ex-date paid to two accounts counts the dividend per unit once", () => {
  const g = dividendGrowth(
    [row("A", "2025-03-10", 1, 100), row("A", "2025-03-10", 1, 50), row("A", "2026-03-10", 1, 150)],
    "TTM",
    "2026-11-25"
  );
  const a = g.assets[0];
  assert.equal(a.dpsPrior, 1);
  assert.equal(a.unitsPrior, 150);
  assert.equal(a.kind, "SAME");
});

test("prior window before the first payout is flagged; zero payouts are ignored", () => {
  const g = dividendGrowth(
    [row("Z", "2022-08-25", 0, 10), row("A", "2025-06-01", 1, 10), row("A", "2026-06-01", 1, 20)],
    "TTM",
    "2026-11-25"
  );
  assert.equal(g.firstPayout, "2025-06-01");
  assert.equal(g.priorIncomplete, true);
  assert.equal(g.growthPct, 100);
  assert.equal(dividendGrowth([], "TTM", "2026-11-25").growthPct, null);
});

test("rolling TTM: monthly sums, 12-month window, first 11 points partial", () => {
  const rows = [
    row("A", "2025-01-15", 1, 100),
    row("A", "2025-07-15", 1, 100),
    row("A", "2026-01-15", 1, 120),
  ];
  const pts = rollingTtm(rows, "2026-03-31");
  assert.equal(pts[0].month, "2025-01");
  assert.equal(pts.at(-1)?.month, "2026-03");
  assert.equal(pts.length, 15);
  assert.equal(pts[10].partial, true);
  assert.equal(pts[11].partial, false);
  assert.equal(pts[11].ttm, 200); // 2025-12: Jan + Jul 2025
  assert.equal(pts[12].ttm, 220); // 2026-01: Jan 2025 dropped, Jan 2026 added
  assert.equal(pts[12].paid, 120);
});

test("rollingTtm says which assets each month and each 12-month sum came from", () => {
  const rows = [
    row("AOT", "2025-01-15", 1, 100),
    row("GULF", "2025-01-20", 1, 50),
    row("AOT", "2026-02-10", 1, 30),
  ];
  const pts = rollingTtm(rows, "2026-02-28");
  const jan25 = pts.find((p) => p.month === "2025-01");
  assert.deepEqual(jan25?.paidBy, [
    { asset: "AOT", amount: 100 },
    { asset: "GULF", amount: 50 },
  ]);
  const last = pts.at(-1);
  // Jan 2025 has left the 12-month window by Feb 2026.
  assert.deepEqual(last?.ttmBy, [{ asset: "AOT", amount: 30 }]);
  for (const p of pts) {
    assert.equal(
      Math.round(p.ttmBy.reduce((a, x) => a + x.amount, 0) * 100),
      Math.round(p.ttm * 100)
    );
  }
});

test("organic growth counts only stocks paid in both windows, DPS only", () => {
  // 2026-12-09: the book took over a Thai portfolio; the income jump is new
  // holdings, not dividend growth. UNH raised DPS 10% and the owner bought
  // twice the shares; TASCO paid nothing before.
  const rows = [
    row("UNH", "2025-03-01", 1.0, 10),
    row("UNH", "2026-03-01", 1.1, 20),
    row("TASCO", "2026-05-01", 0.5, 1000),
  ];
  const g = dividendGrowth(rows, "TTM", "2026-06-30");
  assert.equal(g.sameStocks, 1);
  assert.ok(close(g.samePrior, 10));
  assert.ok(close(g.sameCurrent, 22));
  // DPS effect on the old units (10 × 0.1) over 10 before = 10%, not 120%.
  assert.ok(close(g.organicPct ?? 0, 10));
  // INCOME change is the whole jump, new stock included.
  assert.ok(close(g.growthPct ?? 0, ((22 + 500) / 10 - 1) * 100));
  assert.equal(
    dividendGrowth([row("A", "2026-03-01", 1, 1)], "TTM", "2026-06-30").organicPct,
    null
  );
});

test("a period's bands: the top payers, OTHER, and what is awaited on its own", () => {
  const period = (name: string, payouts: [string, number, number][]): DividendPeriod => ({
    period: name,
    total: payouts.reduce((t, [, amount]) => t + amount, 0),
    received: payouts.reduce((t, [, amount, pending]) => t + amount - pending, 0),
    pending: payouts.reduce((t, [, , pending]) => t + pending, 0),
    received_native: {},
    payouts: payouts.map(([asset, amount, pending]) => ({
      asset,
      amount,
      pending,
      per_unit: 1,
      currency: "THB",
      payments: 1,
      last_day: `${name}-01`,
    })),
  });
  const { bars, keys } = stackPeriods(
    [
      period("2026-11", [
        ["A", 100, 0],
        ["B", 50, 0],
        ["C", 10, 0],
      ]),
      period("2026-12", [
        ["A", 80, 30],
        ["D", 500, 500],
      ]),
    ],
    2
  );
  // D has paid nothing yet, so it has no band of its own.
  assert.deepEqual(keys, ["A", "B", OTHER_KEY, PENDING_KEY]);
  assert.deepEqual(bars[0].stack, { A: 100, B: 50, [OTHER_KEY]: 10 });
  assert.deepEqual(bars[1].stack, { A: 50, [PENDING_KEY]: 530 });
  assert.deepEqual(stackPeriods([period("2026-11", [["A", 1, 0]])]).keys, ["A"]);
});
