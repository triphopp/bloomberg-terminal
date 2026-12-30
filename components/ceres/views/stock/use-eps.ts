"use client";

import { useQuery } from "@tanstack/react-query";
import { isUsListing } from "../../hooks/useCompanyOutlook";
import { apiGet } from "../../lib/api";
import type { EpsSeries } from "./eps";

const HOUR = 3_600_000;

/** EPS by quarter, GAAP beside non-GAAP. US listings: no other has both. */
export function useEps(symbol: string, company = true) {
  return useQuery<EpsSeries>({
    queryKey: ["company-eps", symbol],
    queryFn: ({ signal }) =>
      apiGet<EpsSeries>(`/api/company/eps/${encodeURIComponent(symbol)}`, signal),
    enabled: company && isUsListing(symbol),
    // One half may be missing because the SEC did not answer: asked again sooner.
    staleTime: (q) => (q.state.data?.gaap === "failed" ? 300_000 : HOUR),
  });
}
