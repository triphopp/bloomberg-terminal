/** Shared browser transport. Query cache owns freshness; this layer owns I/O. */
export class MarketDataError extends Error {
  status: number;
  retryAfter: number;
  constructor(message: string, status = 502, retryAfter = 5) {
    super(message);
    this.name = "MarketDataError";
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

export function retryAfterSeconds(value: string | null, now = Date.now()) {
  if (!value) return 5;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(1, seconds);
  const date = Date.parse(value);
  return Number.isFinite(date) ? Math.max(1, (date - now) / 1000) : 5;
}

export async function marketJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal });
  const data = await res.json().catch(() => ({}));
  if (!res.ok)
    throw new MarketDataError(
      typeof data.detail === "string" ? data.detail : data.error || `HTTP ${res.status}`,
      res.status,
      retryAfterSeconds(res.headers.get("Retry-After"))
    );
  return data;
}

export const marketRetry = (count: number, error: Error) =>
  count < 3 && (!(error instanceof MarketDataError) || error.status === 429 || error.status >= 500);
export const marketRetryDelay = (_count: number, error: Error) =>
  (error instanceof MarketDataError ? error.retryAfter : 5) * 1000 + Math.random() * 500;

const aborted = () => new DOMException("Request cancelled", "AbortError");

/** All batch kinds share this budget, including queued, cancellable optional work. */
export class RequestQueue {
  private active = 0;
  private jobs: Array<{ start: () => void; priority: number }> = [];
  private limit: number;
  private scheduled = false;
  private urgentStreak = 0;
  constructor(limit = 3) {
    this.limit = limit;
  }
  run<T>(job: () => Promise<T>, signal: AbortSignal, priority = 1): Promise<T> {
    return new Promise((resolve, reject) => {
      const cancel = () => {
        const index = this.jobs.indexOf(queued);
        if (index >= 0) this.jobs.splice(index, 1);
        reject(aborted());
      };
      const start = () => {
        signal.removeEventListener("abort", cancel);
        if (signal.aborted) {
          reject(aborted());
          return;
        }
        this.active++;
        job()
          .then(resolve, reject)
          .finally(() => {
            this.active--;
            this.schedule();
          });
      };
      const queued = { start, priority };
      if (signal.aborted) {
        reject(aborted());
        return;
      }
      signal.addEventListener("abort", cancel, { once: true });
      this.jobs.push(queued);
      this.schedule();
    });
  }
  private schedule() {
    if (this.scheduled) return;
    this.scheduled = true;
    // Let all resource batchers enqueue this render before choosing priorities.
    setTimeout(() => {
      this.scheduled = false;
      this.drain();
    }, 0);
  }
  private drain() {
    while (this.active < this.limit && this.jobs.length) {
      let index = this.urgentStreak >= 3 ? this.jobs.findIndex((job) => job.priority > 0) : -1;
      if (index < 0) {
        index = 0;
        for (let i = 1; i < this.jobs.length; i++) {
          if (this.jobs[i].priority < this.jobs[index].priority) index = i;
        }
      }
      const next = this.jobs.splice(index, 1)[0];
      this.urgentStreak = next.priority === 0 ? this.urgentStreak + 1 : 0;
      next.start();
    }
  }
}

interface ItemStatus {
  status: "ready" | "pending" | "error";
  error?: string;
  httpStatus?: number;
  retryAfter?: number;
}
interface BatchPayload {
  statuses?: Record<string, ItemStatus>;
  [field: string]: unknown;
}
interface Reader<T> {
  resolve: (value: T) => void;
  reject: (error: Error) => void;
  cleanup: () => void;
}
interface Entry<T> {
  symbol: string;
  readers: Set<Reader<T>>;
  started: boolean;
  cancelBatch?: () => void;
}

const queue = new RequestQueue(3);

/**
 * Lane for slow-moving per-symbol data — the daily signal scan, Polymarket
 * summaries. On the shared lane the watchlist's signals waited for every quote
 * batch to finish (0.03–0.24 s of work, 0.6–1.1 s of waiting, 2026-10-21) and a
 * 1.4–4 s Polymarket search held a slot quotes needed. Two slots: with the
 * shared three and the quote stream that is the browser's six per host.
 */
export const slowDataQueue = new RequestQueue(2);

