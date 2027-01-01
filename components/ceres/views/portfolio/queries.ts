import type { components } from "@/lib/api-types.gen";
import type { QueryClient } from "@tanstack/react-query";
import { apiGet } from "../../lib/api";
import type { SigmaPayload } from "./day-context";
import type { Loans } from "./loan-view";
import type { Reserve } from "./reserve-view";
import type { OptionLot } from "./tabs/OptionsTab";
import type { Trade } from "./types";

/**
 * Query definitions for the PORT view.
 *
 * These used to be `useEffect` + `fetch` inside the tabs, which meant every
 * visit to PORT started from nothing: the positions call, then the slow
 * derived call (`premarket` ~4s cold) ran again
 * from scratch and the table sat empty until they landed. Going through React
 * Query gives three things the hand-rolled version could not: the second visit
 * paints from cache immediately, duplicate mounts share one request, and the
 * whole set can be warmed in the background from the terminal shell
 * (`usePortfolioPrewarm`) before the user ever presses P.
 *
 * `staleTime` per query mirrors the backend TTL for that endpoint, so a
 * background refetch never fires while the server would only replay its cache.
 */

const acctParam = (accountId: string) =>
  accountId !== "all" ? `?account_id=${encodeURIComponent(accountId)}` : "";

export type Subscriptions = components["schemas"]["SubscriptionsOut"];
export type BookYears = components["schemas"]["BookYearsOut"];
export type BookYear = components["schemas"]["BookYear"];

export type DividendTotals = components["schemas"]["DividendTotalsOut"];

export type BookTotals = components["schemas"]["BookTotalsOut"];

type OpenPositionsLast = Omit<components["schemas"]["OpenPositionsLastOut"], "payload"> & {
  payload: OpenPositionsPayload | null;
};

export type OpenPositionsPayload = {
  positions: Trade[];
  options?: OptionLot[];
  /** NAV, exposure, leverage and option totals from the book engine (backend/book_core.py). */
  book?: BookTotals;
  thb_per_usd: number;
};

/** GET /api/v2/portfolio/takeover — see `get_takeover` in routers/portfolio_v2.py. */
export type TakeoverLot = {
  id: string;
  account_id: string;
  symbol: string;
  date_transfer: string;
  date_exit: string | null;
  open: boolean;
  volume: number;
  currency: string;
  original_price_entry: number | null;
  transfer_price_entry: number | null;
  original_cost_base: number;
  transfer_value_base: number;
  inherited_pnl_base: number;
  realized_since_base: number | null;
};
export type TakeoverPayload = {
  base_currency: string;
  transfer_dates: string[];
  lots: TakeoverLot[];
  totals: {
    original_cost: number;
    transfer_value: number;
    inherited_pnl: number;
    realized_since: number;
  };
  /** Takeover debt per sub-portfolio (account + sub-port): the inherited loss,
   *  paid down by EVERY trade closed there since the transfer (not just the
   *  transferred lots). The UI adds the scope's open unrealized P&L. */
  scopes?: TakeoverScope[];
};
export type TakeoverScope = {
  account_id: string;
  sub_port: string;
  transfer_date: string;
  inherited_pnl: number;
  realized_since: number;
};

