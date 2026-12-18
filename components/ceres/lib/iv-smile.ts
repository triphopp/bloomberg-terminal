import type { ChainOrigin } from "./saved-chain.ts";

/** Current-expiry Yahoo IV quotes. IV is a fraction here, percent in chart rows. */
export interface IvSmileOption {
  contractSymbol?: string;
  strike: number;
  impliedVolatility: number;
  openInterest?: number | null;
  openInterestAvailable?: boolean;
  bid?: number | null;
  ask?: number | null;
}

export interface IvSmileChain extends Partial<ChainOrigin> {
  symbol: string;
  spot: number;
  expiry: string;
  expirations: string[];
  calls: IvSmileOption[];
  puts: IvSmileOption[];
  freshness?: {
    source: string;
    fetched_at?: string;
    delay_minutes?: number;
    is_realtime?: boolean;
  };
}

export interface IvSmilePoint {
  strike: number;
  callIV: number | null;
  putIV: number | null;
  /** IV(ask) − IV(bid) in percentage points; only when IV is solved from the quote. */
  callSpread?: number | null;
  putSpread?: number | null;
}

/**
 * "mid" = IV from the quoted bid/ask mid with the market's model: CRR American (discrete
 * dividends, short rate, residual yield — backend) for stocks/ETFs, Black-76 on the parity
 * forward for European index options. "yahoo" = Yahoo's own figure.
 */
export type IvSource = "mid" | "yahoo";

/** One contract of `GET /api/options/american-iv`; IVs are fractions, null = no readable IV. */
export interface AmericanIvContract {
  side: "call" | "put";
  strike: number;
  contractSymbol?: string | null;
  ivMid: number | null;
  ivBid: number | null;
  ivAsk: number | null;
  eep: number;
}

export interface AmericanIvResponse {
  symbol: string;
  expiry: string;
  model: "crr_american";
  steps: number;
  spot: number;
  timeYears: number;
  rate: { continuous: number; quoted: number | null; source: string | null; asOf: string | null };
  dividends: { date: string; amount: number; estimated: boolean; declared: boolean }[];
  residualYield: number;
  residualPairs: number;
  forward: number;
  discount: number;
  notes: string[];
  contracts: AmericanIvContract[];
  priced: number;
  elapsedMs: number;
}

/** Forward and discount factor read out of the chain itself through put-call parity. */
export interface ParityForward {
  forward: number;
  discount: number;
  pairs: number;
  source: "parity" | "spot";
  /** Why spot was used, or how the parity fit was adjusted. */
  note: string | null;
}

export type SmilePricing =
  | { source: "mid"; forward: number; discount: number; timeYears: number }
  | { source: "crr"; contracts: AmericanIvContract[] };

/** W. J. Cody / West double-precision normal CDF (|error| ~1e-15), enough to invert cheap OTM wings. */
export function normCdf(x: number): number {
  const z = Math.abs(x);
  let c: number;
  if (z > 37) c = 0;
  else {
    const e = Math.exp(-0.5 * z * z);
    if (z < 7.07106781186547) {
      let n = 3.52624965998911e-2 * z + 0.700383064443688;
      n = n * z + 6.37396220353165;
      n = n * z + 33.912866078383;
      n = n * z + 112.079291497871;
      n = n * z + 221.213596169931;
      n = n * z + 220.206867912376;
      let d = 8.83883476483184e-2 * z + 1.75566716318264;
      d = d * z + 16.064177579207;
      d = d * z + 86.7807322029461;
      d = d * z + 296.564248779674;
      d = d * z + 637.333633378831;
      d = d * z + 793.826512519948;
      d = d * z + 440.413735824752;
      c = (e * n) / d;
    } else {
      let d = z + 0.65;
      d = z + 4 / d;
      d = z + 3 / d;
      d = z + 2 / d;
      d = z + 1 / d;
      c = e / d / 2.506628274631;
    }
  }
  return x > 0 ? 1 - c : c;
}

/** Undiscounted Black-76 price. */
export function blackPrice(
  forward: number,
  strike: number,
  timeYears: number,
  sigma: number,
  isCall: boolean
): number {
  const v = sigma * Math.sqrt(timeYears);
  const d1 = (Math.log(forward / strike) + 0.5 * v * v) / v;
  const d2 = d1 - v;
  return isCall
    ? forward * normCdf(d1) - strike * normCdf(d2)
    : strike * normCdf(-d2) - forward * normCdf(-d1);
}

