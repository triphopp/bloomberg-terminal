"use client";
import { useQuery } from "@tanstack/react-query";
import { useAtom } from "jotai";
import { useEffect, useRef, useState } from "react";
import { riskSubTabRequestAtom } from "../../../atoms";
import { apiGet, errorText } from "../../../lib/api";
import { PAGE_COLUMN } from "../constants";
import { type Colors, fundScopeOf } from "../helpers";
import { BearPathPanel, useBearTilt } from "../ui/BearPathPanel";
import { DecisionJournalPanel } from "../ui/DecisionJournalPanel";
import { FactorExposurePanel } from "../ui/FactorExposurePanel";
import { GuardInboxPanel, useGuardInbox } from "../ui/GuardInboxPanel";
import { MarginCard } from "../ui/MarginCard";
import { MonteCarloPanel } from "../ui/MonteCarloPanel";
import { OptionGreeksCard } from "../ui/OptionGreeks";
import { OptionLeverageCard } from "../ui/OptionLeverage";
import { RebalancePanel, useRebalance } from "../ui/RebalancePanel";
import { RiskBudgetPanel, useBudgetScope, useRiskBudget } from "../ui/RiskBudgetPanel";
import { type BacktestDay, ModelTrustBlock, WhoCarriesRiskBlock } from "../ui/RiskDetailBlocks";
import { RiskLinePanel, useRiskLine } from "../ui/RiskLinePanel";
import { type GuardHead, RiskKpis, RiskTodo } from "../ui/RiskSummaryCard";
import { Card } from "../ui/Section";
import { StableSlot } from "../ui/StableSlot";
import { TradeGuardCard } from "../ui/TradeGuardCard";
import { VarValidationCard } from "../ui/VarValidationCard";
import { WhatIfSimPanel } from "../ui/WhatIfSimPanel";
import { useMarginOverview, useMarginStatus } from "../ui/margin";

/**
 * PORT → RISK. Drawn as ANALYTICS is since 2026-12-22 — one column, no boxes, a
 * picture left and its figures right (ui/Section.tsx) — with headings that say
 * the question each block answers.
 *   สรุป         — six figures (RiskKpis) · ต้องจัดการตอนนี้ (unread alerts, TRADE GUARD, what the
 *                  other pages want looked at) · the risk line of every past day · margin · who
 *                  makes the book swing and whether the bad-day figure can be trusted · journal
 *   ปรับสัดส่วน   — REBALANCE · BUDGET: winners grown past their slice, risk against its budget, betas
 *   ลองก่อนทำ    — WHAT-IF: do vs don't, simulated on the real book
 *   ถ้าตลาดแย่    — STRESS: down-tilted paths at 3/5/7/21/42 days, then Monte Carlo
 *   ออปชัน       — how many times over the options carry (NAV, and the money in them) · greeks
 * Every block that loads sits in a StableSlot: the page must not move while its
 * five requests answer one by one. A new block gets one too.
 * Another component asks for a page through riskSubTabRequestAtom ("exposure",
 * the old BUDGET · FACTOR id, opens ปรับสัดส่วน).
 */
