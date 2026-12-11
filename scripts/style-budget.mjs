#!/usr/bin/env node
/**
 * Style budget — a ratchet on hard-coded colours (2026-12-11).
 *
 * 3,365 hex colours sit in components/ and app/. Each one ignores the theme
 * (`lib/theme-config.ts`, dark + light), so the light theme is wrong wherever
 * one is. They cannot all be migrated at once; this makes sure the number only
 * goes down:
 *
 * - **hex, per file**: a file may not hold more hex colours than its budget in
 *   `scripts/style-budget.json`; a file that is not listed (a new one) gets 0.
 *   A colour that must stay literal carries `hex-ok: <reason>` on its line.
 * - **`style={{`, in total**: inline styles are how a runtime theme value reaches
 *   an element (`style={{ color: colors.text }}`), so a new file may use them —
 *   but the repo-wide count may not grow.
 * - a count **below** its budget fails too, until the budget is lowered
 *   (`npm run style-budget`), so a colour taken out cannot quietly come back.
 *
 *   node scripts/style-budget.mjs          # check (what the test runs)
 *   node scripts/style-budget.mjs --write  # record the current counts
 *
 * Held by components/ceres/lib/__tests__/style-budget.test.ts.
 */
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
export const BUDGET_FILE = join(ROOT, "scripts", "style-budget.json");

const SCAN = ["components", "app"];
/** The palette itself, and code that is not UI. */
const SKIP = [/\/__tests__\//, /\/legacy\//, /^components\/ceres\/lib\/theme-config\.ts$/];

// #rgb #rgba #rrggbb #rrggbbaa, not part of a word or an HTML entity (&#123;).
const HEX = /(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b/g;
const STYLE = /style=\{\{/g;

function* files(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (name !== "node_modules") yield* files(p);
    } else if (/\.(tsx?|jsx?)$/.test(name)) {
      yield p;
    }
  }
}

/** Hex colours and inline styles in one source text. Comment lines do not count. */
export function countText(text) {
  let hex = 0;
  let style = 0;
  for (const line of text.split("\n")) {
    const t = line.trim();
    if (t.startsWith("//") || t.startsWith("*") || t.startsWith("/*")) continue;
    if (!line.includes("hex-ok:")) hex += (line.match(HEX) ?? []).length;
    style += (line.match(STYLE) ?? []).length;
  }
  return { hex, style };
}

/** { files: { path: hex }, styleTotal } over the repo as it is on disk. */
export function measure(root = ROOT) {
  const out = {};
  let styleTotal = 0;
  for (const top of SCAN) {
    for (const abs of files(join(root, top))) {
      const rel = relative(root, abs).split("\\").join("/");
      if (SKIP.some((re) => re.test(rel))) continue;
      const { hex, style } = countText(readFileSync(abs, "utf8"));
      styleTotal += style;
      if (hex > 0) out[rel] = hex;
    }
  }
  const sorted = Object.fromEntries(
    Object.keys(out)
      .sort()
      .map((k) => [k, out[k]])
  );
  return { files: sorted, styleTotal };
}

/** Every way `now` breaks `budget`, as readable lines. Empty = within budget. */
export function compare(now, budget) {
  const problems = [];
  const fix = "run `npm run style-budget` to record the lower count";
  for (const [file, hex] of Object.entries(now.files)) {
    const allowed = budget.files[file] ?? 0;
    if (hex > allowed) {
      problems.push(
        `${file}: ${hex} hex colours, budget ${allowed} — use a theme colour (colors.* from lib/theme-config.ts), or mark a colour that must stay literal with \`hex-ok: <reason>\``
      );
    } else if (hex < allowed) {
      problems.push(`${file}: ${hex} hex colours, budget still ${allowed} — ${fix}`);
    }
  }
  for (const [file, allowed] of Object.entries(budget.files)) {
    if (!(file in now.files) && allowed > 0) {
      problems.push(
        `${file}: no hex colours left (or file gone), budget still ${allowed} — ${fix}`
      );
    }
  }
  if (now.styleTotal > budget.styleTotal) {
    problems.push(
      `style={{ total ${now.styleTotal}, budget ${budget.styleTotal} — prefer a className; an inline style only for a runtime value`
    );
  } else if (now.styleTotal < budget.styleTotal) {
    problems.push(`style={{ total ${now.styleTotal}, budget still ${budget.styleTotal} — ${fix}`);
  }
  return problems;
}

function main() {
  const now = measure();
  const hexTotal = Object.values(now.files).reduce((a, b) => a + b, 0);
  if (process.argv.includes("--write")) {
    const doc = { note: "Written by scripts/style-budget.mjs --write. Lower only.", ...now };
    writeFileSync(BUDGET_FILE, `${JSON.stringify(doc, null, 2)}\n`);
    console.log(
      `style budget: ${hexTotal} hex colours in ${Object.keys(now.files).length} files, ${now.styleTotal} style={{`
    );
    return;
  }
  const problems = compare(now, JSON.parse(readFileSync(BUDGET_FILE, "utf8")));
  for (const p of problems) console.error(p);
  console.log(
    `style budget: ${hexTotal} hex colours, ${now.styleTotal} style={{ — ${problems.length ? "FAIL" : "ok"}`
  );
  process.exitCode = problems.length ? 1 : 0;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) main();
