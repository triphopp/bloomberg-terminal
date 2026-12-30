/**
 * Which tabs the stock page has for what is on screen. Pure — `__tests__/tabs.test.ts`.
 *
 * The page is about a company: a fund, an index, a future or a coin has no statements, no
 * earnings day and no owners, and used to open sixteen tabs that said "No data".
 */

export type StockTab =
  | "overview"
  | "compare"
  | "financials"
  | "earnings"
  | "valuation"
  | "debt"
  | "company"
  | "cot";

const LABELS: Record<StockTab, string> = {
  overview: "OVERVIEW",
  compare: "COMPARE",
  financials: "FINANCIALS",
  earnings: "EARNINGS",
  valuation: "VALUATION",
  debt: "DEBT",
  company: "COMPANY",
  cot: "COT",
};

export interface Listed {
  symbol: string;
  /** Yahoo's word: EQUITY, ETF, INDEX, FUTURE, CURRENCY, CRYPTOCURRENCY; missing from other sources. */
  quoteType?: string | null;
  sector?: string | null;
  /** The symbol maps to a CFTC contract (`cotKeyFor`). */
  cot?: boolean;
  /** SEC filings exist only for a US listing (`isUsListing`). */
  us?: boolean;
}

/** Not a share by its spelling alone: an index, a future, a pair, a coin, a yield, a perpetual. */
const NOT_A_SHARE = /[\^=:]|-USD$|\.PERP$/i;

export function isCompany({ symbol, quoteType, sector }: Listed): boolean {
  if (quoteType) return quoteType.toUpperCase() === "EQUITY";
  return !!sector || !NOT_A_SHARE.test(symbol);
}

export function tabsFor(listed: Listed): { id: StockTab; label: string }[] {
  const ids: StockTab[] = ["overview"];
  if (isCompany(listed)) {
    ids.push("compare", "financials", "earnings", "valuation");
    if (listed.us) ids.push("debt");
    ids.push("company");
  }
  if (listed.cot) ids.push("cot");
  return ids.map((id) => ({ id, label: LABELS[id] }));
}
