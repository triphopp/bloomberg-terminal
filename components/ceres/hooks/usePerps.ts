"use client";

/**
 * Polymarket Perps beside a symbol — perpetual futures on crypto, US / Korean stocks,
 * indices and commodities, traded 24/7 (backend `polymarket_perps.py`, `/api/perps/*`).
 *
 * The backend maps by name only (the perp's base asset read as a Yahoo ticker). A
 * crypto ticker can be another coin on Yahoo (ARB-USD is not Arbitrum), so a consumer
 * that has the page's price checks it with `perpMatchesPrice` before showing numbers.
 *
 * Funding sitting on the category's resting rate (`funding_at_baseline`) says nothing
 * about who pays whom — never read it as positioning.
 */

import { useQuery } from "@tanstack/react-query";

export interface PerpQuote {
  mark: number | null;
  index: number | null;
  last: number | null;
  mid: number | null;
  basis_pct: number | null; // mark vs index, %
  funding_rate: number | null; // per funding interval
  funding_apr_pct: number | null;
  funding_baseline: number | null;
  funding_at_baseline: boolean;
  next_funding: number | null; // ms
  open_interest: number | null; // base units
  open_interest_usd: number | null;
  long_count: number | null; // accounts
  short_count: number | null;
  as_of: number | null; // ms
}

export interface PerpDetail {
  symbol: string;
  listed: boolean;
  /** The perp as a symbol of its own: `NVDA.PERP` (opens as a page / chart). */
  perp_symbol?: string;
  source: string;
  perp?: {
    instrument_id: number;
    symbol: string;
    display_symbol: string;
    base_asset: string;
    category: "crypto" | "equity" | "index" | "commodity" | "pre_ipo" | string;
    quote_asset: string;
    funding_interval: string;
    max_leverage: number | null;
    live_since: number | null;
  };
  quote?: PerpQuote | null;
  day?: {
    change_pct: number | null;
    high: number | null;
    low: number | null;
    volume_usd: number | null;
    trades: number | null;
  };
  funding_history?: { t: number; rate: number | null }[];
}

export interface PerpSymbols {
  source: string;
  symbols: Record<string, { perp: string; perp_symbol: string; category: string }>;
}

export { PERP_MATCH_TOLERANCE_PCT, perpMatchesPrice } from "../lib/perp-match";

export function usePerpSymbols(enabled = true) {
  return useQuery<PerpSymbols>({
    queryKey: ["perps", "symbols"],
    queryFn: async () => {
      const r = await fetch("/api/perps/symbols");
      if (!r.ok) throw new Error(`perps symbols ${r.status}`);
      return r.json();
    },
    enabled,
    staleTime: 30 * 60_000,
    retry: 1,
  });
}

export function usePerp(symbol: string | null | undefined) {
  const sym = (symbol ?? "").trim().toUpperCase();
  return useQuery<PerpDetail>({
    queryKey: ["perps", "quote", sym],
    queryFn: async () => {
      const r = await fetch(`/api/perps/quote/${encodeURIComponent(sym)}`);
      if (!r.ok) throw new Error(`perps quote ${r.status}`);
      return r.json();
    },
    enabled: sym.length > 0,
    staleTime: 15_000,
    refetchInterval: 30_000,
    retry: 1,
  });
}
