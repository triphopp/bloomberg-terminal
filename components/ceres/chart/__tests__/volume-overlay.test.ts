import assert from "node:assert/strict";
import { test } from "node:test";
import type { IPrimitivePaneRenderer } from "lightweight-charts";

import { getIndicatorEntry } from "../indicators/index.ts";
import { createVolume } from "../indicators/volume.ts";
import { VOLUME_BAND_SHARE, volumeBand } from "../price-margins.ts";
import {
  VolumeLabelPrimitive,
  clearOfPrice,
  lastVolume,
  volumeLabelText,
} from "../volume-label-primitive.ts";

test("volume is drawn over the price pane, not in a pane of its own", () => {
  assert.equal(createVolume().type, "overlay");
  assert.equal(getIndicatorEntry("volume")?.type, "overlay");
});

test("the band stands on the floor, above the event rail", () => {
  const plain = volumeBand(600, 0);
  assert.equal(plain.bottom, 0);
  assert.ok(Math.abs(1 - plain.top - VOLUME_BAND_SHARE) < 1e-12);
  const rail = volumeBand(600, 21);
  assert.ok(Math.abs(rail.bottom - 21 / 600) < 1e-12);
  assert.ok(rail.centre < plain.centre);
  // Same height with and without the rail — only lifted.
  assert.ok(Math.abs(1 - rail.top - rail.bottom - VOLUME_BAND_SHARE) < 1e-12);
});

test("margins stay valid in a pane of any height", () => {
  for (const h of [0, 1, 20, 60, 140, 600, 3000]) {
    for (const floor of [0, 21, 140]) {
      const b = volumeBand(h, floor);
      assert.ok(b.top >= 0 && b.bottom >= 0 && b.top + b.bottom <= 1, `${h}/${floor}`);
    }
  }
});

test("the label reads the last bar that traded", () => {
  assert.equal(lastVolume(Float64Array.from([5, 7, 9])), 9);
  assert.equal(lastVolume(Float64Array.from([5, 7, 0])), 7);
  assert.equal(lastVolume(Float64Array.from([0, 0])), null);
});

test("label text is three figures, at most five characters", () => {
  assert.equal(volumeLabelText(5_213_400), "5.21M");
  assert.equal(volumeLabelText(999_499), "999K");
  assert.equal(volumeLabelText(999_999), "1.00M");
  assert.equal(volumeLabelText(9_996), "10.0K");
  assert.equal(volumeLabelText(153_800_000), "154M");
  assert.equal(volumeLabelText(271_580), "272K");
  assert.equal(volumeLabelText(812), "812");
  assert.equal(volumeLabelText(0), "—");
  for (let v = 1; v < 9e14; v *= 1.37) assert.ok(volumeLabelText(v).length <= 5, String(v));
});

const style = { text: "t", background: "b", font: "10px monospace" };

/** What the label paints on an axis of `width`: the texts it filled. */
function painted(p: VolumeLabelPrimitive, width = 42): string[] {
  const texts: string[] = [];
  const context = {
    save() {},
    restore() {},
    fillRect() {},
    fillText: (text: string, x: number, _y: number, max: number) => {
      assert.ok(x + max <= width, "text may run past the axis");
      texts.push(text);
    },
  };
  const target = {
    useMediaCoordinateSpace: (f: (scope: unknown) => void) =>
      f({ context, mediaSize: { width, height: 400 } }),
  };
  for (const view of p.priceAxisPaneViews())
    view.renderer()?.draw(target as unknown as Parameters<IPrimitivePaneRenderer["draw"]>[0]);
  return texts;
}

test("the axis never measures the volume figure — a 0.15 stock's plot changed width with it", () => {
  // The library widens the axis for `priceAxisViews`, not for `priceAxisPaneViews`.
  assert.equal("priceAxisViews" in new VolumeLabelPrimitive(style), false);
});

test("the figure steps clear of the last price's label", () => {
  assert.equal(clearOfPrice(300, null, 400), 300);
  assert.equal(clearOfPrice(300, 100, 400), 300);
  assert.equal(clearOfPrice(300, 295, 400), 311);
  assert.equal(clearOfPrice(300, 305, 400), 289);
  // No room under it: over it instead, and the reverse at the top.
  assert.equal(clearOfPrice(392, 390, 400), 374);
  assert.equal(clearOfPrice(8, 10, 400), 26);
});

test("the label repaints on a change only", () => {
  let paints = 0;
  const p = new VolumeLabelPrimitive(style);
  p.attached({ requestUpdate: () => paints++ } as unknown as Parameters<typeof p.attached>[0]);
  assert.deepEqual(painted(p), []);
  p.setVolume(1000);
  p.setVolume(1000);
  assert.equal(paints, 1);
  assert.deepEqual(painted(p), ["1.00K"]);
  p.setVolume(null);
  assert.equal(paints, 2);
  assert.deepEqual(painted(p), []);
});
