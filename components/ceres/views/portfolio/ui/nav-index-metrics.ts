import { noNavNote, yearSpan } from "../year-view.ts";

/** Ranges of the INDEX chart. Days are counted back from the last point, not
 *  today (a book last opened a week ago still shows a full month); YTD starts
 *  on 1 January of the last point's year; ALL is what the endpoint returned. */
export const INDEX_RANGES = [
  ["1M", 31],
  ["3M", 92],
  ["6M", 183],
  ["YTD", -1],
  ["ALL", 0],
] as const;
export type IndexRange = (typeof INDEX_RANGES)[number][0];

/** What GROWTH, VALUE and INDEX ask for: every stored day. `days` counts rows, one
 *  a day, and the routes stop at 365 by themselves, so a request without it drops
 *  the book's first days once it is a year old. ~100 years of rows = no cap. */
export function navHistoryQuery(q: {
  accountId: string;
  currency: string;
  basis: string;
  benchmark?: string;
}): string {
  const qs = new URLSearchParams({
    base_currency: q.currency,
    days: "36500",
    basis: q.basis.toLowerCase(),
  });
  if (q.benchmark !== undefined) qs.set("benchmark", q.benchmark);
  if (q.accountId !== "all") qs.set("account_id", q.accountId);
  return qs.toString();
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** How a day is written under a chart from `first` to `last`: "03-14" while no day
 *  can come twice, "Mar 27" once the span is over a year. A year drawn from the last
 *  close of the year before it is one year. */
export function dayTicks(first?: string, last?: string): (iso: string) => string {
  const oneYear =
    !!first &&
    !!last &&
    first.slice(5) >= "12-25" &&
    Number(last.slice(0, 4)) === Number(first.slice(0, 4)) + 1;
  const long =
    !!first && !!last && !oneYear && Date.parse(last) - Date.parse(first) >= 365 * 86_400_000;
  return (iso) =>
    long ? `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(2, 4)}` : iso.slice(5);
}

export interface IndexWindowPoint {
  date: string;
  port_index: number;
  bench_index: number | null;
  suspect?: boolean;
  observed?: boolean;
  restate_gap_pct?: number | null;
}

export interface IndexWindowData<P extends IndexWindowPoint> {
  points: P[];
  start: string | null;
  end: string | null;
  n_days: number;
  suspect_days: number;
  port_twr_pct: number | null;
  bench_pct: number | null;
  excess_pct: number | null;
  observed_days?: number;
  gap_days?: number;
  /** The last day rebuilt from closing prices. */
  estimated_until?: string | null;
}

/** First date kept by `range`, or null when nothing is cut. */
export function indexRangeCutoff(lastIso: string, range: IndexRange): string | null {
  const days = INDEX_RANGES.find(([r]) => r === range)?.[1] ?? 0;
  if (days === 0 || !lastIso) return null;
  if (days < 0) return `${lastIso.slice(0, 4)}-01-01`;
  const t = Date.parse(lastIso);
  if (!Number.isFinite(t)) return null;
  return new Date(t - days * 86_400_000).toISOString().slice(0, 10);
}

const r2 = (v: number) => Math.round(v * 100) / 100;

/** The curve over a shorter window, as if it had started there.
 *
 *  Both lines are rebased to 100 on the window's first point (the benchmark on
 *  its first priced point) and the headline figures are recomputed over the
 *  window only: TWR = last ÷ first of the chained index, which is exactly the
 *  geometric link of the daily returns inside it — the flows were netted out of
 *  each day by the backend, so cutting the chain does not bring them back.
 *  `gapFlagPct` must match the backend's RESTATE_GAP_FLAG_PCT. */
export function windowIndex<P extends IndexWindowPoint, D extends IndexWindowData<P>>(
  data: D,
  range: IndexRange,
  gapFlagPct = 0.5
): D {
  const pts = data.points;
  if (pts.length === 0) return data;
  const cutoff = indexRangeCutoff(pts[pts.length - 1].date, range);
  if (!cutoff || pts[0].date >= cutoff) return data;
  return rebased(
    data,
    pts.filter((p) => p.date >= cutoff),
    gapFlagPct
  );
}

/** The curve over one calendar year: 100 = the last day before it (the book's first day,
 *  when the record starts inside the year). No day of that year on record → no points. */
export function yearIndex<P extends IndexWindowPoint, D extends IndexWindowData<P>>(
  data: D,
  year: string,
  gapFlagPct = 0.5
): D {
  const kept = yearSpan(data.points, year, (p) => p.date);
  if (kept.length > 0) {
    const cut = rebased(data, kept, gapFlagPct);
    // Days rebuilt before the year are not in it.
    const before = !!cut.estimated_until && cut.estimated_until < kept[0].date;
    return before ? { ...cut, estimated_until: null } : cut;
  }
  return {
    ...data,
    points: [],
    start: null,
    end: null,
    n_days: 0,
    suspect_days: 0,
    port_twr_pct: null,
    bench_pct: null,
    excess_pct: null,
    ...(data.observed_days === undefined ? {} : { observed_days: 0 }),
    ...(data.gap_days === undefined ? {} : { gap_days: 0 }),
    note: noNavNote(year, data.end),
  };
}

/** `kept` as a curve of its own: both lines start at 100, figures recomputed over it. */
function rebased<P extends IndexWindowPoint, D extends IndexWindowData<P>>(
  data: D,
  kept: P[],
  gapFlagPct: number
): D {
  const p0 = kept[0]?.port_index;
  if (!(p0 > 0)) return data;
  const b0 = kept.find((p) => p.bench_index != null && p.bench_index > 0)?.bench_index ?? null;

  const points = kept.map((p) => ({
    ...p,
    port_index: (p.port_index / p0) * 100,
    bench_index: p.bench_index == null || b0 == null ? null : (p.bench_index / b0) * 100,
  }));
  const last = points[points.length - 1];
  const lastBench = [...points].reverse().find((p) => p.bench_index != null)?.bench_index ?? null;
  const port = r2(last.port_index - 100);
  const bench = lastBench == null ? null : r2(lastBench - 100);
  return {
    ...data,
    points,
    start: points[0].date,
    end: last.date,
    n_days: points.length,
    suspect_days: points.filter((p) => p.suspect).length,
    port_twr_pct: port,
    bench_pct: bench,
    excess_pct: bench == null ? null : r2(port - bench),
    ...(data.observed_days === undefined
      ? {}
      : { observed_days: points.filter((p) => p.observed).length }),
    ...(data.gap_days === undefined
      ? {}
      : {
          gap_days: points.filter((p) => Math.abs(p.restate_gap_pct ?? 0) > gapFlagPct).length,
        }),
  };
}

/** Risk statistics for the observations plotted by the INDEX chart. */
export function runningDrawdownPct(values: (number | null)[]): (number | null)[] {
  let peak = 0;
  return values.map((value) => {
    if (value == null || !Number.isFinite(value) || value <= 0) return null;
    peak = Math.max(peak, value);
    return ((value - peak) / peak) * 100;
  });
}

export function indexRiskMetrics(values: (number | null)[]): {
  maxDrawdownPct: number | null;
  stdAnnualPct: number | null;
} {
  const observations = values.filter(
    (value): value is number => value != null && Number.isFinite(value) && value > 0
  );
  if (observations.length < 2) return { maxDrawdownPct: null, stdAnnualPct: null };

  let peak = observations[0];
  let maxDrawdown = 0;
  const returns: number[] = [];
  for (let i = 1; i < observations.length; i++) {
    const value = observations[i];
    peak = Math.max(peak, value);
    maxDrawdown = Math.max(maxDrawdown, (peak - value) / peak);
    returns.push(value / observations[i - 1] - 1);
  }

  if (returns.length < 2) {
    return { maxDrawdownPct: maxDrawdown * 100, stdAnnualPct: null };
  }
  const mean = returns.reduce((sum, value) => sum + value, 0) / returns.length;
  const sampleVariance =
    returns.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (returns.length - 1);
  return {
    maxDrawdownPct: maxDrawdown * 100,
    stdAnnualPct: Math.sqrt(sampleVariance * 252) * 100,
  };
}
