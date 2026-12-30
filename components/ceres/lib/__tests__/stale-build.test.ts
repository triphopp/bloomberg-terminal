import assert from "node:assert/strict";
import { test } from "node:test";

import { type ReloadEnv, failedFile, pageFiles, reloadForNewBuild } from "../stale-build.ts";

const OLD = "/_next/static/chunks/202dzld_wn6cu.js";
const HTML =
  '<link href="/_next/static/chunks/a.css"/><script src="/_next/static/chunks/b.js"></script>' +
  '<script>self.__next_f.push([1,"/_next/static/chunks/b.js\\",\\"/_next/static/chunks/c.js\\""])</script>';

function chunkError(file = OLD) {
  const e = new Error(`Failed to load chunk ${file} from module 35595`);
  e.name = "ChunkLoadError";
  return e;
}

/** A server that answers `statuses[i]` on the i-th look; the last one stays. */
function setup(statuses: (number | "down" | "half")[] = [200]) {
  const kept = new Map<string, string>();
  const log = { reloads: 0, looks: 0, before: 0, asked: [] as string[] };
  const env: ReloadEnv = {
    fetch: async (url, init) => {
      if (url === "/") log.looks++;
      else log.asked.push(`${init.method} ${url}`);
      const now = statuses[Math.min(log.looks, statuses.length) - 1];
      if (now === "down") throw new TypeError("Failed to fetch");
      if (url === "/") return new Response(HTML, { status: now === "half" ? 200 : now });
      return new Response(null, { status: now === "half" && url.endsWith("c.js") ? 404 : 200 });
    },
    storage: () => ({
      getItem: (k) => kept.get(k) ?? null,
      setItem: (k, v) => void kept.set(k, v),
    }),
    sleep: async () => {},
    reload: () => void log.reloads++,
  };
  const host = { hold: () => false, before: () => void log.before++ };
  const run = (error: unknown = chunkError(), h = host, signal = new AbortController().signal) =>
    reloadForNewBuild(error, h, signal, env);
  return { env, host, log, run };
}

test("the file that is gone, and the files a page needs", () => {
  assert.equal(failedFile(chunkError()), OLD);
  assert.equal(failedFile("odd"), "odd");
  assert.deepEqual(pageFiles(HTML), [
    "/_next/static/chunks/a.css",
    "/_next/static/chunks/b.js",
    "/_next/static/chunks/c.js",
  ]);
  assert.deepEqual(pageFiles("<p>502</p>"), []);
});

test("a new build is out: reloads once, and never again for the same file", async () => {
  const { log, run } = setup();
  assert.equal(await run(), "reloading");
  assert.deepEqual([log.reloads, log.before, log.asked.length], [1, 1, 3]);
  assert.equal(await run(), "gave-up", "still missing after the reload = a broken build");
  assert.equal(log.reloads, 1);
  assert.equal(await run(chunkError("/_next/static/chunks/next-build.js")), "reloading");
  assert.equal(log.reloads, 2, "the build after that is another file");
});

test("waits while the server is down, building or refusing", async () => {
  const { log, run } = setup(["down", 502, "half", "half", 200]);
  assert.equal(await run(), "reloading");
  assert.deepEqual([log.looks, log.reloads], [5, 1]);
});

test("a server that never comes back ends in the box, not in a reload", async () => {
  const { log, run } = setup(["down"]);
  assert.equal(await run(), "gave-up");
  assert.deepEqual([log.looks, log.reloads], [45, 0]);
});

test("nothing typed is thrown away, also when it was opened during the wait", async () => {
  const { host, log, run } = setup(["down", 200]);
  assert.equal(await run(chunkError(), { ...host, hold: () => true }), "gave-up");
  assert.equal(await run(chunkError(), { ...host, hold: () => log.looks >= 2 }), "gave-up");
  assert.equal(log.reloads, 0);
});

test("the user went to another view meanwhile: the page stays", async () => {
  const { env, log, run } = setup(["down", 200]);
  const gone = new AbortController();
  env.sleep = async () => gone.abort();
  assert.equal(await run(chunkError(), undefined, gone.signal), "cancelled");
  assert.equal(log.reloads, 0);
});

test("no storage = no promise of a single reload = no reload", async () => {
  const { env, log, run } = setup();
  const get = env.storage;
  env.storage = () => {
    throw new DOMException("denied", "SecurityError");
  };
  assert.equal(await run(), "gave-up");
  env.storage = () => ({
    ...get(),
    setItem: () => {
      throw new DOMException("full", "QuotaExceededError");
    },
  });
  assert.equal(await run(), "gave-up");
  assert.equal(log.reloads, 0);
});
