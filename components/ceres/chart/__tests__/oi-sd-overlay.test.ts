import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { sdLevels } from "../../lib/options-term.ts";
import {
  SD_RAIL_PX,
  SD_TAG_PX,
  createOiSdOverlay,
  sdExpiryLabel,
  sdMarks,
} from "../oi-sd-overlay.ts";

const SD = { expiry: "2027-01-29", days: 42, atmIvPct: 40, movePct: 10 };
const toY = (p: number) => 1000 - p * 5; // 100 → 500 px

test("±1…±n σ around the live price, the same levels as OPT's smile", () => {
  const marks = sdMarks(SD, 100, 2, toY, 1000);
  assert.deepEqual(
    marks.map((m) => m.price),
    [120, 110, 90, 80]
  );
  const ref = sdLevels(100, SD.movePct, 2);
  assert.deepEqual([marks[1].price, marks[2].price], [ref[0].high, ref[0].low]);
  assert.equal(marks[1].y, 450);
  assert.equal(marks[1].text, "+1σ 110.00 (+10.0%) 29 JAN");
  assert.equal(marks[3].text, "−2σ 80.00 (−20.0%) 29 JAN");
});

test("a level off the pane keeps its tag, with an arrow and no line", () => {
  const marks = sdMarks(SD, 100, 1, (p) => (p - 100) * -100 + 200, 400); // 110 → −800, 90 → 1200
  assert.deepEqual(
    marks.map((m) => m.y),
    [null, null]
  );
  assert.ok(marks[0].text.startsWith("▲ +1σ") && marks[1].text.startsWith("▼ −1σ"));
  assert.equal(marks[0].tagY, SD_TAG_PX / 2);
  assert.equal(marks[1].tagY, 400 - SD_RAIL_PX - SD_TAG_PX / 2); // above the event rail
});

test("tags never overlap and stay on the pane", () => {
  for (const scale of [0.1, 1, 50]) {
    const marks = sdMarks(SD, 100, 3, (p) => 150 - (p - 100) * scale, 300);
    assert.equal(marks.length, 6);
    for (let i = 1; i < marks.length; i++) {
      assert.ok(marks[i].tagY - marks[i - 1].tagY >= SD_TAG_PX - 1e-9, `scale ${scale}`);
    }
    assert.ok(marks[0].tagY >= SD_TAG_PX / 2 && marks[5].tagY <= 300 - SD_RAIL_PX - SD_TAG_PX / 2);
  }
});

test("a lower level at or below zero is not drawn", () => {
  const marks = sdMarks({ ...SD, movePct: 60 }, 100, 2, toY, 1000);
  assert.deepEqual(
    marks.map((m) => m.price),
    [220, 160, 40]
  );
});

test("expiry label", () => {
  assert.equal(sdExpiryLabel("2027-01-08"), "8 JAN");
});

test("the count repaints in place: never an input of `overlays`", () => {
  const src = readFileSync(new URL("../useChartIndicators.ts", import.meta.url), "utf8");
  const at = src.indexOf("const overlays: CanvasOverlay[] = useMemo(");
  const body = src.slice(at, src.indexOf("]);", at));
  assert.ok(at > 0 && !/oiSd|sdOverlay/.test(body));
  assert.equal(createOiSdOverlay(null, 1).id, "oi-sd");
});
