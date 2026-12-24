/**
 * Folds Yahoo stream ticks into open option lots (PORT → OPTIONS).
 *
 * Two different clocks, kept apart on purpose:
 *  - the UNDERLYING ticks within a second or two;
 *  - an OPTION CONTRACT's ticks arrive ~15 minutes after the trade (OPRA's
 *    delay for free data — measured 903–908 s on 2026-11-30, SPY and SNDK).
 * So the spot moves now and the mark moves 15 minutes late. Greeks, IV and
 * the delta columns are NOT recomputed from the mix: a live spot against a
 * 15-minute-old premium would imply a volatility nobody traded. They stay as
 * the backend priced them on its last pull.
 *
 * Money moves by DELTAS against what the backend sent (same reason as
 * live-patch.ts): (new mark − old mark) × qty × multiplier, scaled to USD and
 * the base currency by the payload's own ratios, so entry-date FX on the cost
 * side is never swapped for today's.
 */

export interface OptionTickLike {
  price: number;
  bid?: number;
  ask?: number;
  /** Exchange time of the trade, epoch ms. */
  ts?: number;
}

export interface OptionLotLive {
  underlying: string;
  occ_symbol?: string;
  expiry: string;
  strike: number;
  option_type: "call" | "put";
  quantity: number;
  multiplier: number;
  currency: string;
  expired: boolean;
  spot: number | null;
  mark: number;
  mark_source: string;
  mark_stale: boolean;
  market_value_native: number;
  market_value_usd: number;
  market_value_base: number;
  unrealized_pnl: number;
  unrealized_pnl_usd: number;
  unrealized_pnl_base: number;
  unrealized_pct: number | null;
  unrealized_pct_usd: number | null;
  unrealized_pct_base: number | null;
  cost_basis_native: number;
  cost_basis_usd: number;
  cost_basis_base: number;
}

/** What the stream added to a lot — shown beside the mark. */
export interface OptionLiveInfo {
  /** Trade time of the contract tick that set the mark, epoch ms. */
  markTs: number | null;
  bid: number | null;
  ask: number | null;
  spotLive: boolean;
}

/** Yahoo's contract symbol: the OCC symbol without its padding
 *  ("XYZ   261231C00047370" → "XYZ261231C00047370"). Built from the fields
 *  when the lot has none. */
export function yahooOptionSymbol(lot: {
  underlying: string;
  occ_symbol?: string | null;
  expiry: string;
  strike: number;
  option_type: "call" | "put";
}): string | null {
  const occ = (lot.occ_symbol ?? "").replace(/\s+/g, "").toUpperCase();
  if (/^[A-Z.]{1,6}\d{6}[CP]\d{8}$/.test(occ)) return occ;
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(lot.expiry);
  const root = lot.underlying.trim().toUpperCase();
  if (!m || !root || !(lot.strike > 0)) return null;
  const k = Math.round(lot.strike * 1000);
  if (k >= 1e8) return null;
  return `${root}${m[1].slice(2)}${m[2]}${m[3]}${lot.option_type === "put" ? "P" : "C"}${String(k).padStart(8, "0")}`;
}

/** Last trade, unless it sits outside a two-sided book — then the mid.
 *  Mirrors `value_options` of the book engine (backend/book_core.py). */
export function optionMark(t: OptionTickLike): { mark: number; source: "last" | "mid" } | null {
  const bid = t.bid ?? 0;
  const ask = t.ask ?? 0;
  const twoSided = bid > 0 && ask >= bid;
  const last = t.price > 0 ? t.price : 0;
  if (last > 0 && (!twoSided || (last >= bid && last <= ask)))
    return { mark: last, source: "last" };
  if (twoSided) return { mark: (bid + ask) / 2, source: "mid" };
  return null;
}

const pct = (pnl: number, cost: number) => (cost ? (pnl / Math.abs(cost)) * 100 : null);

/**
 * One lot with the latest ticks applied. Returns the same object when nothing
 * changes, so callers can keep referential equality.
 */
export function applyOptionTicks<T extends OptionLotLive>(
  lot: T,
  spotTick: OptionTickLike | undefined,
  optTick: OptionTickLike | undefined
): { lot: T; info: OptionLiveInfo } {
  const info: OptionLiveInfo = { markTs: null, bid: null, ask: null, spotLive: false };
  let out: T = lot;

  if (spotTick && spotTick.price > 0 && spotTick.price !== lot.spot) {
    out = { ...out, spot: spotTick.price };
    info.spotLive = true;
  } else if (spotTick && spotTick.price > 0) {
    info.spotLive = true;
  }

  // An expired lot is valued at intrinsic; a delayed quote must not move it.
  if (!lot.expired && optTick) {
    const m = optionMark(optTick);
    info.markTs = optTick.ts ?? null;
    info.bid = optTick.bid ?? null;
    info.ask = optTick.ask ?? null;
    if (m && m.mark !== lot.mark) {
      const dNative = (m.mark - lot.mark) * lot.quantity * lot.multiplier;
      const nat = lot.market_value_native;
      // Native → USD / base at the rate the backend used for market value.
      const toUsd = lot.currency === "USD" ? 1 : nat ? lot.market_value_usd / nat : null;
      const toBase = nat ? lot.market_value_base / nat : null;
      if (toUsd !== null && toBase !== null) {
        const dUsd = dNative * toUsd;
        const dBase = dNative * toBase;
        const unrealized_pnl = lot.unrealized_pnl + dNative;
        const unrealized_pnl_usd = lot.unrealized_pnl_usd + dUsd;
        const unrealized_pnl_base = lot.unrealized_pnl_base + dBase;
        out = {
          ...out,
          mark: m.mark,
          mark_source: `stream_${m.source}`,
          mark_stale: false,
          market_value_native: nat + dNative,
          market_value_usd: lot.market_value_usd + dUsd,
          market_value_base: lot.market_value_base + dBase,
          unrealized_pnl,
          unrealized_pnl_usd,
          unrealized_pnl_base,
          unrealized_pct: pct(unrealized_pnl, lot.cost_basis_native),
          unrealized_pct_usd: pct(unrealized_pnl_usd, lot.cost_basis_usd),
          unrealized_pct_base: pct(unrealized_pnl_base, lot.cost_basis_base),
        };
      }
    } else if (m) {
      out = out.mark_source.startsWith("stream_")
        ? out
        : { ...out, mark_source: `stream_${m.source}`, mark_stale: false };
    }
  }
  return { lot: out, info };
}

/** "16m" / "2h" / "3d" — how old a quote is, for the mark cell. */
export function quoteAge(ts: number | null, now: number): string | null {
  if (!ts || ts > now + 60_000) return null;
  const min = Math.max(0, Math.round((now - ts) / 60_000));
  if (min < 60) return `${min}m`;
  if (min < 48 * 60) return `${Math.round(min / 60)}h`;
  return `${Math.round(min / 1440)}d`;
}