type SubTab = "summary" | "rebalance" | "whatif" | "mc" | "options";
/** The old BUDGET · FACTOR page lives inside REBALANCE · BUDGET now. */
const pageOf = (t: SubTab | "exposure"): SubTab => (t === "exposure" ? "rebalance" : t);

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
  // Start on the requested page (alert link → REBALANCE) rather than flipping
  // to it in an effect, which would mount the summary for one throwaway render.
  const [subRequest, setSubRequest] = useAtom(riskSubTabRequestAtom);
  const [subTab, setSubTab] = useState<SubTab>(() => (subRequest ? pageOf(subRequest) : "summary"));
  const [journalOpen, setJournalOpen] = useState(false);
  // WHAT-IF mounts on first visit and then stays mounted (hidden), so ticks
  // and typed quantities survive a trip to another sub-tab.
  const [whatIfSeen, setWhatIfSeen] = useState(subRequest === "whatif");
  useEffect(() => {
    if (!subRequest) return;
    if (subRequest === "whatif") setWhatIfSeen(true);
    setSubTab(pageOf(subRequest));
    setSubRequest(null);
  }, [subRequest, setSubRequest]);
  const [bearTilt, setBearTilt] = useBearTilt();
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
  const [simFocus, setSimFocus] = useState(0);
  const rebal = useRebalance(accountId);
  const [budgetScope, setBudgetScope] = useBudgetScope();
  const budget = useRiskBudget(accountId, currency, budgetScope);
  const go = (target: SubTab | "exposure") => {
    const t = pageOf(target);
    if (t === "whatif") setWhatIfSeen(true);
    setSubTab(t);
  };
  /** The methods (VaR trust, who carries the risk) sit at the foot of the summary page. */
  const goDetail = () => {
    setSubTab("summary");
    requestAnimationFrame(() =>
      detailRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
    );
  };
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
  const trimCount = rebal.data?.counts.TRIM ?? 0;
  const overBudget = (budget.data?.counts.OVER ?? 0) + (budget.data?.vol.status === "OVER" ? 1 : 0);
  const SUB_TABS: {
    id: SubTab;
    label: string;
    title: string;
    badge?: number;
    badgeTitle?: string;
  }[] = [
    { id: "summary", label: "สรุป", title: "ต้องทำอะไรตอนนี้ และพอร์ตเสี่ยงแค่ไหน" },
    {
      id: "rebalance",
      label: "ปรับสัดส่วน",
      title: "REBALANCE · BUDGET — ตัวที่โตเกินสัดส่วน งบความเสี่ยงของแต่ละกอง และพอร์ตเดิมพันกับอะไร",
      badge: trimCount + overBudget,
      badgeTitle: `ขายทำกำไรได้ ${trimCount} · ใช้ความเสี่ยงเกินงบ ${overBudget}`,
    },
    { id: "whatif", label: "ลองก่อนทำ", title: "WHAT-IF — จำลองซื้อขายก่อนลงมือจริง" },
    { id: "mc", label: "ถ้าตลาดแย่", title: "STRESS — พอร์ตนี้ในขาลง และ Monte Carlo" },
    { id: "options", label: "ออปชัน", title: "OPTIONS — greeks ของออปชันที่ถือ" },
  ];

  const fund = !!fundScopeOf(accountId);
  // The list waits for everything written into it, so it appears once, whole.
  const todoReady =
    !guardQ.isPending &&
    !metricsQ.isPending &&
    !lineQ.isPending &&
    !rebal.isPending &&
    !budget.isPending &&
    (fund || !inbox.isLoading);

  return (
    <div className="overflow-y-auto overflow-x-hidden" style={{ maxHeight: "calc(100vh - 220px)" }}>
      <div className={PAGE_COLUMN}>
        {/* Pages — one line that scrolls sideways on a phone. */}
        <div className="-mb-4 flex items-center gap-5 overflow-x-auto">
          {SUB_TABS.map((t) => (
            <button
              aria-pressed={subTab === t.id}
              type="button"
              key={t.id}
              className={`shrink-0 whitespace-nowrap text-[10px] font-bold ${subTab === t.id ? "text-bb-accent" : "text-bb-text-sec"}`}
              title={t.title}
              onClick={() => go(t.id)}
            >
              {t.label}
              {!!t.badge && (
                <span
                  className={`ml-1 ${overBudget > 0 ? "text-bb-down-soft" : "text-bb-up-soft"}`}
                  title={t.badgeTitle}
                >
                  {t.badge}
                </span>
              )}
            </button>
          ))}
        </div>

        {subTab === "summary" && (
          <>
            <StableSlot id="risk-kpis" ready={!guardQ.isPending && !lineQ.isPending} fallback={88}>
              <RiskKpis
                accountId={accountId}
                line={lineQ.data}
                guard={guardQ.data}
                colors={colors}
              />
            </StableSlot>

            <StableSlot id={`risk-guard-${accountId}`} ready={todoReady} fallback={500}>
              {todoReady ? (
                <TradeGuardCard
                  accountId={accountId}
                  currency={currency}
                  colors={colors}
                  // Alerts are about the personal book (guard_scheduler walks it).
                  before={!fund && <GuardInboxPanel colors={colors} onOpen={go} />}
                  after={
                    <RiskTodo
                      metrics={metricsQ.data}
                      line={lineQ.data}
                      rebal={rebal.data}
                      budgetOver={overBudget}
                      sym={sym}
                      onGo={(t) => (t === "detail" ? goDetail() : go(t))}
                    />
                  }
                />
              ) : (
                <Card title="ต้องจัดการตอนนี้" colors={colors}>
                  <span className="text-[10px] text-bb-text-sec">กำลังตรวจกติกา…</span>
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
              {metrics ? (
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
                  <Card title="ตัวไหนทำให้พอร์ตแกว่ง" colors={colors}>
                    <span className="text-[10px] text-bb-down-soft">
                      โหลดไม่ได้ — {errorText(metricsQ.error)}{" "}
                    </span>
                    <button
                      type="button"
                      onClick={() => metricsQ.refetch()}
                      className="text-[10px] text-bb-accent"
                    >
                      ลองใหม่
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
                {journalOpen ? "▾" : "▸"} บันทึกการตัดสินใจที่ผ่านมา (ตัดขาดทุน / ปรับสัดส่วน)
              </button>
              {journalOpen && <DecisionJournalPanel accountId={accountId} colors={colors} />}
            </div>
          </>
        )}

        {subTab === "rebalance" && (
          <>
            <RebalancePanel
              accountId={accountId}
              colors={colors}
              onSimulate={() => {
                setSimFocus((n) => n + 1);
                go("whatif");
              }}
            />
            <RiskBudgetPanel
              accountId={accountId}
              currency={currency}
              colors={colors}
              scope={budgetScope}
              onScope={setBudgetScope}
            />
            <FactorExposurePanel accountId={accountId} currency={currency} colors={colors} />
          </>
        )}

        {whatIfSeen && (
          <div style={{ display: subTab === "whatif" ? undefined : "none" }}>
            <WhatIfSimPanel
              accountId={accountId}
              colors={colors}
              erc={metrics?.trim_signals}
              rebalance={rebal.data?.trades}
              focus={simFocus}
            />
          </div>
        )}

        {subTab === "mc" && (
          <>
            <BearPathPanel
              accountId={accountId}
              currency={currency}
              colors={colors}
              tilt={bearTilt}
              onTilt={setBearTilt}
            />
            <MonteCarloPanel accountId={accountId} currency={currency} colors={colors} />
          </>
        )}
        {subTab === "options" && (
          <>
            <OptionLeverageCard accountId={accountId} currency={currency} colors={colors} />
            <OptionGreeksCard accountId={accountId} currency={currency} colors={colors} />
          </>
        )}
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
