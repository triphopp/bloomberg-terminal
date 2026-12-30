import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type BriefBoard,
  type DimensionStatus,
  type RecordedDay,
  type RiskLevel,
  type SignalState,
  changesSince,
  levelReason,
  levelRun,
  nextStep,
} from "../tail-brief.ts";

const sig = (id: string, state: SignalState) => ({ id, label: id.toUpperCase(), state });
const dim = (id: string, status: DimensionStatus, active: string[] = []) => ({
  id,
  label: id.toUpperCase(),
  status,
  active_signals: active,
});

/** The shape of the 2026-12-24 board: correlation in ALERT, tail pricing on watch. */
const board = (over: Partial<BriefBoard> = {}): BriefBoard => ({
  data_date: "2026-12-24",
  risk_level: "CAUTION",
  risk_basis: { dimensions: "CAUTION", driver: "dimensions" },
  dimensions: [
    dim("equity_vol", "NORMAL"),
    dim("tail_pricing", "WATCH", ["skew"]),
    dim("correlation", "ALERT", ["dcc", "hmm"]),
  ],
  signals: [sig("vix", "off"), sig("skew", "on"), sig("dcc", "on"), sig("hmm", "on")],
  events: [{ id: "corr", name: "Correlation Spike", severity: "ACTIVE" }],
  ...over,
});

const day = (
  date: string,
  level: RiskLevel,
  states: Record<string, SignalState>,
  events: { id: string; name: string }[] = []
): RecordedDay => ({
  snapshot_date: date,
  risk_level: level,
  signals_json: Object.entries(states).map(([id, state]) => ({ id, state })),
  events_json: events,
});

test("the reason names the dimensions and their lit signals", () => {
  const r = levelReason(board());
  assert.deepEqual(r.alert, [{ id: "correlation", label: "CORRELATION", signals: ["DCC", "HMM"] }]);
  assert.deepEqual(r.watch, [{ id: "tail_pricing", label: "TAIL_PRICING", signals: ["SKEW"] }]);
  // The event is on the board but did not set the level.
  assert.deepEqual(r.raisedBy, []);
  assert.equal(r.withoutEvents, null);
});

test("a level raised by an event says so, and what the dimensions alone read", () => {
  const r = levelReason(
    board({
      dimensions: [dim("equity_vol", "NORMAL")],
      risk_basis: { dimensions: "NORMAL", driver: "events" },
      events: [
        { id: "a", name: "Rates Volatility Shock", severity: "SEVERE" },
        { id: "b", name: "Dollar Rally", severity: "WATCH" },
      ],
    })
  );
  assert.deepEqual(r.raisedBy, ["Rates Volatility Shock"]);
  assert.equal(r.withoutEvents, "NORMAL");
});

test("the next step follows the backend's rule", () => {
  const at = (risk_level: RiskLevel, ...s: DimensionStatus[]) =>
    nextStep(board({ risk_level, dimensions: s.map((x, i) => dim(`d${i}`, x)) }));
  assert.match(at("NORMAL", "NORMAL", "NORMAL") ?? "", /One dimension in ALERT, or two on watch/);
  assert.match(at("NORMAL", "WATCH", "NORMAL") ?? "", /One more dimension on watch/);
  assert.match(at("CAUTION", "WATCH", "WATCH") ?? "", /Two dimensions in ALERT make it ELEVATED/);
  assert.match(at("CAUTION", "ALERT", "WATCH") ?? "", /One more .* ELEVATED/);
  assert.match(at("ELEVATED", "ALERT", "ALERT") ?? "", /One more .* HIGH/);
  assert.equal(at("HIGH", "ALERT", "ALERT", "ALERT"), null);
  // An event already holds the level at or above the dimensions' next step.
  assert.equal(at("CAUTION", "NORMAL", "NORMAL"), null);
});

test("changes are against the last session before the board's own date", () => {
  const days = [
    day("2026-12-22", "NORMAL", { vix: "on", skew: "on", dcc: "on", hmm: "on" }),
    day("2026-12-23", "NORMAL", { vix: "on", skew: "off", dcc: "unknown", hmm: "on" }, [
      { id: "old", name: "Old Event" },
    ]),
    // The board's own row, already recorded.
    day("2026-12-24", "CAUTION", { vix: "off", skew: "on", dcc: "on", hmm: "on" }),
  ];
  const c = changesSince(board(), days);
  assert.equal(c?.since, "2026-12-23");
  assert.deepEqual(c?.level, { from: "NORMAL", to: "CAUTION" });
  assert.deepEqual(c?.on, ["SKEW"]); // DCC had no reading: not a change
  assert.deepEqual(c?.off, ["VIX"]);
  assert.deepEqual(c?.eventsNew, ["Correlation Spike"]);
  assert.deepEqual(c?.eventsOver, ["Old Event"]);
  assert.equal(c?.none, false);
});

test("no change is said as such; no record is not 'no change'", () => {
  const same = day("2026-12-23", "CAUTION", { vix: "off", skew: "on", dcc: "on", hmm: "on" }, [
    { id: "corr", name: "Correlation Spike" },
  ]);
  assert.equal(changesSince(board(), [same])?.none, true);
  assert.equal(changesSince(board(), []), null);
});

test("the run of a level stops at the first other level, or at the record's start", () => {
  const d = (date: string, l: RiskLevel) => day(date, l, {});
  assert.deepEqual(
    levelRun(board(), [
      d("2026-12-21", "NORMAL"),
      d("2026-12-22", "CAUTION"),
      d("2026-12-23", "CAUTION"),
    ]),
    { sessions: 3, since: "2026-12-22", atLeast: false }
  );
  assert.deepEqual(levelRun(board(), [d("2026-12-23", "CAUTION")]), {
    sessions: 2,
    since: "2026-12-23",
    atLeast: true,
  });
  assert.equal(levelRun(board(), []).sessions, 1);
});