export class SymbolBatcher<T> {
  private entries = new Map<string, Entry<T>>();
  private timer: ReturnType<typeof setTimeout> | undefined;
  private endpoint: string;
  private field: string;
  private size: number;
  private missing: T | undefined;
  private requestQueue: RequestQueue;
  constructor(endpoint: string, field: string, size = 20, missing?: T, requestQueue = queue) {
    this.endpoint = endpoint;
    this.field = field;
    this.size = size;
    this.missing = missing;
    this.requestQueue = requestQueue;
  }
  request(rawSymbol: string, signal?: AbortSignal): Promise<T> {
    const symbol = rawSymbol.trim().toUpperCase();
    if (signal?.aborted) return Promise.reject(aborted());
    let entry = this.entries.get(symbol);
    if (!entry) {
      entry = { symbol, readers: new Set(), started: false };
      this.entries.set(symbol, entry);
    }
    const current = entry;
    const result = new Promise<T>((resolve, reject) => {
      const cancel = () => {
        current.readers.delete(reader);
        reader.cleanup();
        reject(aborted());
        if (!current.readers.size) {
          // Only detach this generation. A later observer can enqueue fresh work.
          if (this.entries.get(symbol) === current) this.entries.delete(symbol);
          current.cancelBatch?.();
        }
      };
      const reader: Reader<T> = {
        resolve,
        reject,
        cleanup: () => signal?.removeEventListener("abort", cancel),
      };
      current.readers.add(reader);
      signal?.addEventListener("abort", cancel, { once: true });
    });
    if (!this.timer)
      this.timer = setTimeout(() => {
        this.timer = undefined;
        this.flush();
      }, 0);
    return result;
  }
  private flush() {
    const waiting = [...this.entries.values()].filter((e) => !e.started && e.readers.size);
    for (let i = 0; i < waiting.length; i += this.size) {
      const batch = waiting.slice(i, i + this.size);
      const controller = new AbortController();
      const cancelBatch = () => {
        if (batch.every((e) => !e.readers.size)) controller.abort();
      };
      for (const entry of batch) {
        entry.started = true;
        entry.cancelBatch = cancelBatch;
      }
      const sep = this.endpoint.includes("?") ? "&" : "?";
      const url = `${this.endpoint}${sep}symbols=${encodeURIComponent(batch.map((e) => e.symbol).join(","))}`;
      void this.requestQueue
        .run(
          () => marketJson<BatchPayload>(url, controller.signal),
          controller.signal,
          this.field === "quotes" ? 0 : 1
        )
        .then(
          (payload) => {
            const values = (payload[this.field] ?? {}) as Record<string, T>;
            for (const entry of batch) {
              const status = payload.statuses?.[entry.symbol];
              if (status && status.status !== "ready") {
                this.finish(
                  entry,
                  undefined,
                  new MarketDataError(
                    status.error || "Still loading",
                    status.httpStatus ?? 503,
                    status.retryAfter ?? 2
                  )
                );
              } else {
                const value = Object.hasOwn(values, entry.symbol)
                  ? values[entry.symbol]
                  : this.missing;
                this.finish(
                  entry,
                  value,
                  value === undefined
                    ? new MarketDataError("Missing symbol in response")
                    : undefined
                );
              }
            }
          },
          (error: Error) => {
            for (const entry of batch) this.finish(entry, undefined, error);
          }
        );
    }
  }
  private finish(entry: Entry<T>, value?: T, error?: Error) {
    if (this.entries.get(entry.symbol) === entry) this.entries.delete(entry.symbol);
    for (const reader of entry.readers) {
      reader.cleanup();
      if (error) reader.reject(error);
      else reader.resolve(value as T);
    }
    entry.readers.clear();
  }
}

// Field-compatible with the existing stock quote response; full payload is retained.
export interface StockQuote {
  regularMarketPrice: number;
  regularMarketChangePercent: number;
  regularMarketChange: number;
  shortName?: string;
  longName?: string;
  regularMarketVolume?: number;
  averageDailyVolume3Month?: number;
  regularMarketOpen?: number;
  regularMarketPreviousClose?: number;
  marketState?: string | null;
  preMarketPrice?: number | null;
  preMarketChange?: number | null;
  preMarketChangePercent?: number | null;
  postMarketPrice?: number | null;
  postMarketChange?: number | null;
  postMarketChangePercent?: number | null;
  /** 20:00–04:00 ET print when a source has one (backend overnight_quotes.py), else null */
  overnightPrice?: number | null;
  overnightChange?: number | null;
  overnightChangePercent?: number | null;
  overnightTime?: number | null;
  overnightSource?: string | null;
  quoteDate?: string | null;
  isCurrentSession?: boolean | null;
  fetchedAt?: string;
  source?: string;
  // biome-ignore lint/suspicious/noExplicitAny: legacy stock panels consume additional fields from the full provider payload
  [key: string]: any;
}
export const quoteBatcher = new SymbolBatcher<StockQuote>("/api/watchlist/quotes", "quotes");
/** Price/session fields only (backend `LITE_QUOTE_KEYS`): what a poll needs. */
export const quoteLiteBatcher = new SymbolBatcher<StockQuote>(
  "/api/watchlist/quotes?fields=price",
  "quotes"
);

