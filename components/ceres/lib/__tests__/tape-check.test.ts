import assert from "node:assert/strict";
import test from "node:test";
import {
  type HedgeDay,
  type HedgeTest,
  type TapeBars,
  type TapeStatus,
  archiveLine,
  flowSeries,
  fmtAgo,
  groupDays,
  minuteLabel,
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
    source: "sip",
    asOf: "",
    sipPending: 0,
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
  // still loading, or failed, is not "no data"
  assert.equal(verdict(undefined, { isPending: true, error: null }).kind, "loading");
  const failed = verdict(undefined, { isPending: false, error: new Error("backend down") });
  assert.equal(failed.kind, "error");
  assert.match(failed.detail, /backend down/);
  assert.equal(verdict(null, { isPending: false, error: null }).chip, "TAPE: NO GEX DAY YET");
  // a failed refetch keeps the last good answer
  assert.equal(verdict(hedge({}), { error: new Error("x") }).kind, "collecting");
  assert.match(verdict(hedge({ sipPending: 3 })).detail, /3 more sessions being pulled/);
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
  state: "idle",
  error: null,
  pulling: null,
  left: 0,
  symbols: ["SPY"],
  stored: { SPY: 14 },
  held: { SPY: 13 },
  configured: true,
  drive: { root: "G:/x", device: "user", lease: null },
  ...over,
});

test("archive line says what is held and what is being done", () => {
  const now = Date.parse("2026-12-24T02:00:40Z");
  assert.equal(
    archiveLine(status({}), "spy", now).text,
    "UP TO DATE · SPY: 14 days with GEX · prints held for 13 · pulled after each close"
  );
  const pulling = archiveLine(
    status({ state: "pulling", pulling: { symbol: "MSFT", day: "2026-12-22" }, left: 1 }),
    "SPY",
    now
  );
  assert.equal(pulling.tone, "live");
  assert.match(pulling.text, /PULLING MSFT 2026-12-22 · 1 session to go/);
  const reader = archiveLine(
    status({
      state: "reader",
      drive: {
        root: "G:/x",
        device: "user",
        lease: { device: "mac", heartbeat: now / 1000 - 30 },
      },
    }),
    "SPY",
    now
  );
  assert.match(reader.text, /PULLED BY mac \(seen 30s ago\)/);
  assert.match(archiveLine(status({}), "ORCL", now).text, /ORCL: 0 days .* not in WATCHLIST/);
  assert.equal(archiveLine(status({ configured: false }), "SPY", now).tone, "warn");
  assert.equal(archiveLine(status({ state: "off" }), "SPY", now).tone, "warn");
  assert.match(
    archiveLine(status({ state: "error", error: "disk" }), "SPY", now).text,
    /ERROR: disk/
  );
  assert.match(
    archiveLine(status({ drive: { root: null, device: "user", lease: null } }), "SPY", now).text,
    /no Drive/
  );
  assert.equal(archiveLine(null, "SPY", now).tone, "idle");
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
