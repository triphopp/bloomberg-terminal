"use client";

import { useQuery } from "@tanstack/react-query";

// Same-origin Next proxy routes (app/api/**). Calling the Python backend
// directly from the browser hardcoded its port here and needed CORS for every
// page that used this hook; the proxy resolves the backend from PYTHON_API_URL
// on the server instead, so a port change is one env var.

// ── Types ─────────────────────────────────────────────────────────────────────

export interface StockQuality {
  symbol: string;
  accrual: {
    ratio: number | null;
    score: number;
    level: string;
  };
  beneish: {
    m_score: number | null;
    score: number;
    level: string;
    variables: Record<string, number | null>;
  };
  piotroski: {
    f_score: number;
    f_total: number;
    score: number;
    level: string;
    signals: Record<string, boolean | null>;
  };
  overall_quality_score: number;
  flag: "GREEN" | "YELLOW" | "ORANGE" | "RED";
  as_of: string;
}

// ── Hooks ─────────────────────────────────────────────────────────────────────

export function useStockQuality(symbol: string | null) {
  return useQuery<StockQuality>({
    queryKey: ["stock-quality", symbol],
    queryFn: async () => {
      const res = await fetch(`/api/stock/quality/${symbol}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    },
    enabled: !!symbol,
    staleTime: 60 * 60 * 1000,
  });
}
