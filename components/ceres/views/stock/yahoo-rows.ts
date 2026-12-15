/**
 * Rows the equity page reads out of the `/api/stock` payloads (Yahoo, passed
 * through by the backend). Only the fields the page uses, each optional — Yahoo
 * leaves any of them out. Written 2026-12-11 to replace `any` in stock-view.tsx.
 */

export interface Officer {
  name?: string;
  title?: string;
  age?: number | null;
  totalPay?: number | null;
}

export interface UpgradeDowngrade {
  date?: string;
  firm?: string;
  action?: string;
  toGrade?: string;
  priorPriceTarget?: number | null;
  currentPriceTarget?: number | null;
}

/** `earningsHistory`: one quarter, EPS against the estimate. */
export interface EarningsQuarter {
  period?: string;
  epsActual?: number | null;
  epsEstimate?: number | null;
  surprisePercent?: number | null;
}

/** `earningsDates`: a past or coming report date. */
export interface EarningsDate {
  date: string;
  epsEstimate?: number | null;
  reportedEPS?: number | null;
  surprise?: number | null;
}

export interface InstitutionalHolder {
  holder?: string;
  shares?: number | null;
  value?: number | null;
  pctHeld?: number | null;
  pctChange?: number | null;
}

export interface InsiderTransaction {
  date?: string;
  insider?: string;
  position?: string;
  transaction?: string;
  text?: string;
  shares?: number | null;
  value?: number | null;
}

/** Income / cash-flow statement row (`incomeStatementHistory…`). */
export interface StatementRow {
  endDate: string | Date;
  totalRevenue?: number | null;
  grossProfit?: number | null;
  netIncome?: number | null;
  basicEPS?: number | null;
  freeCashflow?: number | null;
}

/** `/api/stock?type=financials`: statement lists keyed twice, e.g.
 *  `incomeStatementHistory.incomeStatementHistory`. */
export type FinancialsPayload = Record<
  string,
  Record<string, StatementRow[] | undefined> | undefined
>;

/** One period of `earningsEstimate` / `revenueEstimate` / `epsTrend` … */
export interface EstimateRow {
  period?: string;
  [field: string]: unknown;
}

/** Balance-sheet row. */
export interface BalanceRow {
  endDate?: string;
  totalAssets?: number | null;
  totalLiabilities?: number | null;
  stockholdersEquity?: number | null;
  /** Every other line of the sheet, read by key from the field list. */
  [field: string]: string | number | null | undefined;
}
