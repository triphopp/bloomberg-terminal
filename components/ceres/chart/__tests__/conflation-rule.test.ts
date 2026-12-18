import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

// The chart conflates (merges sub-pixel bars before drawing). A merged candle
// keeps open / highest high / lowest low / close — what the overdrawn pixel
// column showed anyway. A merged line or histogram point is one value, and a
// one-bar spike can vanish. So every series other than the candles either
//  - opts out with `...NO_CONFLATION`, or
//  - is conflated only together with an M4Primitive that draws it from the
//    series' columns: `m4 ? M4_LINE : NO_CONFLATION` then
//    `if (m4) series.attachPrimitive(new M4Primitive("line"))` for a line, or a
//    LineSeries with `...M4_BARS` then `new M4Primitive("bars")` for a histogram
//    (both hide the library's own drawing).
// (ModularChart.tsx, 2026-12-16.) A new `addSeries` that does neither fails here.

const ROOT = join(import.meta.dirname, "..", "..");

function sources(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (name === "__tests__" || name === "node_modules") continue;
    if (statSync(path).isDirectory()) out.push(...sources(path));
    else if (/\.(ts|tsx)$/.test(name)) out.push(path);
  }
  return out;
}

test("every series but the candles opts out of conflation or is drawn by M4", () => {
  const bad: string[] = [];
  let checked = 0;
  let m4 = 0;
  for (const file of sources(ROOT)) {
    const text = readFileSync(file, "utf8");
    const calls = text.matchAll(/addSeries\(\s*(\w+)\s*,\s*\{([\s\S]*?)\n\s*\}\)/g);
    for (const m of calls) {
      if (m[1] === "CandlestickSeries") continue;
      checked++;
      const at = text.slice(0, m.index).split("\n").length;
      const opts = m[2];
      if (/^\s*\.\.\.NO_CONFLATION,/.test(opts)) continue;
      const end = (m.index ?? 0) + m[0].length;
      const after = text.slice(end, end + 400);
      const line =
        m[1] === "LineSeries" &&
        opts.trimStart().startsWith("...(m4 ? M4_LINE : NO_CONFLATION),") &&
        after.includes('if (m4) series.attachPrimitive(new M4Primitive("line"));');
      const bars =
        m[1] === "LineSeries" &&
        opts.trimStart().startsWith("...M4_BARS,") &&
        after.includes('series.attachPrimitive(new M4Primitive("bars"));');
      if (line || bars) {
        m4++;
        continue;
      }
      bad.push(`${file.slice(ROOT.length + 1)}:${at} ${m[1]}`);
    }
  }
  assert.ok(checked >= 4, `found only ${checked} addSeries calls — the pattern no longer matches`);
  assert.ok(m4 >= 3, `only ${m4} series are drawn by M4`);
  assert.deepEqual(bad, [], "add ...NO_CONFLATION or the M4 pair to these series");
});

test("the chart has conflation switched on, and the two spreads mean what they say", () => {
  const text = readFileSync(join(ROOT, "chart", "ModularChart.tsx"), "utf8");
  assert.match(text, /enableConflation:\s*true/);
  assert.match(text, /const NO_CONFLATION = \{ conflationThresholdFactor: 0 \}/);
  assert.match(text, /const M4_LINE = \{ lineVisible: false \}/);
  assert.match(text, /const M4_BARS = \{ lineVisible: false,/);
});
