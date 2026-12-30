/**
 * lib/api.ts — the shared client for this app's `/api/**` routes — and the source
 * rule that keeps components on it. Why: a refused request has a JSON body too,
 * and `fetch(url).then((r) => r.json())` handed it to React Query as good data
 * (the TAIL ribbon read a 503's `{ error }` as risk NORMAL). See the header of
 * lib/api.ts.
 */

import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { afterEach, test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  ApiError,
  apiGet,
  apiSend,
  errorText,
  readJson,
  refusalMessage,
  shouldRetry,
} from "../api.ts";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

type Seen = { url: string; init: RequestInit | undefined };

function stubFetch(status: number, body: string, seen: Seen[] = []) {
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    seen.push({ url, init });
    return new Response(status === 204 ? null : body, { status });
  }) as typeof fetch;
  return seen;
}

// ── behaviour ────────────────────────────────────────────────────────────────

test("apiGet returns the JSON of a 2xx answer", async () => {
  stubFetch(200, JSON.stringify({ risk_level: "HIGH" }));
  assert.deepEqual(await apiGet<{ risk_level: string }>("/api/x"), { risk_level: "HIGH" });
});

test("a proxy 503 with { error } throws instead of returning the body", async () => {
  stubFetch(503, JSON.stringify({ error: "Backend unavailable" }));
  await assert.rejects(apiGet("/api/tail-risk/signals"), (e: unknown) => {
    assert.ok(e instanceof ApiError);
    assert.equal(e.status, 503);
    assert.equal(e.message, "Backend unavailable");
    assert.equal(e.url, "/api/tail-risk/signals");
    assert.deepEqual(e.body, { error: "Backend unavailable" });
    return true;
  });
});

test("FastAPI's detail wins over error, and a missing list is exposed", async () => {
  stubFetch(422, JSON.stringify({ detail: { missing: ["evidence", "source"] } }));
  await assert.rejects(apiSend("/api/q", "POST", { a: 1 }), (e: unknown) => {
    assert.ok(e instanceof ApiError);
    assert.deepEqual(e.missing, ["evidence", "source"]);
    assert.equal(e.message, '{"missing":["evidence","source"]}');
    return true;
  });
  assert.equal(refusalMessage({ detail: "bad date", error: "x" }, 400), "bad date");
  assert.equal(refusalMessage({ detail: { message: "no such thesis" } }, 404), "no such thesis");
  assert.equal(refusalMessage(null, 500), "HTTP 500");
  assert.equal(refusalMessage({ error: "" }, 502), "HTTP 502");
  assert.equal(refusalMessage({ detail: "x".repeat(400) }, 500).length, 301);
});

test("a refusal whose body is not JSON still throws with the status", async () => {
  stubFetch(500, "<html>Internal Server Error</html>");
  await assert.rejects(apiGet("/api/x"), (e: unknown) => {
    assert.ok(e instanceof ApiError);
    assert.equal(e.status, 500);
    assert.equal(e.message, "HTTP 500");
    assert.equal(e.body, null);
    return true;
  });
});

test("a 200 that is not JSON throws; an empty 204 reads as undefined", async () => {
  stubFetch(200, "not json");
  await assert.rejects(apiGet("/api/x"), /Not JSON/);
  stubFetch(204, "");
  assert.equal(await apiSend("/api/x", "DELETE"), undefined);
});

test("apiSend sends JSON only when there is a body, and passes the signal", async () => {
  const seen = stubFetch(200, "{}");
  const ctl = new AbortController();
  await apiSend("/api/a", "POST", { x: 1 }, { signal: ctl.signal });
  await apiSend("/api/b", "DELETE");
  assert.equal(seen[0].init?.method, "POST");
  assert.equal(seen[0].init?.body, '{"x":1}');
  assert.deepEqual(seen[0].init?.headers, { "Content-Type": "application/json" });
  assert.equal(seen[0].init?.signal, ctl.signal);
  assert.equal(seen[1].init?.body, undefined);
  assert.equal(seen[1].init?.headers, undefined);
});

test("readJson takes a response fetched elsewhere", async () => {
  await assert.rejects(
    readJson(new Response('{"detail":"nope"}', { status: 409 }), "/api/y"),
    /nope/
  );
  assert.deepEqual(await readJson(new Response("[1,2]"), "/api/y"), [1, 2]);
});

test("shouldRetry asks a 5xx or a dropped connection again, never a plain 4xx", () => {
  const retry = shouldRetry(1);
  const err = (status: number) => new ApiError("/u", status, null, "x");
  assert.equal(retry(0, err(503)), true);
  assert.equal(retry(0, new TypeError("Failed to fetch")), true);
  assert.equal(retry(0, err(404)), false);
  assert.equal(retry(0, err(422)), false);
  assert.equal(retry(0, err(429)), true);
  assert.equal(retry(0, err(408)), true);
  assert.equal(retry(1, err(503)), false);
});

