// node --test lib/__tests__/backend-proxy.test.ts
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { backendCatchAll, backendProxy, queryOf, subPath } from "../backend-proxy.ts";

type Call = { url: string; init: RequestInit };
const realFetch = globalThis.fetch;
const realError = console.error;
let calls: Call[] = [];

function backend(answer: () => Response | Promise<Response>) {
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url: String(url), init });
    return answer();
  }) as typeof fetch;
}
const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
const ask = (method = "GET", body?: string, headers?: Record<string, string>) =>
  new Request("http://localhost:9318/api/x?a=1&b=L%26E.BK", { method, body, headers });

beforeEach(() => {
  calls = [];
  console.error = () => {};
});
afterEach(() => {
  globalThis.fetch = realFetch;
  console.error = realError;
});

test("an answer goes through with its status, body and query", async () => {
  backend(() => json({ ok: 1 }));
  const req = ask();
  const res = await backendProxy(req, `/api/x${queryOf(req)}`);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: 1 });
  assert.match(calls[0].url, /\/api\/x\?a=1&b=L%26E\.BK$/);
  assert.equal(calls[0].init.cache, "no-store");
});

test("a refusal keeps its status and detail, and says why as `error` too", async () => {
  backend(() => json({ detail: "strike is missing" }, 422));
  const said = await backendProxy(ask("POST", "{}"), "/api/x", { body: true });
  assert.equal(said.status, 422);
  assert.deepEqual(await said.json(), { detail: "strike is missing", error: "strike is missing" });

  const missing = { code: "wrong_book", detail: { missing: ["price"] } };
  backend(() => json(missing, 409));
  const fields = await (await backendProxy(ask("POST", "{}"), "/api/x")).json();
  assert.deepEqual(fields, { ...missing, error: "Backend 409" });
});

test("a plain-text 500 is a backend error, not an unreachable backend", async () => {
  backend(() => new Response("Internal Server Error", { status: 500 }));
  const res = await backendProxy(ask(), "/api/x");
  assert.equal(res.status, 500);
  assert.equal((await res.json()).error, "Backend error (HTTP 500)");
});

test("a 200 that is not JSON is a 502, a 204 stays empty", async () => {
  backend(() => new Response("<html>", { headers: { "content-type": "text/html" } }));
  assert.equal((await backendProxy(ask(), "/api/x")).status, 502);
  backend(() => new Response(null, { status: 204 }));
  assert.equal((await backendProxy(ask("DELETE"), "/api/x")).status, 204);
});

test("no connection is 503; a rate limit keeps its deadline", async () => {
  backend(() => {
    throw new TypeError("fetch failed");
  });
  const down = await backendProxy(ask(), "/api/x");
  assert.equal(down.status, 503);
  assert.deepEqual(await down.json(), {
    error: "Backend unavailable",
    detail: "Backend unavailable",
  });
  backend(() => json({ detail: "slow down" }, 429, { "retry-after": "7" }));
  assert.equal((await backendProxy(ask(), "/api/x")).headers.get("retry-after"), "7");
});

test("a write that got no answer in time is told it may be saved; a read is not", async () => {
  globalThis.fetch = ((_url: string, init: RequestInit) =>
    new Promise((_ok, fail) => {
      // AbortSignal.timeout does not hold the process open by itself.
      const hold = setTimeout(() => fail(new Error("the timeout never fired")), 2_000);
      init.signal?.addEventListener("abort", () => {
        clearTimeout(hold);
        fail(init.signal?.reason);
      });
    })) as typeof fetch;
  const write = await backendProxy(ask("POST", "{}"), "/api/x", { body: true, timeoutMs: 20 });
  assert.equal(write.status, 504);
  assert.match((await write.json()).error, /may already be saved/);
  const read = await backendProxy(ask(), "/api/x", { timeoutMs: 20 });
  assert.equal(read.status, 504);
  assert.doesNotMatch((await read.json()).error, /saved/);
});

test("a write's body and its correction reason are sent on; an empty one only when asked", async () => {
  backend(() => json({}));
  const reason = { "x-ledger-correction": "typo" };
  await backendProxy(ask("POST", '{"q":1}', reason), "/api/x", { body: true, ledger: true });
  assert.equal(calls[0].init.body, '{"q":1}');
  assert.deepEqual(calls[0].init.headers, {
    "X-Ledger-Correction": "typo",
    "Content-Type": "application/json",
  });
  await backendProxy(ask("POST"), "/api/x", { body: true });
  assert.equal(calls[1].init.body, undefined);
  await backendProxy(ask("POST"), "/api/x", { body: "or-empty" });
  assert.equal(calls[2].init.body, "{}");
});

test("an unchanged polled answer is a 304, an error is never tagged", async () => {
  backend(() => json({ ok: 1 }));
  const first = await backendProxy(ask(), "/api/x", { etag: true });
  const etag = first.headers.get("etag") ?? "";
  const again = ask("GET", undefined, { "if-none-match": etag });
  assert.equal((await backendProxy(again, "/api/x", { etag: true })).status, 304);
  backend(() => json({ detail: "no" }, 500));
  const failed = await backendProxy(ask(), "/api/x", { etag: true });
  assert.equal(failed.headers.get("etag"), null);
});

test("a catch-all encodes each segment and cannot climb out of its base", async () => {
  assert.equal(subPath(undefined), "");
  assert.equal(subPath(["1", "a/b"]), "/1/a%2Fb");
  assert.equal(subPath(["..", "portfolio"]), null);
  backend(() => json({}));
  const handler = backendCatchAll("/api/v2/questions", {
    timeoutMs: (path) => (path[0] === "slow" ? 60_000 : 1_000),
  });
  const at = (path?: string[]) => ({ params: Promise.resolve({ path }) });
  await handler(ask("PATCH", '{"q":1}'), at(["7"]));
  assert.match(calls[0].url, /\/api\/v2\/questions\/7\?a=1/);
  assert.equal(calls[0].init.method, "PATCH");
  assert.equal(calls[0].init.body, '{"q":1}');
  assert.equal((await handler(ask(), at(["..", "x"]))).status, 404);
  assert.equal(calls.length, 1);
});

// ── every route ──────────────────────────────────────────────────────────────
const ROOT = join(import.meta.dirname, "..", "..");
const routes = readdirSync(join(ROOT, "app", "api"), { recursive: true, encoding: "utf8" })
  .filter((f) => /route\.ts$/.test(f))
  .map((f) => ({
    file: f.replaceAll("\\", "/"),
    text: readFileSync(join(ROOT, "app", "api", f), "utf8"),
  }));

test("a route that calls fetch by hand has a timeout (or the page's own signal) and a catch", () => {
  assert.ok(routes.length > 200);
  const bad = routes
    .filter((r) => /\bfetch\(/.test(r.text))
    .filter(
      (r) =>
        !/AbortSignal\.timeout\(|signal: (req|request)\.signal/.test(r.text) ||
        !/\bcatch\b|allSettled/.test(r.text)
    )
    .map((r) => r.file);
  assert.deepEqual(bad, [], "use backendProxy from lib/backend-proxy.ts");
});

// Goes down only: a new pass-through route is `backendProxy(req, path)`.
const BY_HAND_MAX = 73;
test("no new hand-written pass-through route", () => {
  const byHand = routes.filter((r) => /\bfetch\(/.test(r.text)).length;
  assert.ok(
    byHand <= BY_HAND_MAX,
    `${byHand} routes call fetch by hand (allowed ${BY_HAND_MAX}): use backendProxy`
  );
});
