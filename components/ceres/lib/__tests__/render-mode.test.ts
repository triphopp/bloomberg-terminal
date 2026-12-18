import assert from "node:assert/strict";
import { test } from "node:test";
import { SOFTWARE_TICKER_FPS, detectRenderMode, renderMode, tickerSteps } from "../render-mode.ts";

test("GPU when either WebGL context comes up without a performance caveat", () => {
  assert.equal(
    detectRenderMode((k) => (k === "webgl2" ? {} : null)),
    "gpu"
  );
  assert.equal(
    detectRenderMode((k) => (k === "webgl" ? {} : null)),
    "gpu"
  );
});

test("software when the browser refuses both, or getContext throws", () => {
  assert.equal(
    detectRenderMode(() => null),
    "software"
  );
  assert.equal(
    detectRenderMode(() => {
      throw new Error("no canvas");
    }),
    "software"
  );
});

test("the server never claims software", () => {
  assert.equal(renderMode(), "gpu");
});

test("the crawl steps SOFTWARE_TICKER_FPS times a second over its loop", () => {
  assert.equal(tickerSteps(30), 30 * SOFTWARE_TICKER_FPS);
  assert.equal(tickerSteps(0), 1);
});

test("the step rate divides 60, so the gaps between steps are even, and is fast enough to read as motion", () => {
  assert.equal(60 % SOFTWARE_TICKER_FPS, 0);
  assert.ok(SOFTWARE_TICKER_FPS >= 30);
});
