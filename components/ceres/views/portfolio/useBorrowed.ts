"use client";
import { useQuery } from "@tanstack/react-query";
import { type Borrowed, inCurrency } from "./own-money";
import { portfolioQueries } from "./queries";

/** The loans inside the personal book, in `currency`. Null for one account or a fund (a
 *  loan belongs to no account), while loading, and when nothing is owed. */
export function useBorrowed(accountId: string, currency: "THB" | "USD"): Borrowed | null {
  const whole = accountId === "all";
  const loans = useQuery({ ...portfolioQueries.loans(), enabled: whole });
  // Read by the header already; here for its rate.
  const summary = useQuery({
    ...portfolioQueries.summary(currency),
    enabled: whole && currency === "USD",
  });
  const b = whole ? loans.data?.totals.invested : undefined;
  if (!b || b.owed <= 0) return null;
  if (currency === "THB") return b;
  const rate = (summary.data as { thb_per_usd?: number } | undefined)?.thb_per_usd;
  return rate ? inCurrency(b, (thb) => thb / rate) : null;
}