export const portfolioQueries = {
  /** `book` = a fund scope (`fund:<id>`); without it, the personal book. */
  summary: (currency: string, book?: string) => ({
    queryKey: book
      ? (["portfolio", "summary", currency, book] as const)
      : (["portfolio", "summary", currency] as const),
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<unknown>(
        `/api/v2/portfolio/summary?base_currency=${currency}${
          book ? `&account_id=${encodeURIComponent(book)}` : ""
        }`,
        signal
      ),
    staleTime: 60_000,
  }),

  /** What the user pays for to invest (PORT → CASH). Belongs to no account. */
  loans: () => ({
    queryKey: ["portfolio", "loans"] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<Loans>("/api/v2/portfolio/loans", signal),
    staleTime: 5 * 60_000,
  }),

  /** The jar the loan instalments are paid from. `months` null = until they are paid. */
  reserve: (months: number | null) => ({
    queryKey: ["portfolio", "reserve", months] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      const qs = months ? `?months=${months}` : "";
      return apiGet<Reserve>(`/api/v2/portfolio/reserve${qs}`, signal);
    },
    staleTime: 60_000,
    // Dividends asked for just now come a moment later.
    refetchInterval: (q: { state: { data?: Reserve } }) =>
      q.state.data?.reading.length ? 5_000 : (false as const),
  }),

  subscriptions: () => ({
    queryKey: ["portfolio", "subscriptions"] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<Subscriptions>("/api/v2/portfolio/subscriptions", signal),
    staleTime: 5 * 60_000,
  }),

  /** Every dividend total the pages show, received and awaited (backend/dividend_core.py). */
  dividendTotals: (currency: string, accountId: string) => ({
    queryKey: ["portfolio", "dividend-totals", currency, accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      const qs = new URLSearchParams({ base_currency: currency });
      if (accountId !== "all") qs.set("account_id", accountId);
      return apiGet<DividendTotals>(`/api/v2/portfolio/dividends/totals?${qs}`, signal);
    },
    staleTime: 60_000,
  }),

  /** Each calendar year on one row (backend/book_years.py), on the charts' own basis. */
  years: (currency: string, accountId: string, basis: string) => ({
    queryKey: ["portfolio", "years", currency, accountId, basis] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      const qs = new URLSearchParams({
        base_currency: currency,
        benchmark: "SPY",
        basis: basis.toLowerCase(),
      });
      if (accountId !== "all") qs.set("account_id", accountId);
      return apiGet<BookYears>(`/api/v2/portfolio/years?${qs}`, signal);
    },
    staleTime: 60_000,
  }),

  accounts: () => ({
    queryKey: ["portfolio", "accounts"] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<unknown>("/api/v2/portfolio/accounts", signal),
    staleTime: 5 * 60_000,
  }),

  openPositions: (currency: string, accountId: string) => ({
    queryKey: ["portfolio", "open-positions", currency, accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      const qs = new URLSearchParams({ base_currency: currency });
      if (accountId !== "all") qs.set("account_id", accountId);
      return apiGet<OpenPositionsPayload>(`/api/v2/portfolio/open-positions?${qs}`, signal);
    },
    staleTime: 60_000,
  }),

  /** The last live answer, from the backend's own file: no vendor is asked, so it is
   *  there in milliseconds. Read it through `useSavedBook`, never as the live book. */
  openPositionsLast: (currency: string, accountId: string) => ({
    queryKey: ["portfolio", "open-positions-last", currency, accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      const qs = new URLSearchParams({ base_currency: currency });
      if (accountId !== "all") qs.set("account_id", accountId);
      return apiGet<OpenPositionsLast>(`/api/v2/portfolio/open-positions/last?${qs}`, signal);
    },
    staleTime: 0,
  }),

  /** Pre-/post-market quotes; the backend holds them for 30s. */
  premarket: (accountId: string) => ({
    queryKey: ["portfolio", "premarket", accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<components["schemas"]["PremarketOut"]>(
        `/api/v2/portfolio/premarket${acctParam(accountId)}`,
        signal
      ),
    staleTime: 30_000,
  }),

  /** Lots received in kind at a portfolio takeover (fair value basis + previous owner's cost memo). */
  takeover: (currency: string, accountId: string) => ({
    queryKey: ["portfolio", "takeover", currency, accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<TakeoverPayload>(
        `/api/v2/portfolio/takeover?base_currency=${currency}${accountId !== "all" ? `&account_id=${encodeURIComponent(accountId)}` : ""}`,
        signal
      ),
    staleTime: 5 * 60_000,
  }),

  /** Daily sigma + 1-day VaR/CVaR per symbol / account / sub-port / book. Backend holds it 10 min. */
  sigma: (currency: string, accountId: string) => ({
    queryKey: ["portfolio", "sigma", currency, accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<SigmaPayload>(
        `/api/v2/portfolio/risk/sigma?base_currency=${currency}${accountId !== "all" ? `&account_id=${encodeURIComponent(accountId)}` : ""}`,
        signal
      ),
    staleTime: 10 * 60_000,
  }),

  /** The risk line of a scope; RISK and the CVaR95 of POSITIONS read its latest day. */
  riskLine: (accountId: string) => ({
    queryKey: ["risk-line", accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<components["schemas"]["RiskLineOut"]>(
        `/api/v2/portfolio/risk/line?account_id=${encodeURIComponent(accountId || "all")}`,
        signal
      ),
    // Short: the backend answers from its cache unless a price or an option delta moved.
    staleTime: 60_000,
    gcTime: 60 * 60_000,
  }),

  costOverrides: (accountId: string) => ({
    queryKey: ["portfolio", "cost-overrides", accountId] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<{ symbol: string; avg_cost: number }[]>(
        `/api/v2/portfolio/cost-overrides${acctParam(accountId)}`,
        signal
      ),
    staleTime: 5 * 60_000,
  }),

  thesesSummary: () => ({
    queryKey: ["portfolio", "theses-summary"] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<{ by_symbol?: Record<string, { count: number; status: string }> }>(
        "/api/v2/theses/summary/by-symbol",
        signal
      ),
    staleTime: 5 * 60_000,
  }),
};

/**
 * Fill the PORT caches while the user is still looking at another view.
 *
 * Ordering matters: the slow `premarket` call needs the symbol list, so
 * positions has to land first. Failures are swallowed — this is opportunistic
 * warming, and the tab will fetch for itself if a warm-up did not make it.
 */
export async function prewarmPortfolio(
  qc: QueryClient,
  { currency = "THB", accountId = "all" }: { currency?: string; accountId?: string } = {}
) {
  try {
    await Promise.all([
      qc.prefetchQuery(portfolioQueries.accounts()),
      qc.prefetchQuery(portfolioQueries.summary(currency)),
      qc.prefetchQuery(portfolioQueries.openPositions(currency, accountId)),
      qc.prefetchQuery(portfolioQueries.costOverrides(accountId)),
      qc.prefetchQuery(portfolioQueries.thesesSummary()),
    ]);

    const positions = qc.getQueryData<OpenPositionsPayload>(
      portfolioQueries.openPositions(currency, accountId).queryKey
    )?.positions;
    if (!positions?.length) return;

    await qc.prefetchQuery(portfolioQueries.premarket(accountId));
  } catch {
    /* opportunistic — the tab still fetches on its own */
  }
}
