"use client";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { errorText } from "../../lib/api";
import { fundScopeOf } from "./helpers";
import { portfolioQueries } from "./queries";
import { type KeptPart, keptParts } from "./reserve-view";

const NONE: ReadonlyMap<string, KeptPart> = new Map();

/** The shares of which a part is in the reserve (PORT → CASH → Reserve), by Yahoo symbol.
 *  Empty for a fund: the reserve belongs to the personal book. */
export function useReserveKept(
  accountId: string | undefined,
  enabled = true
): ReadonlyMap<string, KeptPart> {
  const own = !fundScopeOf(accountId);
  const { data } = useQuery({ ...portfolioQueries.reserve(12), enabled: own && enabled });
  return useMemo(() => (own && data ? keptParts(data) : NONE), [own, data]);
}

/** Why the reserve is not known, or null. An empty map says "none is kept"; this says it
 *  could not be read (the sell form warns with one and must warn with the other). */
export function useReserveUnread(accountId: string | undefined, enabled = true): string | null {
  const own = !fundScopeOf(accountId);
  const { data, error } = useQuery({ ...portfolioQueries.reserve(12), enabled: own && enabled });
  return data ? null : errorText(error);
}