/**
 * Black-76 implied vol (fraction) of an UNDISCOUNTED price; null when the price sits on or
 * outside the no-arbitrage bounds — a mid at intrinsic has no time value to read a vol from.
 */
export function blackIv(
  price: number,
  forward: number,
  strike: number,
  timeYears: number,
  isCall: boolean
): number | null {
  if (!(price > 0 && forward > 0 && strike > 0 && timeYears > 0)) return null;
  const intrinsic = Math.max(isCall ? forward - strike : strike - forward, 0);
  if (price <= intrinsic * (1 + 1e-12) || price >= (isCall ? forward : strike)) return null;
  let lo = 1e-4;
  let hi = 10;
  if (blackPrice(forward, strike, timeYears, lo, isCall) > price) return null;
  if (blackPrice(forward, strike, timeYears, hi, isCall) < price) return null;
  for (let i = 0; i < 100 && hi - lo > 1e-10; i++) {
    const mid = 0.5 * (lo + hi);
    if (blackPrice(forward, strike, timeYears, mid, isCall) < price) lo = mid;
    else hi = mid;
  }
  return 0.5 * (lo + hi);
}

const quoteOf = (option: IvSmileOption) => {
  const { bid, ask } = option;
  return typeof bid === "number" &&
    Number.isFinite(bid) &&
    bid > 0 &&
    typeof ask === "number" &&
    Number.isFinite(ask) &&
    ask >= bid
    ? { bid, ask, mid: (bid + ask) / 2 }
    : null;
};

/**
 * C − P = DF·(F − K): a weighted line through the call/put mid differences of the strikes
 * nearest spot gives DF (−slope) and F (intercept/DF) without assuming a rate or a dividend.
 * US single-stock options are American, so only near-ATM strikes are used (early-exercise
 * premium is smallest there). An implausible DF is clamped to an implied rate of −5%…+15%
 * and F re-read at that DF; fewer than 3 pairs → spot with DF 1, and the note says so.
 */
export function parityForward(
  chain: Pick<IvSmileChain, "calls" | "puts" | "spot">,
  timeYears: number
): ParityForward {
  const spot = chain.spot;
  const fallback = (note: string): ParityForward => ({
    forward: spot,
    discount: 1,
    pairs: 0,
    source: "spot",
    note,
  });
  if (!(Number.isFinite(spot) && spot > 0 && Number.isFinite(timeYears) && timeYears > 0))
    return fallback("No spot or time to expiry.");
  const puts = new Map<number, { mid: number; spread: number }>();
  for (const p of chain.puts) {
    const q = quoteOf(p);
    if (q && Number.isFinite(p.strike)) puts.set(p.strike, { mid: q.mid, spread: q.ask - q.bid });
  }
  const pairs = chain.calls
    .flatMap((c) => {
      const q = quoteOf(c);
      const p = puts.get(c.strike);
      if (!q || !p || Math.abs(c.strike / spot - 1) > 0.1) return [];
      const spread = Math.max(q.ask - q.bid + p.spread, 0.01);
      return [{ k: c.strike, y: q.mid - p.mid, w: 1 / (spread * spread) }];
    })
    .sort((a, b) => Math.abs(a.k - spot) - Math.abs(b.k - spot))
    .slice(0, 10);
  if (pairs.length < 3) return fallback("Fewer than 3 quoted call/put pairs within ±10% of spot.");
  let sw = 0;
  let sk = 0;
  let sy = 0;
  for (const { k, y, w } of pairs) {
    sw += w;
    sk += w * k;
    sy += w * y;
  }
  const kBar = sk / sw;
  const yBar = sy / sw;
  let sxx = 0;
  let sxy = 0;
  for (const { k, y, w } of pairs) {
    sxx += w * (k - kBar) ** 2;
    sxy += w * (k - kBar) * (y - yBar);
  }
  if (!(sxx > 0)) return fallback("Call/put pairs share one strike.");
  const lowDf = Math.exp(-0.15 * timeYears);
  const highDf = Math.exp(0.05 * timeYears);
  const fitted = -sxy / sxx;
  let discount = fitted;
  let note: string | null = null;
  if (!(fitted >= lowDf && fitted <= highDf)) {
    discount = Math.min(highDf, Math.max(lowDf, Number.isFinite(fitted) ? fitted : 1));
    note = `Parity slope gave DF ${Number.isFinite(fitted) ? fitted.toFixed(4) : "—"}; clamped to ${discount.toFixed(4)}.`;
  }
  // At the chosen DF the intercept is re-read through the weighted centre of the pairs.
  const forward = kBar + yBar / discount;
  if (!(forward > 0) || Math.abs(forward / spot - 1) > 0.25)
    return fallback("Parity forward was more than 25% from spot.");
  return { forward, discount, pairs: pairs.length, source: "parity", note };
}

