"use client";

/**
 * PORT → RISK: the live test of the bad-day number — one forecast written per
 * day by the guard notifier (`var_forecasts`), scored against the next trading
 * day's return of exactly those holdings (/risk/var-backtest). Needs ~30 days
 * before it says anything. One line under ModelTrustBlock's chart (the replay
 * of today's basket); the days themselves behind the ▸.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Colors } from "../helpers";

interface MethodSummary {
  n: number;
  exceptions: number;
  rate_pct: number;
  expected_pct: number;
  kupiec_p: number | null;
  signal: "GREEN" | "YELLOW" | "RED" | "INSUFFICIENT_DATA";
}

interface LiveRow {
  forecast_date: string;
  return_date: string;
  realized_pct: number;
  coverage_pct: number;
  hist: number | null;
  hist_exception: boolean;
  cvar: number | null;
  cvar_exception: boolean;
}

interface LiveData {
  rows: LiveRow[];
  summary: Record<string, MethodSummary>;
  pending: number;
  first_forecast: string | null;
  note?: string;
}

/** Forecasts scored before the live test may be read. */
const ENOUGH_DAYS = 30;

export function VarValidationCard({ accountId, colors }: { accountId: string; colors: Colors }) {
  const [open, setOpen] = useState(false);
  const { data } = useQuery<LiveData>({
    queryKey: ["var-backtest", accountId],
    queryFn: async () => {
      const r = await fetch(
        `/api/v2/portfolio/risk/var-backtest?account_id=${encodeURIComponent(accountId)}`
      );
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    },
    staleTime: 30 * 60_000,
  });
  if (!data) return null;
  const hist = data.summary?.hist;
  const n = data.rows.length;
  return (
    <div className="pt-3 font-mono text-[9px]">
      <button
        type="button"
        aria-pressed={open}
        onClick={() => setOpen((v) => !v)}
        className="text-left text-bb-text-sec"
        title={
          data.first_forecast
            ? `recording since ${data.first_forecast} · ${data.pending} waiting for a result`
            : undefined
        }
      >
        {open ? "▾" : "▸"} Real daily forecasts:{" "}
        {data.first_forecast ? (
          <span className="text-bb-text">
            past the line {hist?.exceptions ?? 0} of {hist?.n ?? 0} days
          </span>
        ) : (
          "none yet"
        )}
        {n < ENOUGH_DAYS && ` · ${ENOUGH_DAYS} days needed before it says anything`}
      </button>
      {open && n > 0 && (
        <div className="grid grid-cols-[repeat(4,auto)] justify-start gap-x-6 gap-y-0.5 pt-1.5 tabular-nums">
          {["FORECAST ON", "RESULT OF", "EXPECTED WITHIN", "ACTUAL"].map((h) => (
            <span key={h} className="text-bb-text-dim">
              {h}
            </span>
          ))}
          {data.rows.slice(0, 8).map((r) => (
            <div key={r.forecast_date} className="contents">
              <span className="text-bb-text-sec">{r.forecast_date}</span>
              <span className="text-bb-text-sec">{r.return_date}</span>
              <span className="text-bb-text">−{(r.hist ?? 0).toFixed(2)}%</span>
              <span
                style={{ color: r.realized_pct >= 0 ? colors.positiveAlt : colors.negativeAlt }}
              >
                {r.realized_pct >= 0 ? "+" : "−"}
                {Math.abs(r.realized_pct).toFixed(2)}%{r.hist_exception ? " past the line" : ""}
                {r.coverage_pct < 99 ? ` (data ${r.coverage_pct}%)` : ""}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
