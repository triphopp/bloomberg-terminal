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
  dateReported?: string;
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

type Figures<K extends string> = Partial<Record<K, number | null>>;

/** `/api/stock?type=ratios`. Margins, returns, growth and payout are fractions; the two dividend
 *  yields and debtToEquity are percents already (see format.ts). */
export interface RatiosPayload {
  profitability?: Figures<
    | "returnOnEquity"
    | "returnOnAssets"
    | "grossMargins"
    | "operatingMargins"
    | "profitMargins"
    | "ebitdaMargins"
  >;
  leverage?: Figures<
    "debtToEquity" | "currentRatio" | "quickRatio" | "totalDebt" | "totalCash" | "totalCashPerShare"
  >;
  valuation?: Figures<
    | "trailingPE"
    | "forwardPE"
    | "priceToBook"
    | "priceToSalesTrailing12Months"
    | "enterpriseToRevenue"
    | "enterpriseToEbitda"
    | "pegRatio"
  >;
  growth?: Figures<"revenueGrowth" | "earningsGrowth" | "earningsQuarterlyGrowth">;
  perShare?: Figures<"bookValue" | "trailingEps" | "forwardEps" | "revenuePerShare">;
  dividends?: Figures<
    "dividendRate" | "dividendYield" | "payoutRatio" | "fiveYearAvgDividendYield"
  >;
}

export interface DividendsPayload {
  dividends?: { date: string; dividend: number }[];
  splits?: { date: string; ratio: number }[];
}

export interface EstimatesPayload {
  earningsEstimate?: EstimateRow[];
  revenueEstimate?: EstimateRow[];
  epsTrend?: EstimateRow[];
  epsRevisions?: EstimateRow[];
  growthEstimates?: EstimateRow[];
  earningsHistory?: EarningsQuarter[];
}

/** One month's count of recommendations; the first row is the current month. */
export interface RecommendationRow {
  period?: string;
  strongBuy: number;
  buy: number;
  hold: number;
  sell: number;
  strongSell: number;
}

export interface AnalystPayload {
  priceTargets?: Figures<"current" | "low" | "mean" | "median" | "high"> | null;
  recommendations?: RecommendationRow[];
  upgradesDowngrades?: UpgradeDowngrade[];
}

export interface OwnershipPayload {
  insiderTransactions?: InsiderTransaction[];
  institutionalHolders?: InstitutionalHolder[];
  mutualFundHolders?: InstitutionalHolder[];
  majorHolders?: Figures<"insidersPercentHeld" | "institutionsPercentHeld" | "institutionsCount">;
}

export interface ManagementPayload {
  sector?: string;
  industry?: string;
  fullTimeEmployees?: number | null;
  website?: string;
  officers?: Officer[];
}

export interface FilingRow {
  date: string;
  type: string;
  title?: string;
  url?: string;
}
