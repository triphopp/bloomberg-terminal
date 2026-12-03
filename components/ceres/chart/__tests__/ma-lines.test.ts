import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MA_MAX_LINES,
  type MaInstance,
  type MaLine,
  groupChipItems,
  maInstancesOf,
  maLinesError,
  nextMaColor,
  nextMaPeriod,
  planMaLines,
} from "../ma-lines.ts";
import type { ChartIndicator } from "../types.ts";

const inst = (period: number, color = "#ffc107"): MaInstance => ({
  instanceId: `ema-${period}`,
  period,
  color,
});
const line = (period: number | "", color = "#ffc107"): MaLine => ({ period, color });

test("a line left alone is not touched", () => {
  const plan = planMaLines([inst(20), inst(50, "#2196f3")], [line(20), line(50, "#2196F3")]);
  assert.deepEqual(plan, { remove: [], upsert: [] });
});

test("add, remove and recolour in one apply", () => {
  const plan = planMaLines(
    [inst(20), inst(50, "#2196f3"), inst(200, "#f44336")],
    [line(20, "#4caf50"), line(50, "#2196f3"), line(100, "#9c27b0")]
  );
  assert.deepEqual(plan.remove, ["ema-200"]);
  assert.deepEqual(plan.upsert, [
    { period: 20, color: "#4caf50" },
    { period: 100, color: "#9c27b0" },
  ]);
});

test("changing a period is remove + add, matched by period", () => {
  const plan = planMaLines([inst(20)], [line(30)]);
  assert.deepEqual(plan, { remove: ["ema-20"], upsert: [{ period: 30, color: "#ffc107" }] });
});

test("an empty list removes every line", () => {
  assert.deepEqual(planMaLines([inst(9), inst(21)], []).remove, ["ema-9", "ema-21"]);
});

test("validation: range, whole numbers, duplicates, cap", () => {
  assert.equal(maLinesError([line(20), line(50)]), null);
  assert.equal(maLinesError([]), null);
  assert.match(maLinesError([line("")]) ?? "", /whole number/);
  assert.match(maLinesError([line(1)]) ?? "", /whole number/);
  assert.match(maLinesError([line(501)]) ?? "", /whole number/);
  assert.match(maLinesError([line(20.5)]) ?? "", /whole number/);
  assert.match(maLinesError([line(20), line(20)]) ?? "", /twice/);
  const many = Array.from({ length: MA_MAX_LINES + 1 }, (_, i) => line(i + 2));
  assert.match(maLinesError(many) ?? "", /At most/);
});

test("new rows suggest an unused period and colour", () => {
  assert.equal(nextMaPeriod([line(20), line(50)]), 200);
  assert.notEqual(nextMaColor([line(20, "#ffc107")]), "#ffc107");
});

test("instances read the user's own period (DAYS mode), not the scaled bar count", () => {
  const ind = {
    id: "ema-140",
    config: { entryId: "ema", period: 140, color: "#2196f3", inputParams: { period: 20 } },
  } as unknown as ChartIndicator;
  const other = {
    id: "sma-50",
    config: { entryId: "sma", period: 50 },
  } as unknown as ChartIndicator;
  assert.deepEqual(maInstancesOf([ind, other], "ema"), [
    { instanceId: "ema-140", period: 20, color: "#2196f3" },
  ]);
});

test("legend folds each MA's lines into one chip, in chart order", () => {
  const mk = (id: string, entryId: string) =>
    ({ id, config: { entryId } }) as unknown as ChartIndicator;
  const items = groupChipItems([
    mk("ema-20", "ema"),
    mk("rsi", "rsi"),
    mk("ema-50", "ema"),
    mk("sma-200", "sma"),
    mk("ema-200", "ema"),
  ]);
  assert.deepEqual(
    items.map((i) =>
      i.kind === "single" ? i.ind.id : `${i.entryId}:${i.members.map((m) => m.id).join(",")}`
    ),
    ["ema:ema-20,ema-50,ema-200", "rsi", "sma:sma-200"]
  );
});
