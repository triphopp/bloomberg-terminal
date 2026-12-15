/**
 * Stock page → DEBT: shape of `/api/company/debt/{symbol}` (backend/company_debt.py)
 * and the figures the tab draws from it. Pure, tested in `__tests__/debt-summary.test.ts`.
 *
 * Amounts are what the sources say: the annual report's carrying amount at its
 * balance date, a later prospectus's principal. FIGI-only rows have no amount and
 * are never added to anything.
 */

export type DebtStatus = "in_filing" | "filing_only" | "new_issue" | "figi_only";

export interface DebtRow {
  member: string | null;
  label: string | null;
  coupon: number;
  amount: number | null;
  amountTag: string | null;
  maturityYear: number | null;
  maturityMonth: number | null;
  maturityDate: string | null;
  status: DebtStatus;
  sources: ("filing" | "new_issue" | "figi")[];
  figi: string | null;
  filed?: string;
  url?: string;
  securityType?: string;
}

export interface DebtYahooQuarter {
  end: string;
  totalDebt: number | null;
  currentDebt: number | null;
  longTermDebt: number | null;
  cash: number | null;
  shortTermInvestments: number | null;
  cashAndShortTerm: number | null;
  interestExpense: number | null;
}

export interface DebtNewIssue {
  form: string;
  filed: string;
  url: string;
  tranches: {
    coupon: number;
    maturityYear: number;
    maturityMonth: number | null;
    amount: number;
    amountKind: "principal" | "offering price";
  }[];
}

export interface CompanyDebt {
  symbol: string;
  available: true;
  cik: string;
  issuer: string;
  report: { form: string; filed: string; url: string; balanceDate: string; notes: number } | null;
  /** False when the report tags its notes in aggregate (AAPL): the counted total then covers only part of the bonds. */
  reportItemised: boolean;
  newIssues: DebtNewIssue[];
  figi: {
    query: string;
    outstanding: number;
    matured: number;
    complete: boolean;
    error: string | null;
  };
  rows: DebtRow[];
  maturedSinceReport: number;
  ladder: { year: number; amount: number }[];
  ladderNoYear: number;
  countedTotal: number;
  weightedCoupon: number | null;
  counts: Record<DebtStatus, number>;
  yahoo: { quarters: DebtYahooQuarter[]; source: string } | null;
  notes: string[];
}

export type CompanyDebtResponse =
  | CompanyDebt
  | { symbol: string; available: false; reason: string };

export const STATUS_LABEL: Record<DebtStatus, string> = {
  in_filing: "REPORT",
  filing_only: "REPORT · NOT IN FIGI",
  new_issue: "NEW SINCE REPORT",
  figi_only: "FIGI ONLY",
};

const counted = (r: DebtRow) => r.status !== "figi_only" && (r.amount ?? 0) > 0;

/** Last day of the row's maturity as far as it is known (year only → 31 Dec). */
export function maturityKey(r: DebtRow): string | null {
  if (r.maturityDate) return r.maturityDate;
  if (r.maturityYear == null) return null;
  const m = r.maturityMonth ?? 12;
  return `${r.maturityYear}-${String(m).padStart(2, "0")}-31`;
}

function addYears(today: string, years: number): string {
  return `${Number(today.slice(0, 4)) + years}${today.slice(4)}`;
}

function wavg(rows: DebtRow[]): number | null {
  let w = 0;
  let s = 0;
  for (const r of rows) {
    if (!counted(r)) continue;
    w += r.amount as number;
    s += r.coupon * (r.amount as number);
  }
  return w > 0 ? s / w : null;
}

export interface DebtSummary {
  /** Counted amount maturing within 12 months / 3 years of `today` (by date, else year end). */
  due12m: number;
  due3y: number;
  /** Counted rows whose maturity is not known. */
  dueUnknown: number;
  reportCoupon: number | null;
  newCoupon: number | null;
  newAmount: number;
  newCount: number;
  latestYahoo: DebtYahooQuarter | null;
  /** countedTotal − Yahoo's latest total debt (null when Yahoo has none). */
  vsYahoo: number | null;
}

export function summarize(d: CompanyDebt, today: string): DebtSummary {
  const in12 = addYears(today, 1);
  const in3 = addYears(today, 3);
  let due12m = 0;
  let due3y = 0;
  let dueUnknown = 0;
  for (const r of d.rows) {
    if (!counted(r)) continue;
    const k = maturityKey(r);
    if (k == null) dueUnknown += r.amount as number;
    else {
      if (k <= in12) due12m += r.amount as number;
      if (k <= in3) due3y += r.amount as number;
    }
  }
  const fresh = d.rows.filter((r) => r.status === "new_issue");
  const latestYahoo = d.yahoo?.quarters?.[0] ?? null;
  return {
    due12m,
    due3y,
    dueUnknown,
    reportCoupon: wavg(
      d.rows.filter((r) => r.status === "in_filing" || r.status === "filing_only")
    ),
    newCoupon: wavg(fresh),
    newAmount: fresh.reduce((s, r) => s + (r.amount ?? 0), 0),
    newCount: fresh.length,
    latestYahoo,
    vsYahoo: latestYahoo?.totalDebt != null ? d.countedTotal - latestYahoo.totalDebt : null,
  };
}

/** Ladder bars: per maturity year, the report's amount and the new issues' apart. */
export function ladderBars(rows: DebtRow[]): { year: number; report: number; fresh: number }[] {
  const by = new Map<number, { year: number; report: number; fresh: number }>();
  for (const r of rows) {
    if (!counted(r) || r.maturityYear == null) continue;
    const b = by.get(r.maturityYear) ?? { year: r.maturityYear, report: 0, fresh: 0 };
    if (r.status === "new_issue") b.fresh += r.amount as number;
    else b.report += r.amount as number;
    by.set(r.maturityYear, b);
  }
  return [...by.values()].sort((a, b) => a.year - b.year);
}

/** Amount in USD millions, 2 decimals — the table's unit (no K/M/B suffix on a value). */
const MILLIONS = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
export function fmtUsdM(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : MILLIONS.format(v / 1e6);
}

/** Axis ticks only: 2B, 500M. */
export function fmtAxisUsd(v: number): string {
  if (Math.abs(v) >= 1e9) return `${(v / 1e9).toFixed(v % 1e9 === 0 ? 0 : 1)}B`;
  if (Math.abs(v) >= 1e6) return `${Math.round(v / 1e6)}M`;
  return String(v);
}

const COUPON = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 3,
});
export function fmtCoupon(c: number | null | undefined): string {
  return c == null || !Number.isFinite(c) ? "—" : `${COUPON.format(c)}%`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function fmtMaturity(r: DebtRow): string {
  if (r.maturityDate) return r.maturityDate;
  if (r.maturityYear == null) return "—";
  return r.maturityMonth
    ? `${MONTHS[r.maturityMonth - 1]} ${r.maturityYear}`
    : String(r.maturityYear);
}
