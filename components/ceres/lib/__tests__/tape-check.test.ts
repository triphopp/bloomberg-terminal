import assert from "node:assert/strict";
import test from "node:test";
import {
  type HedgeDay,
  type HedgeTest,
  type TapeBars,
  type TapeStatus,
  flowSeries,
  fmtAgo,
  groupDays,
  minuteLabel,
  recorderLine,
  verdict,
} from "../tape-check.ts";

const day = (group: HedgeDay["group"], rows = 300): HedgeDay => ({
  date: "2026-12-02",
  group,
  gexNet: group === "long" ? 1e9 : group === "short" ? -1e9 : null,
  gexGross: null,
  spot: 100,
  rows,
  b: null,
  seB: null,
  coveredShare: 1,
  holes: 0,
  prints: 1000,
  volume: 1e6,
  quoteSidedShare: 0.5,
  retAutocorr: null,
  hedgeSharesPer1Pct: null,
  hedgeShareOfVolume: null,
});

const fit = { b: 0, seB: 0.001, tB: 0, c: 0, seC: 0.01, bars: 1000, days: 20 };

function hedge(over: Partial<HedgeTest>): HedgeTest {
  return {
    symbol: "SPY",
    barSeconds: 60,
    flow: "all",
    gexBy: "all",
    engine: "rust",
    source: "webull",
    asOf: "",
    sipPending: null,
    sipProgress: [],
    sipErrors: [],
    daysStored: 3,
    daysUsed: 3,
    groups: { long: null, short: null, unknown: null, all: null },
    difference: null,
    enough: false,
    minDays: 20,
    days: [day("long"), day("long"), day("short"), day("unknown"), day("long", 0)],
    model: "",
    reading: "",
    ...over,
  };
}

test("group days count only days with usable bars", () => {
  assert.deepEqual(groupDays(hedge({})), { long: 2, short: 1, unknown: 1 });
  assert.deepEqual(groupDays(null), { long: 0, short: 0, unknown: 0 });
});

test("verdict while collecting, then by the t of short − long", () => {
  assert.equal(verdict(null).kind, "none");
  assert.equal(verdict(hedge({ daysStored: 0, days: [] })).kind, "none");
  const collecting = verdict(hedge({}));
  assert.equal(collecting.kind, "collecting");
  assert.equal(collecting.chip, "TAPE 2/20 · 1/20D");
  assert.match(collecting.detail, /1 without a GEX reading/);
  // enough flag rules even with a large t
  assert.equal(
    verdict(hedge({ difference: { shortMinusLong: 1, se: 0.1, t: 10 } })).kind,
    "collecting"
  );
  const done = (t: number) =>
    verdict(
      hedge({
        enough: true,
        groups: { long: fit, short: fit, unknown: null, all: fit },
        difference: { shortMinusLong: t, se: 1, t },
      })
    );
  assert.equal(done(2.4).kind, "agrees");
  assert.equal(done(2.4).chip, "TAPE AGREES t 2.4");
  assert.equal(done(-3).kind, "contradicts");
  assert.equal(done(1.2).kind, "no-effect");
  assert.equal(done(-1.99).kind, "no-effect");
});

test("ago", () => {
  assert.equal(fmtAgo(null, 0), null);
  assert.equal(fmtAgo(0, 40_000), "40s");
  assert.equal(fmtAgo(0, 5 * 60_000), "5m");
  assert.equal(fmtAgo(0, 3 * 3600_000), "3h");
  assert.equal(fmtAgo(10_000, 0), "0s");
});

const status = (over: Partial<TapeStatus>): TapeStatus => ({
  state: "recording",
  error: null,
  interval: 20,
  symbols: ["SPY"],
  stored: { SPY: 3 },
  drive: { state: "writer", device: "user" },
  last: {
    SPY: {
      new: 10,
      pulled: 1000,
      full: true,
      hole: null,
      at: "2026-12-02T15:00:00Z",
      day: "2026-12-02",
    },
  },
  engine: "rust",
  ...over,
});

test("recorder line says who records and what is missing", () => {
  const now = Date.parse("2026-12-02T15:00:40Z");
  const live = recorderLine(status({}), "spy", now);
  assert.equal(live.tone, "live");
  assert.match(live.text, /RECORDING HERE · shared on Drive · last pull 40s ago · 3 days stored/);
  assert.match(
    recorderLine(status({ last: { SPY: { ...status({}).last.SPY, hole: [1, 2] } } }), "SPY", now)
      .text,
    /HOLE/
  );
  const reader = recorderLine(
    status({
      state: "reader",
      drive: { state: "reader", lease: { device: "mac", heartbeat: now / 1000 - 30 } },
    }),
    "SPY",
    now
  );
  assert.equal(reader.tone, "idle");
  assert.match(reader.text, /READER · recorded by mac · heartbeat 30s ago/);
  assert.match(recorderLine(status({}), "NVDA", now).text, /NVDA NOT RECORDED/);
  assert.equal(recorderLine(status({ state: "off" }), "SPY", now).tone, "warn");
  const starting = recorderLine(status({ state: "idle", drive: { state: "unknown" } }), "SPY", now);
  assert.equal(starting.tone, "idle");
  assert.match(starting.text, /STARTING/);
  assert.match(recorderLine(status({ state: "waiting_token" }), "SPY", now).text, /WEBULL TOKEN/);
  assert.match(
    recorderLine(status({ state: "closed" }), "SPY", now).text,
    /market shut · 3 days stored/
  );
  assert.match(
    recorderLine(status({ stored: {}, state: "closed" }), "SPY", now).text,
    /0 days stored/
  );
  assert.equal(recorderLine(null, "SPY", now).tone, "idle");
});

test("flow series by side only or with the tick rule, masked outside coverage", () => {
  const bars: TapeBars = {
    date: "2026-12-02",
    barSeconds: 60,
    originMs: 0,
    covered: [true, true, false, true],
    bars: {
      open: [1, 1, 1, null],
      high: [1, 1, 1, null],
      low: [1, 1, 1, null],
      close: [10, 10.1, 10.2, null],
      volume: [100, 100, 100, 0],
      buyQuote: [30, 0, 50, 0],
      sellQuote: [10, 0, 50, 0],
      buyTick: [60, 0, 0, 0],
      sellTick: [0, 100, 0, 0],
      unsigned: [0, 0, 0, 0],
      count: [3, 1, 2, 0],
    },
  };
  const q = flowSeries(bars, "quote");
  assert.equal(q[0].flow, 0.5);
  assert.equal(q[1].flow, null); // no sided volume
  assert.equal(q[2].flow, null); // not covered
  assert.equal(q[3].flow, null);
  const a = flowSeries(bars, "all");
  assert.equal(a[0].flow, 0.8);
  assert.equal(a[1].flow, -1);
  assert.equal(a[1].minute, 1);
  assert.equal(a[1].close, 10.1);
  assert.deepEqual(flowSeries(null, "all"), []);
});

test("minute labels", () => {
  assert.equal(minuteLabel(0), "09:30");
  assert.equal(minuteLabel(30), "10:00");
  assert.equal(minuteLabel(390), "16:00");
});
