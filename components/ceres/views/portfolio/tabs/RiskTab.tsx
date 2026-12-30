"use client";
import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { apiGet, errorText } from "../../../lib/api";
import { PAGE_COLUMN } from "../constants";
import { type Colors, fundScopeOf } from "../helpers";
import { portfolioQueries } from "../queries";
import { DecisionJournalPanel } from "../ui/DecisionJournalPanel";
import { GuardInboxPanel, useGuardInbox } from "../ui/GuardInboxPanel";
import { MarginCard } from "../ui/MarginCard";
import { useRebalance } from "../ui/RebalancePanel";
import { type BacktestDay, ModelTrustBlock, WhoCarriesRiskBlock } from "../ui/RiskDetailBlocks";
import { RiskLinePanel, useRiskLine } from "../ui/RiskLinePanel";
import { type GuardHead, HoldAheadLine, RiskKpis, RiskTodo } from "../ui/RiskSummaryCard";
import { Card } from "../ui/Section";
import { StableSlot } from "../ui/StableSlot";
import { TradeGuardCard } from "../ui/TradeGuardCard";
import { VarValidationCard } from "../ui/VarValidationCard";
import { useMarginOverview, useMarginStatus } from "../ui/margin";

/**
 * PORT → RISK, one page (2026-12-27). Drawn as ANALYTICS is since 2026-12-22 — one
 * column, no boxes, a picture left and its figures right (ui/Section.tsx) — with
 * headings that say the question each block answers:
 *   six figures (RiskKpis) and where the book stands in 3 months if left alone ·
 *   NEEDS ACTION (unread alerts, TRADE GUARD on stocks and options, winners past
 *   their slice) · the risk line of every past day · margin · who makes the book swing
 *   and whether the bad-day figure can be trusted · journal
 * Rebalance, what-if, stress and options were pages beside it until then: hardly
 * opened, the simulator left the options out, and the down-tilted paths let a call lose
 * more than its premium. Their panels are still in ui/ (RebalancePanel, RiskBudgetPanel,
 * FactorExposurePanel, WhatIfSimPanel, BearPathPanel, MonteCarloPanel, OptionLeverageCard,
 * OptionGreeksCard) and their routes still answer; nothing draws them.
 * Every block that loads sits in a StableSlot: the page must not move while its
 * requests answer one by one. A new block gets one too.
 */

interface RiskMetrics {
  portfolio_value: number;
  n_positions: number;
  lookback_days: number;
  confidence: number;
  // Legacy Gaussian VaR (reference)
  var_parametric_pct: number;
  var_parametric_amount: number;
  var_historical_pct: number;
  var_historical_amount: number;
  // Historical CVaR (Basel IV standard)
  cvar_pct: number;
  cvar_amount: number;
  // Cornish-Fisher VaR (fat-tail adjusted)
  var_cf_pct: number;
  var_cf_amount: number;
  // Monte Carlo CVaR
  cvar_mc_pct: number;
  cvar_mc_amount: number;
  // Stressed CVaR (stressed covariance)
  cvar_stressed_pct: number;
  cvar_stressed_amount: number;
  // Bootstrap CI on historical CVaR (90%)
  cvar_ci_lo: number;
  cvar_ci_hi: number;
  cvar_ci_width_ratio: number;
  // Ensemble
  ensemble_signal: "STABLE" | "FAT_TAIL_RISK" | "CORRELATION_RISK";
  ensemble_conservative_pct: number;
  ensemble_conservative_amount: number;
  // Backtest
  var_backtest_exceptions: number;
  var_backtest_rate: number;
  var_backtest_signal: "GREEN" | "YELLOW" | "RED" | "INSUFFICIENT_DATA";
  /** Out-of-sample days scored (rolling window) — 2026-09-29. */
  var_backtest_obs?: number;
  var_backtest_method?: string;
  /** The days behind the rolling test: return vs that day's VaR line. */
  var_backtest_series?: BacktestDay[];
  // NAV basis — 2026-09-29
  nav_value?: number;
  cash_value?: number;
  gross_exposure_pct?: number | null;
  net_exposure_pct?: number | null;
  short_value?: number;
  option_delta_value?: number;
  // Vol regime
  vol_regime: "CALM" | "ELEVATED" | "STRESSED" | "UNKNOWN";
  volatility_daily_pct: number;
  volatility_annual_pct: number;
  max_drawdown_pct: number;
  current_drawdown_pct: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  calmar_ratio: number;
  diversification_ratio: number;
  effective_n: number;
  herfindahl_index: number;
  risk_score: number;
  /** Holdings left out and why; with no `assets` it is why there are no figures. */
  excluded_symbols?: { symbol: string; reason: string }[];
  assets: {
    symbol: string;
    weight_pct: number;
    risk_contribution_pct: number;
    volatility_annual: number;
    var_contribution: number;
  }[];
  correlation_matrix: { symbols: string[]; matrix: number[][] };
  trim_signals: {
    symbol: string;
    action: "TRIM" | "BUY";
    reason: string;
    excess_rc_pct: number;
    suggested_trim_pct: number;
    current_shares: number | null;
    shares_to_trim: number | null;
    trim_value: number | null;
    trim_pnl: number | null;
    trim_pnl_pct: number | null;
    avg_entry_price: number | null;
    shares_to_buy: number | null;
    buy_value: number | null;
    current_price: number | null;
  }[];
  // Breach checker — the last COMPLETED daily bar, not the live day
  today_return_pct: number;
  last_return_date?: string | null;
  breach_hist: boolean;
  breach_cf: boolean;
  breach_mc: boolean;
  kupiec_pvalue: number;
  kupiec_pass: boolean;
  account_breakdown?: Record<
    string,
    {
      portfolio_value: number;
      var_parametric_pct: number;
      cvar_pct: number;
      volatility_annual_pct: number;
      max_drawdown_pct: number;
      sharpe_ratio: number;
      risk_score: number;
      n_positions: number;
    }
  >;
}

