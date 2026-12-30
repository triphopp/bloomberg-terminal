/** The capital figures of ANALYTICS, from its two sources: the summary (what was put in,
 *  realized, dividends, cash, options) and the open lots. Null = that source has not
 *  arrived, or belongs to another currency: a figure that needs it is null too, never 0,
 *  which reads as an empty book. */

export interface CapitalStat {
  pnl_base?: number | null;
  pnl_economic_base?: number | null;
  total_invested_base?: number | null;
  total_invested?: number | null;
  total_dividends_base?: number | null;
  total_dividends?: number | null;
  options_cost_base?: number | null;
  options_unrealized_base?: number | null;
  cash_base: number;
}

export interface CapitalLot {
  unrealized_pnl_base?: number | null;
  unrealized_pnl_thb?: number | null;
  cost_basis_base?: number | null;
  price_entry: number;
  volume: number;
}

const add = (...parts: (number | null)[]): number | null =>
  parts.reduce<number | null>((s, p) => (s == null || p == null ? null : s + p), 0);

const sum = <T>(rows: T[] | null, of: (row: T) => number): number | null =>
  rows ? rows.reduce((s, r) => s + of(r), 0) : null;

export function bookCapital(stats: CapitalStat[] | null, lots: CapitalLot[] | null) {
  // `pnl_base` already includes realized options — the backend folds them in so
  // TOTAL P&L and WIN RATE mean what they say. `options_realized_base` on top
  // would count every closed option twice; it stays a breakdown field.
  const realized = sum(stats, (a) => a.pnl_base ?? 0);
  const economicRealized = sum(stats, (a) => a.pnl_economic_base ?? a.pnl_base ?? 0);
  const invested = sum(stats, (a) => a.total_invested_base ?? a.total_invested ?? 0);
  const dividends = sum(stats, (a) => a.total_dividends_base ?? a.total_dividends ?? 0);
  // Summed over the accounts shown: the book's total beside one account's holdings
  // was a NAV of neither.
  const cash = sum(stats, (a) => a.cash_base);
  // Open options are capital still deployed and still moving, so they belong on both
  // the cost and the unrealized side.
  const openCost = add(
    sum(lots, (p) => p.cost_basis_base ?? p.price_entry * p.volume),
    sum(stats, (a) => a.options_cost_base ?? 0)
  );
  const unrealized = add(
    sum(lots, (p) => p.unrealized_pnl_base ?? p.unrealized_pnl_thb ?? 0),
    sum(stats, (a) => a.options_unrealized_base ?? 0)
  );
  const marketValue = add(openCost, unrealized);
  const byDeposits = invested != null && invested > 0;
  const base = byDeposits ? invested : openCost;
  const pctOf = (v: number | null) =>
    v != null && base != null && base > 0 ? (v / base) * 100 : null;
  const totalReturn = add(realized, unrealized, dividends);
  return {
    realized,
    economicRealized,
    unrealized,
    openCost,
    marketValue,
    nav: add(marketValue, cash),
    invested,
    dividends,
    cash,
    /** What returns are a % of: the deposits, or the open cost when none are recorded. */
    base,
    baseLabel: byDeposits || invested == null ? "invested" : "cost basis",
    totalReturn,
    totalReturnPct: pctOf(totalReturn),
    realizedPct: pctOf(realized),
  };
}

/** The line over the page when one of the two did not load. Null while all is well. */
export function missingNote(p: { summaryFailed: boolean; bookFailed: boolean }): string | null {
  if (!p.summaryFailed && !p.bookFailed) return null;
  const what =
    p.summaryFailed && p.bookFailed
      ? "The portfolio summary and the positions"
      : p.summaryFailed
        ? "The portfolio summary"
        : "The positions and trade results";
  return `${what} could not be loaded · figures that need ${p.summaryFailed && !p.bookFailed ? "it" : "them"} show —`;
}
