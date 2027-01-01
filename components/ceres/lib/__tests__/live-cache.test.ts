import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import {
  QueryClient,
  QueryObserver,
  environmentManager,
  focusManager,
} from "@tanstack/react-query";
import { MIN_POLL_MS, restPollInterval, writeLive } from "../live-cache.ts";

// Node counts as a server, where React Query starts no poll timer at all.
environmentManager.setIsServer(() => false);
focusManager.setFocused(true);

// Real timers: node's mock setInterval keeps running after its own callback clears it.
test("a poll still runs, at its own pace, while ticks land faster than it", async () => {
  const client = new QueryClient();
  let fetches = 0;
  const observer = new QueryObserver<{ rest: number; price: number }>(client, {
    queryKey: ["q"],
    queryFn: async () => ({ rest: ++fetches, price: 0 }),
    refetchInterval: restPollInterval(1_000),
  });
  const off = observer.subscribe(() => {});
  for (let i = 1; i <= 11; i++) {
    await new Promise((r) => setTimeout(r, 300));
    writeLive<{ rest: number; price: number }>(client, ["q"], (p) => ({ ...p, price: i }));
  }
  off();
  client.clear();
  // 3.3 s at one poll a second: the first load + 3 (a slow machine may lose one).
  assert.ok(fetches >= 3 && fetches <= 4, `${fetches} fetches`);
});

test("a tick keeps the age of the last REST answer; no change and no data = no write", () => {
  const client = new QueryClient();
  client.setQueryData(["q"], { price: 1 }, { updatedAt: 1234 });
  writeLive<{ price: number }>(client, ["q"], (p) => ({ ...p, price: 2 }));
  assert.deepEqual(client.getQueryData(["q"]), { price: 2 });
  assert.equal(client.getQueryState(["q"])?.dataUpdatedAt, 1234);
  const count = client.getQueryState(["q"])?.dataUpdateCount;
  writeLive<{ price: number }>(client, ["q"], (p) => p);
  assert.equal(client.getQueryState(["q"])?.dataUpdateCount, count);
  writeLive<{ price: number }>(client, ["none"], () => ({ price: 3 }));
  assert.equal(client.getQueryData(["none"]), undefined);
  client.clear();
});

test("poll interval: off stays off, overdue is floored, a failure waits a full interval", () => {
  const at = (dataUpdatedAt: number, errorUpdatedAt = 0) => ({
    state: { dataUpdatedAt, errorUpdatedAt },
  });
  assert.equal(restPollInterval(false)(at(0)), false);
  assert.equal(restPollInterval(60_000)(at(0)), 60_000);
  const long = Date.now() - 3_600_000;
  assert.equal(restPollInterval(60_000)(at(long)), MIN_POLL_MS);
  assert.ok((restPollInterval(60_000)(at(long, Date.now())) as number) > 59_000);
});

test("no file that takes stream ticks writes them with a bare setQueryData", () => {
  const root = join(import.meta.dirname, "../..");
  const bad: string[] = [];
  for (const f of readdirSync(root, { recursive: true, encoding: "utf8" })) {
    if (!/\.tsx?$/.test(f) || f.includes("__tests__")) continue;
    const src = readFileSync(join(root, f), "utf8");
    if (
      /setQueryData[^;]*?\b(patchQuote|patchOvernight|patchRowGroups|patchFxPairs|applyTick\w*)\(/.test(
        src
      )
    )
      bad.push(f);
  }
  assert.deepEqual(bad, []);
});
