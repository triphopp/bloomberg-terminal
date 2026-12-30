import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { ApiError } from "../api.ts";
import { failedText, isOurBug } from "../query-errors.ts";

test("a write that names itself is told with the reason; the others show their own", () => {
  const refused = new ApiError("/api/x", 503, null, "Backend unavailable");
  assert.equal(
    failedText({ failed: "Not acknowledged" }, refused),
    "Not acknowledged — Backend unavailable"
  );
  assert.equal(failedText(undefined, refused), null);
  assert.equal(failedText({ failed: undefined }, refused), null);
});

test("our bugs are told apart from requests that failed", () => {
  assert.equal(isOurBug(new TypeError("Cannot read properties of undefined")), true);
  assert.equal(isOurBug(new ApiError("/u", 0, null, "Not JSON (HTTP 200)")), true);
  assert.equal(isOurBug(new ApiError("/u", 503, null, "Backend unavailable")), false);
  for (const said of ["Failed to fetch", "NetworkError when attempting to fetch", "Load failed"])
    assert.equal(isOurBug(new TypeError(said)), false, said);
  assert.equal(isOurBug(new DOMException("aborted", "AbortError")), false);
  assert.equal(isOurBug(new Error("HTTP 500")), false);
});

// ── source rule ──────────────────────────────────────────────────────────────

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..", "..");

function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "__tests__" || name.startsWith(".")) continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) sourceFiles(p, out);
    else if (/\.tsx?$/.test(name)) out.push(p);
  }
  return out;
}

/** The text inside the brackets that open at `from - 1`. */
function argsOf(src: string, from: number): string {
  let depth = 1;
  let i = from;
  for (; i < src.length && depth > 0; i++) {
    if (src[i] === "(") depth += 1;
    else if (src[i] === ")") depth -= 1;
  }
  return src.slice(from, i);
}

/** Lines with a useMutation whose failure nothing shows. */
function mute(src: string): number[] {
  const found: number[] = [];
  for (const m of src.matchAll(/(?:const (\w+) = |return )useMutation\s*(?:<[^(]*>)?\(/g)) {
    const at = m.index ?? 0;
    const args = argsOf(src, at + m[0].length);
    if (/\bonError\b|\bfailed\b/.test(args)) continue;
    if (m[1] && new RegExp(`\\b${m[1]}\\.(error|isError|mutateAsync)\\b`).test(src)) continue;
    const line = src.slice(0, at).split("\n").length;
    if ((src.split("\n")[line - 2] ?? "").includes("error-ok:")) continue;
    found.push(line);
  }
  return found;
}

test("the scan sees what it should", () => {
  const write = (args: string, rest = "") => `const save = useMutation({${args}});\n${rest}`;
  assert.deepEqual(mute(write("mutationFn: () => f()")), [1]);
  assert.deepEqual(mute("const x = 1;\nreturn useMutation({ mutationFn: f });"), [2]);
  assert.deepEqual(mute(write('meta: { failed: "Not saved" }')), []);
  assert.deepEqual(mute(write("mutationFn: f, onError: g")), []);
  assert.deepEqual(mute(write("mutationFn: f", "{save.error && <p />}")), []);
  assert.deepEqual(mute(`// error-ok: Panel.tsx shows it\n${write("mutationFn: f")}`), []);
});

test("a write that failed is always shown (meta.failed, onError, .error, or `error-ok: <where>`)", () => {
  const found = sourceFiles(join(ROOT, "components")).flatMap((file) =>
    mute(readFileSync(file, "utf8")).map((line) => `${relative(ROOT, file)}:${line}`)
  );
  assert.deepEqual(found, [], `a failed write nobody hears of:\n${found.join("\n")}`);
});
