/**
 * Polymarket perps live (`NVDA.PERP`) — the browser side of backend
 * `/api/perps/stream/{symbol}` (`perps_stream.py`, one WebSocket to the venue).
 *
 * One EventSource per perp per page, shared by everyone listening to it and closed with
 * the last listener. A listener asks for what it needs (ticks always; the book and the
 * prints only when a DEPTH panel is open), and the source is reopened with the union
 * when that changes. Perps never go through the Yahoo quote stream: `useQuoteStream`
 * hands `.PERP` symbols here, so every consumer of ticks gets them unchanged.
 */

import type { DepthBook } from "./depth-book";
import type { Trade } from "./trade-tape";

export const isPerpSymbol = (symbol: string | null | undefined): symbol is string =>
  !!symbol && /\.PERP$/i.test(symbol.trim());

export interface PerpTick {
  symbol: string;
  price: number;
  mark: number | null;
  index: number | null;
  open_interest: number | null;
  funding_rate: number | null;
  ts: number | null;
}

export interface PerpListener {
  tick?: (t: PerpTick) => void;
  book?: (b: DepthBook) => void;
  trades?: (rows: Trade[]) => void;
  state?: (s: { live: boolean; error: string | null }) => void;
}

interface Channel {
  symbol: string;
  listeners: Set<PerpListener>;
  source: EventSource | null;
  /** What the open source was asked for. */
  opened: { book: boolean; trades: boolean } | null;
  live: boolean;
}

const channels = new Map<string, Channel>();

function wants(ch: Channel) {
  let book = false;
  let trades = false;
  for (const l of ch.listeners) {
    book ||= !!l.book;
    trades ||= !!l.trades;
  }
  return { book, trades };
}

function each<K extends keyof PerpListener>(ch: Channel, kind: K, arg: unknown) {
  for (const l of ch.listeners) {
    const fn = l[kind] as ((a: unknown) => void) | undefined;
    if (fn) fn(arg);
  }
}

function sync(ch: Channel) {
  if (typeof EventSource === "undefined") return;
  if (ch.listeners.size === 0) {
    ch.source?.close();
    ch.source = null;
    ch.opened = null;
    channels.delete(ch.symbol);
    return;
  }
  const w = wants(ch);
  if (ch.source && ch.opened && ch.opened.book === w.book && ch.opened.trades === w.trades) return;
  ch.source?.close();
  const qs = new URLSearchParams({ book: w.book ? "1" : "0", trades: w.trades ? "1" : "0" });
  const src = new EventSource(`/api/perps/stream/${encodeURIComponent(ch.symbol)}?${qs}`);
  ch.source = src;
  ch.opened = w;
  const parse = (e: Event) => {
    try {
      return JSON.parse((e as MessageEvent).data);
    } catch {
      return null;
    }
  };
  src.addEventListener("tick", (e) => {
    const t = parse(e) as PerpTick | null;
    if (t && Number.isFinite(t.price)) each(ch, "tick", t);
  });
  src.addEventListener("book", (e) => {
    const b = parse(e) as DepthBook | null;
    if (b) each(ch, "book", b);
  });
  src.addEventListener("trades", (e) => {
    const rows = parse(e) as Trade[] | null;
    if (rows?.length) each(ch, "trades", rows);
  });
  src.addEventListener("state", (e) => {
    const s = parse(e) as { live: boolean; error: string | null } | null;
    if (!s) return;
    ch.live = s.live;
    each(ch, "state", s);
  });
  src.onerror = () => {
    ch.live = false;
    each(ch, "state", { live: false, error: null }); // EventSource reconnects by itself
  };
}

/** Listen to one perp; returns the unsubscribe. */
export function listenPerp(symbol: string, listener: PerpListener): () => void {
  const sym = symbol.trim().toUpperCase();
  let ch = channels.get(sym);
  if (!ch) {
    ch = { symbol: sym, listeners: new Set(), source: null, opened: null, live: false };
    channels.set(sym, ch);
  }
  const mine = ch;
  mine.listeners.add(listener);
  sync(mine);
  if (mine.live) listener.state?.({ live: true, error: null });
  return () => {
    mine.listeners.delete(listener);
    sync(mine);
  };
}
