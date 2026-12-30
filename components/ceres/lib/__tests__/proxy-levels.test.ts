import assert from "node:assert/strict";
import test from "node:test";
import {
  type ProxyLevel,
  type ProxyLevelsOut,
  hasProxyLevels,
  levelLabel,
  proxyLevelsTitle,
  proxyLines,
} from "../proxy-levels.ts";

const level = (o: Partial<ProxyLevel>): ProxyLevel => ({
  price: 3850,
  proxyPrice: 350,
  callOi: 57_390,
  putOi: 54_356,
  rank: 1,
  callWall: false,
  putWall: false,
  zeroGamma: false,
  ...o,
});

const answer = (o: Partial<ProxyLevelsOut> = {}): ProxyLevelsOut => ({
  symbol: "GC=F",
  proxy: "GLD",
  available: true,
  reason: null,
  ratio: { ratio: 11, bars: 8, spread: 0.0008, asOf: "2026-12-24T17:45:00Z" },
  oiAsOf: "2026-12-24",
  capturedAt: "2026-12-24 17:29:00",
  live: false,
  maxDte: 60,
  bandPct: 10,
  levels: [
    level({ price: 3685, proxyPrice: 335, callOi: 1, putOi: 2, rank: 2, putWall: true }),
    level({ price: 3833.5, proxyPrice: 348.5, callOi: 0, putOi: 0, rank: null, zeroGamma: true }),
    level({ callWall: true }),
  ],
  notes: [],
  ...o,
});

test("only futures whose fund holds the same thing", () => {
  assert.ok(hasProxyLevels("GC=F") && hasProxyLevels("mgc=f"));
  for (const s of ["CL=F", "GLD", "SI=F", "", null, undefined]) assert.ok(!hasProxyLevels(s));
});

test("a label names the fund and the strike, and stays short", () => {
  assert.equal(levelLabel(level({}), "GLD"), "GLD 350");
  assert.equal(
    levelLabel(level({ callWall: true, putWall: true }), "GLD"),
    "GLD 350 CALL+PUT WALL"
  );
  assert.equal(
    levelLabel(level({ proxyPrice: 348.5, zeroGamma: true }), "GLD"),
    "GLD 348.50 ZERO Γ"
  );
});

test("only lines near the price hold the scale", () => {
  const lines = proxyLines(answer(), 3700);
  assert.deepEqual(
    lines.map((l) => [l.price, l.wall, l.zeroGamma, l.keepInView]),
    [
      [3685, true, false, true], // −0.41%
      [3833.5, false, true, false], // +3.6%
      [3850, true, false, false],
    ]
  );
  assert.equal(lines[2].title, "GLD 350 CALL WALL");
});

test("without a price nothing stretches the scale", () => {
  const lines = proxyLines(answer(), null);
  assert.equal(lines.length, 3);
  assert.ok(lines.every((l) => !l.keepInView));
});

test("an unavailable answer draws nothing and says why", () => {
  const none = answer({ available: false, ratio: null, levels: [], reason: "no shared bar" });
  assert.deepEqual(proxyLines(none, 3700), []);
  assert.deepEqual(proxyLines(undefined, 3700), []);
  assert.equal(proxyLevelsTitle(none, 3700), "GLD OI: no shared bar");
});

test("the tooltip lists from the top down and says what the lines are not", () => {
  const text = proxyLevelsTitle(answer({ notes: ["a note"] }), 3700);
  assert.ok(text.indexOf("3,850.00") < text.indexOf("3,685.00"));
  assert.match(
    text,
    /3,850\.00 {2}GLD 350 CALL WALL {2}OI 111,746 \(calls 57,390, puts 54,356\) {2}\+4\.1%/
  );
  for (const part of [
    "× 11.0000",
    "2026-12-24",
    "not COMEX",
    "long or short",
    "Not tested",
    "a note",
  ])
    assert.ok(text.includes(part), part);
  assert.doesNotMatch(text, /\b(buy|sell|bullish|bearish)\b/i);
});
