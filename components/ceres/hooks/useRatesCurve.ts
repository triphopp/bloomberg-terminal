"use client";

import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { apiGet } from "../lib/api";

/** One tenor of a government bond curve — `RateRow` in backend/api_schemas.py. */
export type RateRowData = components["schemas"]["RateRow"];

/** GET /api/rates/curve — `RatesCurveOut` in backend/api_schemas.py. */
export type RatesCurve = components["schemas"]["RatesCurveOut"];

export function useRatesCurve() {
  return useQuery<RatesCurve>({
    queryKey: ["rates", "curve"],
    queryFn: ({ signal }) => apiGet<RatesCurve>("/api/rates", signal),
    // Bond curves publish once a day — polling harder just burns FRED quota
    staleTime: 30 * 60_000,
    refetchOnWindowFocus: false,
  });
}