export interface IvSmileOiPoint {
  strike: number;
  callOI: number | null;
  putOI: number | null;
}

/** OI is independent of IV/quote quality. Deduplicate contracts, never expiries. */
export function buildIvSmileOi(
  chain: Pick<IvSmileChain, "calls" | "puts" | "spot">,
  rangePercent = 25
) {
  const rows = new Map<number, IvSmileOiPoint>();
  const stats = {
    call: { known: 0, missing: 0, total: 0 },
    put: { known: 0, missing: 0, total: 0 },
  };
  for (const [side, options] of [
    ["call", chain.calls],
    ["put", chain.puts],
  ] as const) {
    const contracts = new Map<string, IvSmileOption>();
    for (const option of options) {
      if (!Number.isFinite(option.strike) || option.strike <= 0) continue;
      if (
        rangePercent > 0 &&
        Number.isFinite(chain.spot) &&
        chain.spot > 0 &&
        Math.abs(option.strike / chain.spot - 1) > rangePercent / 100 + 1e-10
      )
        continue;
      contracts.set(option.contractSymbol || `${side}:${option.strike}`, option);
    }
    for (const option of contracts.values()) {
      const row = rows.get(option.strike) ?? { strike: option.strike, callOI: null, putOI: null };
      rows.set(option.strike, row);
      const oi = option.openInterest;
      if (
        option.openInterestAvailable === false ||
        typeof oi !== "number" ||
        !Number.isSafeInteger(oi) ||
        oi < 0
      ) {
        stats[side].missing++;
        continue;
      }
      stats[side].known++;
      stats[side].total += oi;
      const key = side === "call" ? "callOI" : "putOI";
      row[key] = (row[key] ?? 0) + oi;
    }
  }
  const callTotal = stats.call.known ? stats.call.total : null;
  const putTotal = stats.put.known ? stats.put.total : null;
  const missing = stats.call.missing + stats.put.missing;
  return {
    points: [...rows.values()].sort((a, b) => a.strike - b.strike),
    callTotal,
    putTotal,
    missing,
    available: stats.call.known + stats.put.known > 0,
    putCallRatio:
      missing === 0 && callTotal != null && callTotal > 0 && putTotal != null
        ? putTotal / callTotal
        : null,
  };
}

export const SMILE_TENOR_MONTHS = [1, 3, 5, 7, 9] as const;
export type SmileSide = "both" | "otm" | "call" | "put";
/** Call / put hues of the smile and the vol surface. */
export const SIDE_COLOR = {
  call: "#4CC9F0", // hex-ok: one definition for both panels
  put: "#FFB347", // hex-ok: one definition for both panels
} as const;
export type SmileFitMode = "observed" | "raw_svi";
export interface SviSample {
  strike: number;
  ivPercent: number;
  /** IV(ask) − IV(bid), percentage points. Present on every point → the fit is spread-weighted. */
  spreadPct?: number;
}
export interface RawSviParameters {
  a: number;
  b: number;
  rho: number;
  m: number;
  sigma: number;
}
export interface RawSviFit {
  status: "ok" | "unavailable";
  reason: string | null;
  parameters: RawSviParameters | null;
  rmseIvPct: number | null;
  usedPoints: number;
  minStrike: number | null;
  maxStrike: number | null;
  referencePrice: number;
  timeYears: number;
  /** True when residuals were scaled by each quote's bid→ask IV width. */
  weighted?: boolean;
}
export interface SviFitResponse {
  model: "raw_svi";
  coordinate: "log(K/S)" | "log(K/F)";
  weighted?: Partial<Record<"call" | "put" | "otm", boolean>>;
  objective: "soft_l1_total_variance";
  series: Partial<Record<"call" | "put" | "otm", RawSviFit>>;
}
export interface SmileTenor {
  months: number[];
  expiry: string | null;
  days: number | null;
}

