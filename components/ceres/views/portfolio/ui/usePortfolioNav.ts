"use client";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { portfolioQueries } from "../queries";
import { weightPct } from "../weights";
import { useSavedBook } from "./useSavedBook";

/**
 * NAV (stocks + options + cash) of the selected account scope, in the display
 * currency: the book engine's own figure, the one RISK and TRADE GUARD divide by.
 * Reads the query POSITIONS already fills, so it adds no request. Until that lands it is
 * the last book's, and `pricesAsOf` says from when: show it beside the figure.
 */
export function usePortfolioNav(accountId: string, currency: "THB" | "USD") {
  const { data } = useQuery(portfolioQueries.openPositions(currency, accountId));
  const saved = useSavedBook(currency, accountId, data);
  const book = data?.book ?? saved?.payload.book ?? null;
  const pricesAsOf = saved?.asOf ?? null;

  return useMemo(
    () => ({
      book,
      /** Null when the prices are live. */
      pricesAsOf,
      /** value ÷ NAV × 100, null until NAV is known. */
      pct: (value: number | null | undefined) => weightPct(value, book?.nav ?? 0),
    }),
    [book, pricesAsOf]
  );
}