export function RiskTab({
  accountId,
  currency,
  colors,
}: {
  accountId: string;
  currency: "THB" | "USD";
  colors: Colors;
}) {
  const [journalOpen, setJournalOpen] = useState(false);
  // The live day (price vs previous close). Same key as TradeGuardCard, so the
  // summary card and the guard card read one request.
  const guardQ = useQuery<GuardHead>({
    queryKey: ["risk-guard", accountId, currency],
    queryFn: async () => {
      const qs = new URLSearchParams({ base_currency: currency });
      if (accountId !== "all") qs.set("account_id", accountId);
      const r = await fetch(`/api/v2/portfolio/risk/guard?${qs}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    },
    staleTime: 60_000,
    gcTime: 60 * 60_000,
    refetchInterval: 5 * 60_000,
  });
  const detailRef = useRef<HTMLDivElement>(null);
  const rebal = useRebalance(accountId);
  // Kept an hour after the tab is left: coming back shows the last answer at
  // once and refreshes behind it.
  const metricsQ = useQuery<RiskMetrics>({
    queryKey: ["risk-metrics", accountId, currency],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams({
        confidence: "0.95",
        lookback: "252",
        base_currency: currency,
      });
      if (accountId !== "all") qs.set("account_id", accountId);
      return apiGet<RiskMetrics>(`/api/v2/portfolio/risk/metrics?${qs}`, signal);
    },
    staleTime: 60_000,
    gcTime: 60 * 60_000,
  });
  const metrics = metricsQ.data ?? null;
  const lineQ = useRiskLine(accountId);
  const inbox = useGuardInbox();
  const sym = currency === "THB" ? "฿" : "$";

  const fund = !!fundScopeOf(accountId);
  // Read by RiskKpis (useBorrowed), which leaves NET EQUITY out when nothing is owed.
  const loansQ = useQuery({ ...portfolioQueries.loans(), enabled: accountId === "all" });
  const failed = [
    { what: "loans (NET EQUITY is left out above)", error: loansQ.data ? null : loansQ.error },
    { what: "winners past their slice", error: rebal.data ? null : rebal.error },
    { what: "risk against your usual", error: lineQ.data ? null : lineQ.error },
    { what: "the last close against what was expected", error: metrics ? null : metricsQ.error },
  ].filter((f) => f.error);
  // The list waits for everything written into it, so it appears once, whole.
  const todoReady =
    !guardQ.isPending &&
    !metricsQ.isPending &&
    !lineQ.isPending &&
    !rebal.isPending &&
    (fund || !inbox.isLoading);

  return (
    <div className="overflow-y-auto overflow-x-hidden" style={{ maxHeight: "calc(100vh - 220px)" }}>
      <div className={PAGE_COLUMN}>
        <StableSlot id="risk-kpis" ready={!guardQ.isPending && !lineQ.isPending} fallback={88}>
          <RiskKpis accountId={accountId} line={lineQ.data} guard={guardQ.data} colors={colors} />
        </StableSlot>
        <HoldAheadLine accountId={accountId} currency={currency} />

        <StableSlot id={`risk-guard-${accountId}`} ready={todoReady} fallback={500}>
          {todoReady ? (
            <TradeGuardCard
              accountId={accountId}
              currency={currency}
              colors={colors}
              // Alerts are about the personal book (guard_scheduler walks it).
              before={!fund && <GuardInboxPanel colors={colors} />}
              after={
                <RiskTodo
                  accountId={accountId}
                  metrics={metricsQ.data}
                  line={lineQ.data}
                  rebal={rebal.data}
                  failed={failed}
                  sym={sym}
                  onDetail={() =>
                    detailRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
                  }
                />
              }
            />
          ) : (
            <Card title="NEEDS ACTION" colors={colors}>
              <span className="text-[10px] text-bb-text-sec">Checking the rules…</span>
            </Card>
          )}
        </StableSlot>

        {/* What the book carried on each past day, and after gains / below
                the peak (house money, break-even). Always THB. */}
        <StableSlot id="risk-line" ready={!lineQ.isPending} fallback={520}>
          <RiskLinePanel accountId={accountId} colors={colors} sym="฿" />
        </StableSlot>

        {/* Margin is kept per account and its overview lists the personal
                accounts: a fund's book has neither yet. */}
        {!fund && <MarginSlot accountId={accountId} colors={colors} />}

        <StableSlot id="risk-detail" ready={!metricsQ.isPending} fallback={300}>
          {metrics && !metrics.assets.length && metrics.excluded_symbols?.length ? (
            <Card title="WHAT MOVES THE BOOK" colors={colors}>
              <span className="text-[10px] text-bb-down-soft">
                Could not be worked out —{" "}
                {[...new Set(metrics.excluded_symbols.map((e) => e.reason))].join(", ")} (
                {metrics.excluded_symbols.map((e) => e.symbol).join(", ")}){" "}
              </span>
              <button
                type="button"
                onClick={() => metricsQ.refetch()}
                className="text-[10px] text-bb-accent"
              >
                RETRY
              </button>
            </Card>
          ) : metrics ? (
            <div
              ref={detailRef}
              className="grid grid-cols-1 lg:grid-cols-2 gap-x-10 gap-y-9 items-start"
            >
              <WhoCarriesRiskBlock assets={metrics.assets} colors={colors} />
              <ModelTrustBlock
                series={metrics.var_backtest_series}
                rolling={{
                  exceptions: metrics.var_backtest_exceptions,
                  obs: metrics.var_backtest_obs,
                  rate: metrics.var_backtest_rate,
                  signal: metrics.var_backtest_signal,
                  kupiec: metrics.kupiec_pvalue,
                }}
                confidence={metrics.confidence}
                colors={colors}
              >
                <VarValidationCard accountId={accountId} colors={colors} />
              </ModelTrustBlock>
            </div>
          ) : (
            metricsQ.error && (
              <Card title="WHAT MOVES THE BOOK" colors={colors}>
                <span className="text-[10px] text-bb-down-soft">
                  Could not load — {errorText(metricsQ.error)}{" "}
                </span>
                <button
                  type="button"
                  onClick={() => metricsQ.refetch()}
                  className="text-[10px] text-bb-accent"
                >
                  RETRY
                </button>
              </Card>
            )
          )}
        </StableSlot>

        <div>
          <button
            type="button"
            aria-pressed={journalOpen}
            onClick={() => setJournalOpen((o) => !o)}
            className="pb-3 font-mono text-[9px] text-bb-text-sec"
          >
            {journalOpen ? "▾" : "▸"} DECISION JOURNAL (stops / take-profit)
          </button>
          {journalOpen && <DecisionJournalPanel accountId={accountId} colors={colors} />}
        </div>
      </div>
    </div>
  );
}

/** The margin card with its room held; an account off margin leaves no gap. */
function MarginSlot({ accountId, colors }: { accountId: string; colors: Colors }) {
  const overview = useMarginOverview();
  const status = useMarginStatus("port", accountId);
  const ready = accountId === "all" ? !overview.isPending : !status.isPending;
  return (
    <StableSlot id={`risk-margin-${accountId}`} ready={ready}>
      <MarginCard scope="port" accountId={accountId} colors={colors} />
    </StableSlot>
  );
}