/** How long names/fundamentals from a full quote are reused under lite polls. */
export const QUOTE_FUNDAMENTALS_MS = 30 * 60_000;
const FULL_QUOTES_MAX = 2_000;
const fullQuotes = new Map<string, { data: StockQuote; at: number }>();

/**
 * One quote refresh: the full payload when this symbol's fundamentals are
 * older than `QUOTE_FUNDAMENTALS_MS` (or never loaded), otherwise the lite one
 * merged over the last full payload. Lite carries every session key — nulls
 * included — so nothing time-sensitive survives from the older full quote.
 * Callers and cache keys are unchanged; polls just get lighter.
 */
export async function fetchQuote(rawSymbol: string, signal?: AbortSignal): Promise<StockQuote> {
  const symbol = rawSymbol.trim().toUpperCase();
  const full = fullQuotes.get(symbol);
  if (full && Date.now() - full.at < QUOTE_FUNDAMENTALS_MS) {
    const lite = await quoteLiteBatcher.request(symbol, signal);
    return { ...full.data, ...lite };
  }
  const data = await quoteBatcher.request(symbol, signal);
  rememberFull(symbol, data);
  return data;
}

function rememberFull(symbol: string, data: StockQuote) {
  fullQuotes.delete(symbol); // re-insert: Map order = age, oldest evicted first
  fullQuotes.set(symbol, { data, at: Date.now() });
  if (fullQuotes.size > FULL_QUOTES_MAX) {
    const oldest = fullQuotes.keys().next().value;
    if (oldest !== undefined) fullQuotes.delete(oldest);
  }
}

/** Full quotes fetched behind a first paint — the slow lane, never ahead of a price. */
const quoteBehindBatcher = new SymbolBatcher<StockQuote>(
  "/api/watchlist/quotes",
  "quotes",
  20,
  undefined,
  slowDataQueue
);
const fullBehind = new Map<string, Promise<void>>();

/**
 * WATCHLIST's quote fetch: price first, fundamentals behind it.
 *
 * A full quote for a symbol the backend has not seen lately costs a
 * quoteSummary call per symbol (cold after a restart: 3.8–4.7 s for 34
 * symbols, 2026-10-21); the lite one is a single batched v7 request. With no
 * full payload in hand this resolves with lite merged over `prev` (the cached
 * or stored row, so names stay), then fetches the full payload on the slow lane
 * and hands it to `onFull`. Once it is in, this is plain `fetchQuote`.
 */
export async function fetchQuoteFirstPaint(
  rawSymbol: string,
  signal: AbortSignal | undefined,
  prev: StockQuote | undefined,
  onFull: (data: StockQuote) => void
): Promise<StockQuote> {
  const symbol = rawSymbol.trim().toUpperCase();
  const full = fullQuotes.get(symbol);
  if (full && Date.now() - full.at < QUOTE_FUNDAMENTALS_MS) return fetchQuote(symbol, signal);
  const lite = await quoteLiteBatcher.request(symbol, signal);
  if (!fullBehind.has(symbol)) {
    const job = quoteBehindBatcher
      .request(symbol)
      .then((data) => {
        rememberFull(symbol, data);
        onFull(data);
      })
      .catch(() => {
        /* the next poll asks again: fullQuotes is still empty for it */
      })
      .finally(() => fullBehind.delete(symbol));
    fullBehind.set(symbol, job);
  }
  return { ...(prev ?? {}), ...lite } as StockQuote;
}
export const sparklineBatcher = new SymbolBatcher<number[]>(
  "/api/watchlist/sparklines",
  "sparklines"
);
export const quoteQueryOptions = (symbol: string) => ({
  queryKey: ["stock", "quote", symbol.trim().toUpperCase()],
  queryFn: ({ signal }: { signal: AbortSignal }) => fetchQuote(symbol, signal),
  staleTime: 55_000,
  gcTime: 30 * 60_000,
  retry: marketRetry,
  retryDelay: marketRetryDelay,
});
