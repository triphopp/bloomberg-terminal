"use client";

import { useQuery } from "@tanstack/react-query";
import type { DarkFlowData } from "../chart/indicators/dark-flow";
import { apiGet, shouldRetry } from "../lib/api";

/** DARK: off-exchange levels, block prints and sweeps of a US stock over the last sessions
 * (`/api/orderflow/<SYM>/dark`, SIP prints via Alpaca). */
export function useDarkFlowData(symbol: string | null, enabled: boolean, days = 5) {
  return useQuery<DarkFlowData>({
    queryKey: ["dark-flow", symbol, days],
    queryFn: ({ signal }) =>
      apiGet<DarkFlowData>(
        `/api/orderflow/${encodeURIComponent(symbol ?? "")}/dark?days=${days}`,
        signal
      ),
    enabled: !!symbol && enabled,
    staleTime: 30_000,
    retry: shouldRetry(2),
    refetchInterval: (query) => (!enabled ? false : query.state.data?.pending ? 5_000 : 120_000),
  });
}
