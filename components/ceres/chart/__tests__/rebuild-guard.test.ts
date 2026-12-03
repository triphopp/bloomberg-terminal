/**
 * Rebuild guard — the chart may only be torn down and built again for a change
 * of shape, never for a tool click or a new size (see ../rebuild-guard.ts).
 *
 * Twice the same bug: arming REG (2026-09-27) and Price Range (2026-12-01)
 * reset the price scale, because a per-click value or a height reached the
 * build effect's deps. These checks fail at the commit that would bring it
 * back, whichever tool or view it comes from.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { BUILD_INPUTS, TOOL_STATE_PATTERN, changedBuildInputs } from "../rebuild-guard.ts";

const CHART = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (f: string) => readFileSync(join(CHART, f), "utf8");

/** Identifiers of a deps array, comments stripped. */
function depsOf(src: string): string[] {
  return src
    .replace(/\/\/[^\n]*/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

/** The deps array closing the effect whose body contains `marker`. */
function effectDeps(src: string, marker: string): string[] {
  const at = src.indexOf(marker);
  assert.ok(at >= 0, `marker not found: ${marker}`);
  const close = src.indexOf("\n  }, [", at);
  assert.ok(close >= 0, "deps array of the build effect not found");
  const start = close + "\n  }, [".length;
  const end = src.indexOf("]);", start);
  return depsOf(src.slice(start, end));
}

/** The deps array of `const <name> ... = useMemo(...)`. */
function memoDeps(src: string, name: string): string[] {
  const at = src.search(new RegExp(`const ${name}\\b[^=]*= useMemo\\(`));
  assert.ok(at >= 0, `useMemo ${name} not found`);
  const close = src.indexOf("\n  }, [", at);
  const start = close + "\n  }, [".length;
  return depsOf(src.slice(start, src.indexOf("]);", start)));
}

test("ModularChart build effect depends on BUILD_INPUTS exactly", () => {
  const deps = effectDeps(read("ModularChart.tsx"), "createChart(container");
  assert.deepEqual(
    deps,
    [...BUILD_INPUTS],
    "The chart build effect's deps changed. A new dep REBUILDS the chart (resets the price " +
      "scale) every time it changes. Per-click tool state → drawingOverlay; a size → " +
      "applyLayoutRef; new bars → the refill effect. If a rebuild really is needed, add the " +
      "name to BUILD_INPUTS in chart/rebuild-guard.ts with the reason."
  );
});

test("the dev watchdog lists the same inputs as the deps array", () => {
  const src = read("ModularChart.tsx");
  const at = src.indexOf("const buildInputs: BuildInputs = {");
  assert.ok(at >= 0, "buildInputs object not found");
  const body = src.slice(at, src.indexOf("};", at));
  for (const k of BUILD_INPUTS) assert.match(body, new RegExp(`\\b${k}\\b`), k);
});

test("no size reaches the build inputs", () => {
  for (const k of BUILD_INPUTS) {
    // heightReady is a one-time gate (measured yet?), not a size.
    assert.doesNotMatch(k, /(height|width|size|sig)$/i, `${k}: sizes are applied in place`);
  }
});

test("tool state never feeds `overlays` (a build input)", () => {
  const deps = memoDeps(read("useChartIndicators.ts"), "overlays");
  const leaked = deps.filter((d) => TOOL_STATE_PATTERN.test(d.replace(/\?\..*$|\..*$/, "")));
  assert.deepEqual(
    leaked,
    [],
    `overlays depends on tool state (${leaked.join(", ")}) — every click would rebuild the chart. Put it in drawingOverlay instead.`
  );
});

test("TOOL_STATE_PATTERN catches the tools we have", () => {
  for (const n of [
    "rangeArmed",
    "rangeStart",
    "rangeEnd",
    "trendPending",
    "trendLines",
    "regressionChannels",
    "selectedTrendId",
    "anchor",
    "drawingOverlay",
  ]) {
    assert.match(n, TOOL_STATE_PATTERN, n);
  }
  for (const n of ["showVolumeProfile", "vpConfig", "chartType", "sdZonesConfig"]) {
    assert.doesNotMatch(n, TOOL_STATE_PATTERN, n);
  }
});

test("changedBuildInputs names what differs by identity", () => {
  const a = {
    isDark: true,
    heightReady: true,
    indicators: [],
    overlays: [],
    pricePrecision: 2,
    rsiScale: {},
    rebuildTick: 0,
  };
  assert.deepEqual(changedBuildInputs(null, a), []);
  assert.deepEqual(changedBuildInputs(a, { ...a }), []);
  assert.deepEqual(changedBuildInputs(a, { ...a, overlays: [], rebuildTick: 1 }), [
    "overlays",
    "rebuildTick",
  ]);
});
