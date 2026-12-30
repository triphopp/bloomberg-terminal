"use client";

import { useMemo } from "react";
import { useCompanyXbrl } from "../../hooks/useCompanyOutlook";
import { useStockFinancials } from "../../hooks/useStockData";
import { withFiledEps } from "./eps";
import { periodsOf, readable, withFiled } from "./statements";
import { useEps } from "./use-eps";
import type { FinancialsPayload } from "./yahoo-rows";

/** The company's quarters and years, one reading for every tab that shows them. */
export function usePeriods(symbol: string) {
  const query = useStockFinancials(symbol);
  // US listings only; the hook does not ask for any other.
  const filed = useCompanyXbrl(symbol, "quarterly").data?.series;
  const eps = useEps(symbol).data;
  const payload = query.data as FinancialsPayload | undefined;
  const periods = useMemo(() => {
    const quarters = periodsOf(payload, "quarterly");
    return {
      quarters: withFiledEps(readable(withFiled(quarters, filed)), eps?.quarters),
      years: withFiledEps(readable(periodsOf(payload, "annual")), eps?.years),
    };
  }, [payload, filed, eps]);
  return {
    ...periods,
    /** `data` once the statements answered: the pair above, for `<Part>`. */
    query: {
      data: payload ? periods : undefined,
      error: query.error,
      isLoading: query.isLoading,
    },
  };
}
