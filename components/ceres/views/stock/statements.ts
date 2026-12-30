/**
 * The company's statement rows as the page reads them. Pure — `__tests__/statements.test.ts`.
 */

import type { FinancialsPayload, StatementRow } from "./yahoo-rows";

type Series = Record<string, readonly { end: string; val: number }[] | undefined>;

export type PeriodMode = "annual" | "quarterly";

export interface Period {
  /** Last day of the period, "YYYY-MM-DD". */
  end: string;
  revenue: number | null;
  grossProfit: number | null;
  netIncome: number | null;
  eps: number | null;
  /** Operating cash flow less capital spending, from the cash-flow statement. */
  fcf: number | null;
}

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const DAY_MS = 86_400_000;

const endOf = (row: StatementRow): string =>
  (row.endDate instanceof Date ? row.endDate.toISOString() : String(row.endDate)).slice(0, 10);

function rowsOf(data: FinancialsPayload | undefined, name: string): StatementRow[] {
  return data?.[name]?.[name] ?? [];
}

/** The periods of the income statement, oldest first, each with the cash flow of the same month. */
export function periodsOf(data: FinancialsPayload | undefined, mode: PeriodMode): Period[] {
  const tail = mode === "annual" ? "" : "Quarterly";
  const cash = new Map(
    rowsOf(data, `cashflowStatementHistory${tail}`).map((r) => [endOf(r).slice(0, 7), r])
  );
  return rowsOf(data, `incomeStatementHistory${tail}`)
    .map((r) => {
      const end = endOf(r);
      return {
        end,
        revenue: r.totalRevenue ?? null,
        grossProfit: r.grossProfit ?? null,
        netIncome: r.netIncome ?? null,
        eps: r.basicEPS ?? null,
        fcf: cash.get(end.slice(0, 7))?.freeCashflow ?? null,
      };
    })
    .sort((a, b) => a.end.localeCompare(b.end));
}

/** "Jul 26" for a quarter, "FY Jan 26" for a year: a fiscal quarter's number is not in the data. */
export function periodLabel(end: string, mode: PeriodMode): string {
  // A quarter of whole weeks can end on 2 October: it is September's, as Yahoo has it.
  const day = Number(end.slice(8, 10));
  const of = day >= 1 && day <= 7 ? new Date(Date.parse(end) - 7 * DAY_MS).toISOString() : end;
  const name = `${MONTHS[Number(of.slice(5, 7)) - 1] ?? "?"} ${of.slice(2, 4)}`;
  return mode === "annual" ? `FY ${name}` : name;
}

const daysApart = (a: string, b: string) => (Date.parse(a) - Date.parse(b)) / DAY_MS;

/** The period that ended a year before this one — null when it is not in the list. */
export function yearEarlier(periods: readonly Period[], of: Period): Period | null {
  return periods.find((p) => Math.abs(daysApart(of.end, p.end) - 365) <= 20) ?? null;
}

/** Growth as a fraction. Null when it would mean nothing: no base, or a base of zero or less. */
export function growth(now: number | null | undefined, before: number | null | undefined) {
  return now == null || before == null || before <= 0 ? null : now / before - 1;
}

export function grossMargin(p: Period): number | null {
  return p.revenue && p.grossProfit != null ? p.grossProfit / p.revenue : null;
}

/**
 * Yahoo's quarters with the ones the company has filed since: Yahoo's statements run up to two
 * months behind a report (NVDA, December 2026: Yahoo ended in July, the SEC had October).
 * Its EPS is the diluted one; Yahoo's rows are profit ÷ shares, a cent or two higher.
 */
export function withFiled(quarters: readonly Period[], series: Series | undefined): Period[] {
  const last = quarters.at(-1)?.end ?? "";
  const at = (key: string, end: string) => series?.[key]?.find((p) => p.end === end)?.val ?? null;
  const newer = (series?.revenue ?? [])
    // Ten days: the same quarter ends on 25 October for the company and 31 October for Yahoo.
    .filter((p) => !last || daysApart(p.end, last) > 10)
    .map(({ end, val: revenue }) => {
      const margin = at("gross_margin", end);
      const cash = at("operating_cash_flow", end);
      const capex = at("capex", end);
      return {
        end,
        revenue,
        grossProfit: margin == null ? null : (revenue * margin) / 100,
        netIncome: at("net_income", end),
        eps: at("eps_diluted", end),
        fcf: cash == null || capex == null ? null : cash - capex,
      };
    })
    .sort((a, b) => a.end.localeCompare(b.end));
  return [...quarters, ...newer];
}

/**
 * Periods worth a column: Yahoo's oldest quarter is often a date with nothing under it. And a
 * statement without any gross profit is a bank's or an insurer's: its cash flow is deposits and
 * loans moving (JPM: −$84B in a year of $66B profit), so a "free cash flow" would only mislead.
 */
export function readable(periods: readonly Period[]): Period[] {
  const kept = periods.filter((p) => p.revenue != null || p.netIncome != null);
  return kept.some((p) => p.grossProfit != null) ? kept : kept.map((p) => ({ ...p, fcf: null }));
}

/** The last twelve months of a line: four quarters in a row, else the last full year, named. */
export function lastYear(
  all: readonly Period[],
  years: readonly Period[],
  field: "revenue" | "netIncome" | "fcf"
): { value: number; label: string } | null {
  const quarters = all.slice(-4);
  const span = quarters.length === 4 ? daysApart(quarters[3].end, quarters[0].end) : 0;
  const values = quarters.map((q) => q[field]);
  if (span > 250 && span < 295 && values.every((v): v is number => v != null)) {
    return {
      value: values.reduce((a, b) => a + b, 0),
      label: `4 quarters to ${periodLabel(quarters[3].end, "quarterly")}`,
    };
  }
  const year = years.filter((p) => p[field] != null).at(-1);
  return year ? { value: year[field] as number, label: periodLabel(year.end, "annual") } : null;
}

/**
 * Column dates of the as-reported table: the newest quarter ends that any line has. They were
 * taken from revenue alone, and a company that changed its revenue tag stopped in that year.
 */
export function newestEnds(
  series: Record<string, readonly { end: string }[] | undefined>,
  count = 8
): string[] {
  const ends = new Set<string>();
  for (const points of Object.values(series)) for (const p of points ?? []) ends.add(p.end);
  return [...ends].sort((a, b) => b.localeCompare(a)).slice(0, count);
}
