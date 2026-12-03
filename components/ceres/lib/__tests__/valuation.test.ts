import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type ValuationData,
  decomposeMove,
  displayCap,
  valuationColumns,
  valuationReadings,
} from "../valuation.ts";

const DATA: ValuationData = {
  history: [{ time: "2024-01-05", pe: 20, eps: 5 }],
  stats: null,
  steps: [
    { date: "2024-01-01", ttmEps: 5, growth: 25 },
    { date: "2024-04-01", ttmEps: -1, growth: null },
  ],
  fcf: [{ date: "2024-01-15", fcfPs: 4 }],
  rates: [{ time: "2024-01-01", y10: 4 }],
};

test("each bar is valued with its own close against what was reported by then", () => {
  const times = ["2023-12-29", "2024-01-02", "2024-01-16", "2024-04-02"];
  const c = valuationColumns(times, [90, 100, 80, 100], DATA);
  assert.ok(Number.isNaN(c.pe[0])); // before the first report
  assert.equal(c.pe[1], 20);
  assert.equal(c.peg[1], 0.8);
  assert.equal(c.ey[1], 5);
  assert.equal(c.erp[1], 1);
  assert.ok(Number.isNaN(c.fcfYield[1])); // FCF not published until the 15th
  assert.equal(c.pe[2], 16);
  assert.equal(c.fcfYield[2], 5);
  assert.ok(Number.isNaN(c.pe[3])); // TTM EPS ≤ 0 → a gap, never zero
  assert.ok(Number.isNaN(c.peg[3]));
});

test("intraday bars (UNIX seconds) map to their calendar day", () => {
  const t = Date.parse("2024-01-02T15:00:00Z") / 1000;
  const c = valuationColumns([t], [110], DATA);
  assert.equal(c.pe[0], 22);
});

test("a stale 10Y is not used", () => {
  const c = valuationColumns(["2024-03-01"], [100], DATA);
  assert.ok(Number.isNaN(c.y10[0]));
  assert.ok(Number.isNaN(c.erp[0]));
});

test("older responses without steps fall back to the weekly EPS", () => {
  const c = valuationColumns(["2024-01-10"], [50], {
    history: [{ time: "2024-01-05", pe: 20, eps: 5 }],
    stats: null,
  });
  assert.equal(c.pe[0], 10);
  assert.ok(Number.isNaN(c.peg[0]));
});

test("price move = earnings × multiple", () => {
  const m = decomposeMove(100, 5, 150, 6);
  assert.ok(m);
  assert.equal(Math.round(m.price), 50);
  assert.equal(Math.round(m.eps), 20);
  assert.equal(Math.round(m.multiple), 25);
  assert.ok(Math.abs((1 + m.eps / 100) * (1 + m.multiple / 100) - 1.5) < 1e-12);
  assert.ok(m.multipleShare != null && m.multipleShare > 0.5 && m.multipleShare < 0.6);
  assert.equal(decomposeMove(100, -1, 150, 6), null);
});

test("readings combine the ratios, never a call", () => {
  const base = {
    pe: 40,
    pePct: 90,
    peg: 3,
    growth: 13,
    ey: 2.5,
    y10: 4.2,
    erp: -1.7,
    erpMedian: 1,
    fcfYield: 1,
  };
  const r = valuationReadings(base)
    .map((x) => x.text)
    .join("\n");
  assert.match(r, /PEG > 2/);
  assert.match(r, /ต่ำกว่า 10Y/);
  assert.match(r, /เงินสดแค่ 40%/);
  assert.doesNotMatch(r, /ซื้อ|ขาย|buy|sell/i);
  const neg = valuationReadings({ ...base, pe: null, peg: null, ey: null, erp: null });
  assert.match(neg[0].text, /ติดลบ/);
});

test("display cap keeps a hyper-growth spike from flattening the P/E pane", () => {
  const cap = displayCap("pe", {
    current: 30,
    min: 20,
    max: 788,
    median: 40,
    p10: 25,
    p90: 60,
    currentPct: 10,
  });
  assert.equal(cap, 84);
  assert.equal(displayCap("erp", null), Number.POSITIVE_INFINITY);
});