test("apiGet takes React Query's signal directly", async () => {
  const seen = stubFetch(200, "{}");
  const ctl = new AbortController();
  await apiGet("/api/a", ctl.signal);
  assert.equal(seen[0].init?.signal, ctl.signal);
});

test("errorText", () => {
  assert.equal(errorText(null), null);
  assert.equal(
    errorText(new ApiError("/u", 503, null, "Backend unavailable")),
    "Backend unavailable"
  );
  assert.equal(errorText("boom"), "boom");
});

// ── source rules ─────────────────────────────────────────────────────────────

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..", "..", "..", "..");
const SCAN = [join(ROOT, "components"), join(ROOT, "lib")];

function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "__tests__" || name.startsWith(".")) continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) sourceFiles(p, out);
    else if (/\.(ts|tsx)$/.test(name)) out.push(p);
  }
  return out;
}

// Matched over the whole file, so a call Biome wrapped over two lines is caught too.
const RULES: { id: string; re: RegExp; fix: string }[] = [
  {
    id: "unchecked-json",
    re: /\.then\(\s*\(?\s*(\w+)\s*\)?\s*=>\s*\1\.json\(\)\s*\)/g,
    fix: "apiGet(url, signal) / readJson(res) from components/ceres/lib/api.ts — a refused request's body is not data",
  },
  {
    id: "local-json-helper",
    re: /^[ \t]*(export\s+)?(async\s+)?function\s+(getJson|getJSON|fetchJson|fetchJSON|jsonOrThrow)\b/gm,
    fix: "import apiGet / readJson from components/ceres/lib/api.ts instead of another copy",
  },
  {
    // A refusal turned into "nothing": the panel then says "none" (2026-12-28).
    id: "refused-is-empty",
    re: /\b(\w+)\.ok\s*\?\s*(?:\(?await\s+)?\1\.json\(\)\)?\s*:\s*(?:null|undefined|\[\]|\{\})/g,
    fix: "apiGet, and show errorText(e) where the data would stand",
  },
  {
    id: "unchecked-json",
    re: /\(await fetch\([^;]*?\)\)\.json\(\)/g,
    fix: "apiGet(url, signal) from components/ceres/lib/api.ts",
  },
];

/** `const r = await fetch(…)` whose `r.json()` is used without a look at `r.ok` / `r.status`. */
function uncheckedAwait(src: string): number[] {
  const at: number[] = [];
  for (const m of src.matchAll(/\b(\w+)\s*\.json\(\)/g)) {
    const end = m.index ?? 0;
    const opened = [
      ...src
        .slice(0, end)
        .matchAll(new RegExp(`\\b(?:const|let)\\s+${m[1]}\\s*=\\s*await\\s+fetch\\(`, "g")),
    ].pop();
    // 300 characters on: some read the reason out of the body first, then refuse.
    if (
      opened &&
      !new RegExp(`\\b${m[1]}\\.(ok|status)\\b`).test(src.slice(opened.index, end + 300))
    )
      at.push(end);
  }
  return at;
}

test("the scan sees a body used without a look at the status", () => {
  assert.equal(uncheckedAwait("const r = await fetch(u);\nset(await r.json());").length, 1);
  assert.equal(
    uncheckedAwait("const r = await fetch(u);\nif (!r.ok) throw 1;\nr.json()").length,
    0
  );
  assert.equal(
    uncheckedAwait("const r = await fetch(u); const d = await r.json(); if (!r.ok) throw d").length,
    0
  );
});

test("a proxy does not answer 200 when the backend did not answer", () => {
  const found = sourceFiles(join(ROOT, "app", "api")).filter((file) =>
    /error[^\n]*\{\s*status:\s*200/.test(readFileSync(file, "utf8"))
  );
  assert.deepEqual(
    found.map((f) => relative(ROOT, f)),
    [],
    "a panel reads it as an empty answer: use backendProxy"
  );
});

test("components read /api/** through lib/api.ts (exception: `api-ok: <reason>`)", () => {
  const found: string[] = [];
  for (const file of SCAN.flatMap((d) => sourceFiles(d))) {
    if (file.endsWith(join("ceres", "lib", "api.ts"))) continue;
    const src = readFileSync(file, "utf8");
    const lines = src.split("\n");
    for (const r of RULES) {
      for (const m of src.matchAll(r.re)) {
        const at = src.slice(0, m.index).split("\n").length - 1;
        const line = lines[at];
        if (/^\s*(\/\/|\*)/.test(line)) continue;
        if (line.includes("api-ok:") || (lines[at - 1] ?? "").includes("api-ok:")) continue;
        found.push(`${relative(ROOT, file)}:${at + 1} [${r.id}] → ${r.fix}`);
      }
    }
    for (const index of uncheckedAwait(src)) {
      const at = src.slice(0, index).split("\n").length - 1;
      if (`${lines[at - 1] ?? ""}${lines[at]}`.includes("api-ok:")) continue;
      found.push(`${relative(ROOT, file)}:${at + 1} [unchecked-json] → apiGet(url, signal)`);
    }
  }
  assert.deepEqual(found, [], `\n${found.join("\n")}`);
});