/** Add calendar months, clamping month-end rather than overflowing into March. */
export function smileTenorDate(
  months: number,
  today = new Date().toISOString().slice(0, 10)
): string {
  const start = new Date(`${today}T00:00:00Z`);
  const target = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + months, 1));
  const last = new Date(
    Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0)
  ).getUTCDate();
  target.setUTCDate(Math.min(start.getUTCDate(), last));
  return target.toISOString().slice(0, 10);
}

/** Nearest actual expiry within45 days; shared expiries are fetched/drawn once. */
export function selectSmileTenors(
  expirations: string[],
  months: number[],
  today?: string
): SmileTenor[] {
  const available = expirations.filter((e) => expiryDays(e, today) >= 7).sort();
  const result: SmileTenor[] = [];
  for (const month of [...new Set(months)].sort((a, b) => a - b)) {
    const target = smileTenorDate(month, today);
    const nearest = [...available].sort(
      (a, b) =>
        Math.abs(expiryDays(a, target)) - Math.abs(expiryDays(b, target)) || a.localeCompare(b)
    )[0];
    const expiry = nearest && Math.abs(expiryDays(nearest, target)) <= 45 ? nearest : null;
    const same = expiry ? result.find((item) => item.expiry === expiry) : undefined;
    if (same) same.months.push(month);
    else result.push({ months: [month], expiry, days: expiry ? expiryDays(expiry, today) : null });
  }
  return result;
}

/** `reference` splits OTM puts from OTM calls: the parity forward when known, else spot. */
export function smileSamples(points: IvSmilePoint[], side: SmileSide, reference: number) {
  const names: ("call" | "put" | "otm")[] = side === "both" ? ["call", "put"] : [side];
  return names.map((name) => ({
    name,
    points: points.flatMap((point): SviSample[] => {
      const useCall = name === "otm" ? point.strike >= reference : name === "call";
      if (name === "otm" && !(reference > 0)) return [];
      const value = useCall ? point.callIV : point.putIV;
      if (value == null) return [];
      const spread = useCall ? point.callSpread : point.putSpread;
      return [
        spread != null && Number.isFinite(spread)
          ? { strike: point.strike, ivPercent: value, spreadPct: spread }
          : { strike: point.strike, ivPercent: value },
      ];
    }),
  }));
}

/** Evaluate server-calibrated total variance, only inside its observed strike span. */
export function sviIvAtStrike(strike: number, fit: RawSviFit): number | null {
  if (
    fit.status !== "ok" ||
    !fit.parameters ||
    fit.timeYears <= 0 ||
    fit.referencePrice <= 0 ||
    fit.minStrike == null ||
    fit.maxStrike == null ||
    strike < fit.minStrike ||
    strike > fit.maxStrike
  )
    return null;
  const { a, b, rho, m, sigma } = fit.parameters;
  const x = Math.log(strike / fit.referencePrice) - m;
  const w = a + b * (rho * x + Math.hypot(x, sigma));
  return Number.isFinite(w) && w > 0 ? 100 * Math.sqrt(w / fit.timeYears) : null;
}

/** Shared numeric K grid makes multi-expiry tooltip values refer to the SAME strike. */
export function smilePlotRows(
  series: { id: string; points: SviSample[]; fit?: RawSviFit }[],
  fitted: boolean,
  oiPoints: IvSmileOiPoint[] = []
) {
  const strikes = new Set(series.flatMap((s) => s.points.map((p) => p.strike)));
  for (const point of oiPoints) {
    if (point.callOI != null || point.putOI != null) strikes.add(point.strike);
  }
  const sorted = [...strikes].sort((a, b) => a - b);
  if (fitted && sorted.length > 1) {
    const lo = sorted[0];
    const hi = sorted[sorted.length - 1];
    for (let i = 0; i <= 180; i++) strikes.add(lo + ((hi - lo) * i) / 180);
  }
  const observed = series.map((s) => new Map(s.points.map((p) => [p.strike, p.ivPercent])));
  const oi = new Map(oiPoints.map((p) => [p.strike, p]));
  return [...strikes]
    .sort((a, b) => a - b)
    .map((strike) => {
      const row: Record<string, number | null> = { strike };
      row.callOI = oi.get(strike)?.callOI ?? null;
      row.putOI = oi.get(strike)?.putOI ?? null;
      series.forEach((s, i) => {
        row[`${s.id}_observed`] = observed[i].get(strike) ?? null;
        row[`${s.id}_fit`] = fitted && s.fit ? sviIvAtStrike(strike, s.fit) : null;
      });
      return row;
    });
}

