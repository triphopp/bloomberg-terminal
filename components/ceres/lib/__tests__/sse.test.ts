// node --test components/ceres/lib/__tests__/sse.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { sseJson } from "../sse.ts";

const chunks = (bytes: Uint8Array, size: number) =>
  new ReadableStream<Uint8Array>({
    start(c) {
      for (let i = 0; i < bytes.length; i += size) c.enqueue(bytes.slice(i, i + size));
      c.close();
    },
  });

test("events survive being cut anywhere, Thai included", async () => {
  const sent = [{ token: "กำไรขั้นต้น" }, { token: " 61%" }, { done: true }];
  const text = `: ping\n\n${sent.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("")}data: [DONE]`;
  const bytes = new TextEncoder().encode(text);
  for (const size of [1, 2, 5, 17, bytes.length]) {
    const got: unknown[] = [];
    for await (const e of sseJson(chunks(bytes, size))) got.push(e);
    assert.deepEqual(got, sent, `chunks of ${size}`);
  }
});

test("a reader that stops early cancels the stream", async () => {
  let cancelled = false;
  const body = new ReadableStream<Uint8Array>({
    pull: (c) => c.enqueue(new TextEncoder().encode('data: {"n":1}\n\n')),
    cancel: () => {
      cancelled = true;
    },
  });
  for await (const _ of sseJson(body)) break;
  assert.equal(cancelled, true);
});
