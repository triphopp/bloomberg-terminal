import assert from "node:assert/strict";
import test from "node:test";
import { MAX_QUEUE, NO_QUEUE, advanceQueue, startQueue } from "../slip-queue.ts";

test("several slips: the first is read, the rest wait in order", () => {
  const { first, queue, dropped } = startQueue(["a", "b", "c"]);
  assert.equal(first, "a");
  assert.deepEqual(queue, { waiting: ["b", "c"], at: 1, total: 3 });
  assert.equal(dropped, 0);
});

test("each save brings the next slip until the queue is done", () => {
  let q = startQueue(["a", "b", "c"]).queue;
  const seen: (string | null)[] = [];
  for (let i = 0; i < 3; i++) {
    const step = advanceQueue(q);
    seen.push(step.next);
    q = step.queue;
  }
  assert.deepEqual(seen, ["b", "c", null]);
  assert.deepEqual(q, NO_QUEUE);
});

test("the place shown counts the slip on screen", () => {
  const { queue } = startQueue(["a", "b", "c"]);
  assert.equal(advanceQueue(queue).queue.at, 2);
  assert.equal(advanceQueue(queue).queue.total, 3);
});

test("one slip or none is no queue", () => {
  assert.deepEqual(startQueue(["a"]), { first: "a", queue: NO_QUEUE, dropped: 0 });
  assert.deepEqual(startQueue([]), { first: null, queue: NO_QUEUE, dropped: 0 });
  assert.deepEqual(advanceQueue(NO_QUEUE), { next: null, queue: NO_QUEUE });
});

test("a long gallery selection is cut and says how many were left out", () => {
  const items = Array.from({ length: MAX_QUEUE + 3 }, (_, i) => i);
  const { queue, dropped } = startQueue(items);
  assert.equal(queue.total, MAX_QUEUE);
  assert.equal(queue.waiting.length, MAX_QUEUE - 1);
  assert.equal(dropped, 3);
});