export function expiryDays(expiry: string, today = new Date().toISOString().slice(0, 10)): number {
  return Math.round(
    (Date.parse(`${expiry}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000
  );
}

/** One maturity per smile; prefer >=7 DTE nearest 30, then nearest unexpired. */
export function chooseSmileExpiry(expirations: string[], today?: string): string | undefined {
  const available = expirations
    .map((expiry) => ({ expiry, days: expiryDays(expiry, today) }))
    .filter(({ days }) => Number.isFinite(days) && days >= 0)
    .sort((a, b) => a.days - b.days);
  const candidates = available.filter(({ days }) => days >= 7);
  return (candidates.length ? candidates : available).sort(
    (a, b) => Math.abs(a.days - 30) - Math.abs(b.days - 30) || a.days - b.days
  )[0]?.expiry;
}

/**
 * Union of strikes preserves put-only quotes and explicit gaps in either side.
 * With `pricing.source === "mid"` the IV is solved here from the quoted mid (Black-76 on the
 * parity forward) and each point carries its bid→ask IV width; unquoted contracts are dropped
 * because there is no price to solve. Otherwise Yahoo's own IV is used as before.
 */
export function buildIvSmile(
  chain: Pick<IvSmileChain, "calls" | "puts" | "spot">,
  rangePercent = 25,
  quotedOnly = true,
  pricing?: SmilePricing
) {
  const solve =
    pricing?.source === "mid" &&
    pricing.forward > 0 &&
    pricing.discount > 0 &&
    pricing.timeYears > 0
      ? pricing
      : null;
  const tree =
    pricing?.source === "crr"
      ? new Map(pricing.contracts.map((c) => [`${c.side}:${c.strike}`, c]))
      : null;
  const rows = new Map<number, IvSmilePoint>();
  let excluded = 0;
  for (const [side, options] of [
    ["callIV", chain.calls],
    ["putIV", chain.puts],
  ] as const) {
    const isCall = side === "callIV";
    for (const option of options) {
      const { strike, impliedVolatility: iv } = option;
      if (!Number.isFinite(strike) || strike <= 0) continue;
      if (
        rangePercent > 0 &&
        chain.spot > 0 &&
        Number.isFinite(chain.spot) &&
        Math.abs(strike / chain.spot - 1) > rangePercent / 100 + 1e-10
      )
        continue;
      const row = rows.get(strike) ?? { strike, callIV: null, putIV: null };
      rows.set(strike, row);
      const quote = quoteOf(option);
      if (tree) {
        const priced = tree.get(`${isCall ? "call" : "put"}:${strike}`);
        if (!priced || priced.ivMid == null || !Number.isFinite(priced.ivMid)) {
          excluded++;
          continue;
        }
        const ivBid = priced.ivBid ?? 0;
        row[side] = priced.ivMid * 100;
        const spread = priced.ivAsk != null ? priced.ivAsk - ivBid : 2 * (priced.ivMid - ivBid);
        row[isCall ? "callSpread" : "putSpread"] = Math.max(spread, 0) * 100;
        continue;
      }
      if (solve) {
        const { forward, discount, timeYears } = solve;
        const solved = quote
          ? blackIv(quote.mid / discount, forward, strike, timeYears, isCall)
          : null;
        if (!quote || solved == null) {
          excluded++;
          continue;
        }
        const ivBid = blackIv(quote.bid / discount, forward, strike, timeYears, isCall) ?? 0;
        const ivAsk = blackIv(quote.ask / discount, forward, strike, timeYears, isCall);
        row[side] = solved * 100;
        // An ask beyond the bound has no IV: the width is unknown, call it at least 2× the half to mid.
        const spread = ivAsk != null ? ivAsk - ivBid : 2 * (solved - ivBid);
        row[isCall ? "callSpread" : "putSpread"] = Math.max(spread, 0) * 100;
        continue;
      }
      // The backend rounds Yahoo's 1e-5 IV floor to zero. Never plot it as 0%.
      if (!Number.isFinite(iv) || iv <= 0.0001 || (quotedOnly && !quote)) {
        excluded++;
        continue;
      }
      row[side] = iv * 100;
    }
  }
  const points = [...rows.values()].sort((a, b) => a.strike - b.strike);
  const callCount = points.filter((p) => p.callIV != null).length;
  const putCount = points.filter((p) => p.putIV != null).length;
  const strikeCount = points.filter((p) => p.callIV != null || p.putIV != null).length;
  return {
    points,
    callCount,
    putCount,
    strikeCount,
    excluded,
    sufficient: strikeCount >= 3,
    model: (tree ? "crr" : solve ? "b76" : "yahoo") as "crr" | "b76" | "yahoo",
  };
}

/** Zero-carry delta; pass the parity forward as `spot` and it is the Black-76 forward delta. */
function normalCdf(value: number): number {
  const x = Math.abs(value);
  const t = 1 / (1 + 0.2316419 * x);
  const tail =
    (Math.exp(-0.5 * x * x) / Math.sqrt(2 * Math.PI)) *
    t *
    (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  return value >= 0 ? 1 - tail : tail;
}

function ivAt25Delta(
  points: IvSmilePoint[],
  side: "call" | "put",
  spot: number,
  timeYears: number
): number | null {
  const key = side === "call" ? "callIV" : "putIV";
  const samples = points.flatMap((point) => {
    const iv = point[key];
    if (
      iv == null ||
      !Number.isFinite(iv) ||
      iv <= 0 ||
      (side === "call" ? point.strike <= spot : point.strike >= spot)
    )
      return [];
    const sigma = iv / 100;
    const d1 =
      (Math.log(spot / point.strike) + 0.5 * sigma * sigma * timeYears) /
      (sigma * Math.sqrt(timeYears));
    const delta = side === "call" ? normalCdf(d1) : normalCdf(-d1);
    return [{ strike: point.strike, iv, delta }];
  });
  const target = 0.25;
  const exact = samples.find((sample) => Math.abs(sample.delta - target) < 1e-6);
  if (exact) return exact.iv;
  let nearest: { iv: number; distance: number } | null = null;
  for (let i = 1; i < samples.length; i++) {
    const left = samples[i - 1];
    const right = samples[i];
    if ((left.delta - target) * (right.delta - target) > 0 || left.delta === right.delta) continue;
    const fraction = (target - left.delta) / (right.delta - left.delta);
    const distance = Math.abs(left.delta - target) + Math.abs(right.delta - target);
    if (!nearest || distance < nearest.distance)
      nearest = { iv: left.iv + fraction * (right.iv - left.iv), distance };
  }
  return nearest?.iv ?? null;
}

/** Observed 25-delta risk reversal and butterfly, in IV percentage points. */
export function smileWingMetrics(points: IvSmilePoint[], spot: number, timeYears: number) {
  const unavailable = { call25: null, put25: null, atm: null, skew: null, curvature: null };
  if (!Number.isFinite(spot) || spot <= 0 || !Number.isFinite(timeYears) || timeYears <= 0)
    return unavailable;
  const call25 = ivAt25Delta(points, "call", spot, timeYears);
  const put25 = ivAt25Delta(points, "put", spot, timeYears);
  const atStrike = points.find((point) => point.strike === spot);
  let atm: number | null = null;
  if (atStrike?.callIV != null && atStrike.putIV != null) {
    atm = (atStrike.callIV + atStrike.putIV) / 2;
  } else {
    const put = points.filter((point) => point.strike < spot && point.putIV != null).at(-1);
    const call = points.find((point) => point.strike > spot && point.callIV != null);
    if (put?.putIV != null && call?.callIV != null)
      atm =
        put.putIV + ((spot - put.strike) / (call.strike - put.strike)) * (call.callIV - put.putIV);
  }
  return {
    call25,
    put25,
    atm,
    skew: call25 != null && put25 != null ? call25 - put25 : null,
    curvature: call25 != null && put25 != null && atm != null ? (call25 + put25) / 2 - atm : null,
  };
}

/**
 * Moneyness bands of a smile, from the call's side. A strike is placed by its
 * standardised log-moneyness z = ln(K/F) / (σ_ATM·√T) — how many expected moves
 * (one standard deviation to expiry) it sits from the forward:
 *   |z| ≤ 0.25 ATM (call Δ ≈ 0.40–0.60) · 0.25–1 ITM / OTM · > 1 DEEP (call Δ beyond ≈ 0.84 / 0.16).
 * Scaled by the expiry's own ATM IV and time, so a weekly and a one-year smile
 * read alike. A put is the mirror: a call's ITM side is the put's OTM side.
 */
export type MoneynessZone = "deep_itm" | "itm" | "atm" | "otm" | "deep_otm";
export const MONEYNESS_ATM_Z = 0.25;
export const MONEYNESS_DEEP_Z = 1;
const ZONE_ORDER: readonly MoneynessZone[] = ["deep_itm", "itm", "atm", "otm", "deep_otm"];
const PUT_MIRROR: Record<MoneynessZone, MoneynessZone> = {
  deep_itm: "deep_otm",
  itm: "otm",
  atm: "atm",
  otm: "itm",
  deep_otm: "deep_itm",
};
export const MONEYNESS_LABEL: Record<MoneynessZone, string> = {
  deep_itm: "DEEP ITM",
  itm: "ITM",
  atm: "ATM",
  otm: "OTM",
  deep_otm: "DEEP OTM",
};

export const putZone = (callZone: MoneynessZone): MoneynessZone => PUT_MIRROR[callZone];

/** σ√T in log units, or null when the inputs cannot place a strike. */
function zoneScale(forward: number, atmIvPct: number | null, timeYears: number): number | null {
  if (!(forward > 0) || atmIvPct == null || !(atmIvPct > 0) || !(timeYears > 0)) return null;
  const s = (atmIvPct / 100) * Math.sqrt(timeYears);
  return Number.isFinite(s) && s > 0 ? s : null;
}

/** Standardised log-moneyness of one strike, or null. */
export function moneynessZ(
  strike: number,
  forward: number,
  atmIvPct: number | null,
  timeYears: number
): number | null {
  const s = zoneScale(forward, atmIvPct, timeYears);
  if (s == null || !(strike > 0)) return null;
  return Math.log(strike / forward) / s;
}

/** The call-side zone of a standardised moneyness (higher strike = further OTM for a call). */
export function zoneOfZ(z: number): MoneynessZone {
  if (z < -MONEYNESS_DEEP_Z) return "deep_itm";
  if (z < -MONEYNESS_ATM_Z) return "itm";
  if (z <= MONEYNESS_ATM_Z) return "atm";
  if (z <= MONEYNESS_DEEP_Z) return "otm";
  return "deep_otm";
}

/**
 * The bands that fall inside the strike range [kMin, kMax], clipped to it, left
 * to right (call DEEP ITM first). Empty when ATM IV or time is missing.
 */
export function moneynessZones(
  forward: number,
  atmIvPct: number | null,
  timeYears: number,
  kMin: number,
  kMax: number
): { zone: MoneynessZone; x1: number; x2: number }[] {
  const s = zoneScale(forward, atmIvPct, timeYears);
  if (s == null || !(kMax > kMin)) return [];
  const at = (z: number) => forward * Math.exp(z * s);
  const edges = [
    Number.NEGATIVE_INFINITY,
    at(-MONEYNESS_DEEP_Z),
    at(-MONEYNESS_ATM_Z),
    at(MONEYNESS_ATM_Z),
    at(MONEYNESS_DEEP_Z),
    Number.POSITIVE_INFINITY,
  ];
  const out: { zone: MoneynessZone; x1: number; x2: number }[] = [];
  ZONE_ORDER.forEach((zone, i) => {
    const x1 = Math.max(kMin, edges[i]);
    const x2 = Math.min(kMax, edges[i + 1]);
    if (x2 > x1) out.push({ zone, x1, x2 });
  });
  return out;
}
