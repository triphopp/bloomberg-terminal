"use client";

import { useQuery } from "@tanstack/react-query";

import { proxyFor } from "../lib/index-proxy";
import type { ToneArticle } from "../views/news/tone-summary";

/** One row of MKT → STRUCTURE → CHECK (backend prebuy_check.py). */
export interface PrebuyCheckItem {
  id: string;
  group: "TIMING" | "EVENTS" | "BOOK" | "THESIS";
  state: "CONFLICT" | "OPEN" | "PASS" | "PENDING";
  title: string;
  detail: string;
  /** Where the fact lives: ROT · chart · CAL · RISK · THESES · TRACK. */
  view: string | null;
  thesis_id?: string;
  date?: string;
  group_id?: string;
  /** Macro release impact (the macro check) — the panel badges it by level. */
  impact?: "high" | "medium" | "low";
  days_until?: number;
  /** Sector / industry-group name in the title (rotation + book-sector checks). */
  sector?: string;
  /** ROT quadrant of that sector (rotation + book-sector checks). */
  quadrant?: "Leading" | "Improving" | "Weakening" | "Lagging";
  /** The sector's ROT row returns — context, never a conflict (rotation only). */
  returns?: SectorReturns | null;
}

/** MKT → STRUCTURE → ROT's return columns for the sector's row: % over 1D · 1W
 *  · 1M · 3M, and 1M vs the benchmark (SPY / SET) in points. */
export interface SectorReturns {
  d1: number | null;
  w1: number | null;
  m1: number | null;
  m3: number | null;
  m1_vs_bench: number | null;
}

export interface PrebuyEvent {
  id: string;
  date: string;
  days_until: number;
  category: "MACRO" | "COMPANY" | "THESIS" | "PORT";
  kind: string;
  title: string;
  impact: string | null;
  estimated?: boolean;
  done?: boolean;
  detail?: string;
  source?: string;
  symbol?: string | null;
}

export interface PrebuyCheck {
  symbol: string;
  /** The index / future the check stands in for (symbol = its fund). */
  proxy_of?: string;
  as_of: string;
  applicable: boolean;
  reason?: string;
  name?: string | null;
  sector?: string | null;
  /** A · B · C, or null while a fact is still loading and nothing conflicts yet. */
  tier: "A" | "B" | "C" | null;
  counts?: { conflict: number; open: number; pass: number; pending: number };
  size_multiplier?: number | null;
  tier_size?: number | null;
  guard?: { light: string; size_multiplier: number; why: string[] } | null;
  checks: PrebuyCheckItem[];
  events: PrebuyEvent[];
  pending: string[];
  errors?: Record<string, string>;
  rules: Record<string, unknown>;
}

/** The symbol CHECK runs on: the fund for an index / future that has one
 *  (`^GSPC` → SPY, lib/index-proxy.ts — the backend resolves the same way),
 *  else the symbol itself. */
export function checkTarget(symbol: string | null | undefined): string | null {
  if (!symbol) return null;
  return proxyFor(symbol) ?? symbol.toUpperCase();
}

/** Indices, FX, crypto, futures with no fund standing in: nothing to check —
 *  same rule as the backend. */
export function checkApplies(symbol: string | null | undefined): boolean {
  const s = checkTarget(symbol);
  if (!s) return false;
  return !(s.startsWith("^") || s.includes("=") || s.endsWith("-USD"));
}

/** The CHECK for the chart symbol — shared by the STRUCTURE panel and the chart
 *  chip (one React Query key, one request). Polls every 4 s while a fact is
 *  still loading (earnings asked of Yahoo behind the request). */
export function usePrebuyCheck(symbol: string | null | undefined, enabled = true) {
  const sym = symbol?.toUpperCase() ?? "";
  return useQuery<PrebuyCheck>({
    queryKey: ["prebuy-check", sym],
    queryFn: async ({ signal }) => {
      const res = await fetch(`/api/prebuy-check/${encodeURIComponent(sym)}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body?.detail ?? `CHECK failed (${res.status})`);
      return body as PrebuyCheck;
    },
    enabled: enabled && !!sym,
    staleTime: 60_000,
    refetchInterval: (q) => ((q.state.data?.pending?.length ?? 0) > 0 ? 4_000 : false),
    retry: 1,
  });
}

/** The symbol's headlines for the tone block — the NEWS → WATCHLIST endpoint. */
export function useSymbolNews(symbol: string | null | undefined, enabled = true) {
  const sym = symbol?.toUpperCase() ?? "";
  return useQuery<{ articles: ToneArticle[]; pending: number }>({
    queryKey: ["prebuy-news", sym],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({
        symbols: sym,
        per_symbol: "20",
        polymarket: "0",
        wait: "6",
      });
      const res = await fetch(`/api/news/watchlist?${qs}`, { signal });
      if (!res.ok) throw new Error(`news ${res.status}`);
      const body = await res.json();
      return { articles: body.articles ?? [], pending: body.pending ?? 0 };
    },
    enabled: enabled && !!sym,
    staleTime: 5 * 60_000,
    refetchInterval: (q) => ((q.state.data?.pending ?? 0) > 0 ? 6_000 : false),
    retry: 1,
  });
}
