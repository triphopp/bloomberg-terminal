import assert from "node:assert/strict";
import test from "node:test";
import {
  type SurfacePoint,
  ivAtMoneyness,
  rangeForSd,
  sdLevels,
  termShape,
  termStructure,
} from "../options-term.ts";

const TODAY = "2026-12-01";

function pts(expiry: string, type: "call" | "put", rows: [number, number][]): SurfacePoint[] {
  return rows.map(([moneyness, iv]) => ({
    expiry,
    type,
    moneyness,
    iv,
    strike: 100 * (1 + moneyness / 100),
  }));
}

test("ivAtMoneyness interpolates between the bracketing strikes", () => {
  const p = [
    { moneyness: -2, iv: 30 },
    { moneyness: 2, iv: 26 },
  ];
  assert.equal(ivAtMoneyness(p, 0), 28);
  assert.equal(ivAtMoneyness(p, -2), 30);
});

test("ivAtMoneyness never extrapolates past the strikes, except a lone strike within reach", () => {
  const p = [
    { moneyness: 1, iv: 25 },
    { moneyness: 4, iv: 24 },
  ];
  assert.equal(ivAtMoneyness(p, 0), null);
  assert.equal(ivAtMoneyness(p, 0, 2.5), 25);
  assert.equal(ivAtMoneyness(p, -10), null);
});

test("ivAtMoneyness skips zero / non-finite IV", () => {
  const p = [
    { moneyness: -1, iv: 0 },
    { moneyness: -3, iv: 31 },
    { moneyness: 3, iv: 27 },
  ];
  assert.equal(ivAtMoneyness(p, 0), 29);
});

test("termStructure: ATM = mean of sides, skew, ±1σ move", () => {
  const points = [
    ...pts("2026-12-31", "call", [
      [-2, 31],
      [2, 29],
      [10, 25],
    ]),
    ...pts("2026-12-31", "put", [
      [-10, 38],
      [-2, 33],
      [2, 31],
    ]),
  ];
  const [row] = termStructure(points, 100, ["2026-12-31"], TODAY);
  assert.equal(row.days, 30);
  assert.equal(row.callAtm, 30);
  assert.equal(row.putAtm, 32);
  assert.equal(row.atmIv, 31);
  assert.equal(row.put90, 38);
  assert.equal(row.call110, 25);
  assert.equal(row.skew, 13);
  const move = 100 * 0.31 * Math.sqrt(30 / 365);
  assert.ok(Math.abs((row.move as number) - move) < 1e-12);
  assert.ok(Math.abs((row.low as number) - (100 - move)) < 1e-12);
  assert.ok(Math.abs((row.movePct as number) - move) < 1e-12);
});

test("termStructure drops expired dates, keeps empty expiries as rows, sorts by days", () => {
  const rows = termStructure(
    pts("2027-01-15", "call", [
      [-1, 20],
      [1, 22],
    ]),
    50,
    ["2027-01-15", "2026-11-20", "2026-12-01"],
    TODAY
  );
  assert.deepEqual(
    rows.map((r) => r.expiry),
    ["2026-12-01", "2027-01-15"]
  );
  assert.equal(rows[0].atmIv, null);
  assert.equal(rows[0].move, null);
  assert.equal(rows[1].atmIv, 21);
  assert.equal(rows[1].putAtm, null);
});

test("termStructure keeps two-sided quotes only, unless told otherwise", () => {
  const exp = "2026-12-31";
  const closed: SurfacePoint[] = [
    { expiry: exp, type: "call", moneyness: -1, iv: 1.5, strike: 99, bid: 0, ask: 0 },
    { expiry: exp, type: "call", moneyness: 1, iv: 1.5, strike: 101, bid: 0, ask: 0 },
    { expiry: exp, type: "put", moneyness: -1, iv: 50, strike: 99, bid: 0, ask: 0 },
    { expiry: exp, type: "put", moneyness: 1, iv: 50, strike: 101, bid: 0.1, ask: 0 },
  ];
  const [row] = termStructure(closed, 100, [exp], TODAY);
  assert.equal(row.atmIv, null);
  assert.equal(row.n, 0);
  assert.equal(row.unquoted, 4);
  const [all] = termStructure(closed, 100, [exp], TODAY, false);
  assert.equal(all.atmIv, (1.5 + 50) / 2);
  assert.equal(all.unquoted, 0);
});

test("termShape reads the front against the back", () => {
  const mk = (a: number, b: number) =>
    termStructure(
      [
        ...pts("2026-12-18", "call", [
          [-1, a],
          [1, a],
        ]),
        ...pts("2027-03-19", "call", [
          [-1, b],
          [1, b],
        ]),
      ],
      100,
      ["2026-12-18", "2027-03-19"],
      TODAY
    );
  assert.equal(termShape(mk(40, 30))?.shape, "BACKWARDATION");
  assert.equal(termShape(mk(25, 30))?.shape, "CONTANGO");
  assert.equal(termShape(mk(30, 30.5))?.shape, "FLAT");
  assert.equal(termShape([]), null);
});

test("σ lines: ±1σ is the row's own move, ±n its multiple, around the price given", () => {
  // GOOGL 2026-12-17, 29D at 36.8%: the header's ±1σ 28.79 (10.4%).
  const movePct = 36.8 * Math.sqrt(29 / 365);
  const levels = sdLevels(277.46, movePct, 3);
  assert.equal(levels.length, 3);
  assert.ok(Math.abs(levels[0].move - 28.78) < 0.02);
  assert.ok(Math.abs((levels[0].low ?? 0) - 248.68) < 0.02);
  assert.ok(Math.abs(levels[0].high - 306.24) < 0.02);
  assert.ok(Math.abs(levels[2].move - 3 * levels[0].move) < 1e-9);
});

test("σ lines: none without a move or a count; no price at or below zero", () => {
  assert.deepEqual(sdLevels(100, null, 2), []);
  assert.deepEqual(sdLevels(100, 10, 0), []);
  assert.deepEqual(sdLevels(null, 10, 2), []);
  const wide = sdLevels(100, 60, 2);
  assert.equal(wide[0].low, 40);
  assert.equal(wide[1].low, null);
  assert.equal(wide[1].high, 220);
});

test("strike window widens to the last σ line and never narrows", () => {
  assert.equal(rangeForSd(25, 10.4, 1), 25);
  assert.equal(rangeForSd(25, 10.4, 2), 25);
  assert.equal(rangeForSd(25, 10.4, 3), 34);
  assert.equal(rangeForSd(50, 10.4, 3), 50);
  assert.equal(rangeForSd(0, 10.4, 3), 0);
  assert.equal(rangeForSd(25, 40, 3), 0);
  assert.equal(rangeForSd(25, null, 3), 25);
});
