import assert from "node:assert/strict";
import { test } from "node:test";

import { isPerpSymbol, listenPerp } from "../perp-stream.ts";

class FakeSource {
  static opened: FakeSource[] = [];
  url: string;
  closed = false;
  handlers = new Map<string, (e: { data: string }) => void>();
  onerror: (() => void) | null = null;
  constructor(url: string) {
    this.url = url;
    FakeSource.opened.push(this);
  }
  addEventListener(kind: string, fn: (e: { data: string }) => void) {
    this.handlers.set(kind, fn);
  }
  emit(kind: string, data: unknown) {
    this.handlers.get(kind)?.({ data: JSON.stringify(data) });
  }
  close() {
    this.closed = true;
  }
}
// perp-stream reads the global only when a listener is added, so setting it here is in time.
(globalThis as unknown as { EventSource: unknown }).EventSource = FakeSource;

test("isPerpSymbol", () => {
  assert.equal(isPerpSymbol("NVDA.PERP"), true);
  assert.equal(isPerpSymbol("btc.perp"), true);
  assert.equal(isPerpSymbol("NVDA"), false);
  assert.equal(isPerpSymbol("BTC-USD"), false);
  assert.equal(isPerpSymbol(null), false);
});

test("one source per perp, shared; reopened with the book when a listener wants it", () => {
  FakeSource.opened = [];
  const prices: number[] = [];
  const offA = listenPerp("NVDA.PERP", { tick: (t) => prices.push(t.price) });
  const offB = listenPerp("nvda.perp", { tick: (t) => prices.push(t.price * 10) });
  assert.equal(FakeSource.opened.length, 1);
  assert.match(FakeSource.opened[0].url, /book=0&trades=0/);
  FakeSource.opened[0].emit("tick", { price: 2 });
  assert.deepEqual(prices, [2, 20]);

  const books: unknown[] = [];
  const offC = listenPerp("NVDA.PERP", { book: (b) => books.push(b) });
  assert.equal(FakeSource.opened.length, 2);
  assert.equal(FakeSource.opened[0].closed, true);
  assert.match(FakeSource.opened[1].url, /book=1&trades=0/);

  offC();
  assert.equal(FakeSource.opened.length, 3); // back to ticks only
  offA();
  offB();
  assert.equal(FakeSource.opened[2].closed, true); // last listener gone
});
