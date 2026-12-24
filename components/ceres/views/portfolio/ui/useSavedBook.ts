"use client";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { type OpenPositionsPayload, portfolioQueries } from "../queries";
import { type SavedBook, savedBook } from "../saved-book";

/** The last book of this scope while `live` has not landed, else null. Every reader
 *  shares one request, and none is sent once the live book is there. */
export function useSavedBook(
  currency: string,
  accountId: string,
  live: OpenPositionsPayload | null | undefined
): SavedBook<OpenPositionsPayload> | null {
  const { data: last } = useQuery({
    ...portfolioQueries.openPositionsLast(currency, accountId),
    enabled: !live,
  });
  return useMemo(() => savedBook(live, last), [live, last]);
}
