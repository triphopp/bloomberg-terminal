"use client";

/**
 * PORT → RISK: one traffic light for a fast-turnover book.
 *
 * Every open long gets a stop without the user typing one (manual S/L wins;
 * else 2×ATR14 at the entry date, clamped 5–12%), plus a time stop, a 10%
 * size cap and a 25% sector cap. Book level: day loss, REAL-NAV drawdown
 * (−5% half size, −10% stop) and a losing streak. The card says WHAT TO DO;
 * HOLD records a "hold anyway" with a reason, a review date and a floor (drops
 * the line to grey until either ends it), and the REPORT shows whether
 * following the rules has paid, in R-multiples.
 *
 * Layout (2026-12-22, an ANALYTICS section): left, the actions on one grid
 * (● · rule · symbol · three readings · next step · buttons), what is held on
 * purpose folded; right, each rule as a bar of how much of its limit is used.
 * Open options are judged too (2026-12-27): one line per lot past the per-name cap or near
 * expiry — its size as shares, days left, what it can still lose.
 * Backend: /api/v2/portfolio/risk/guard[/override|/report] (backend/trade_guard.py).
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useOpenPortOptions } from "../../../alerts/useOpenPortOptions";

import { ANALYTICS_SIDE_COLS } from "../constants";
import type { Colors } from "../helpers";
import { fmtAmt, fmtPx } from "../helpers";
import { NumInput } from "./NumInput";
import { Card, LedgerRow } from "./Section";
import { daysUntil, reviewChoices, reviewDay } from "./hold-review";

type Light = "GREEN" | "YELLOW" | "RED";

interface GuardOverride {
  id: string;
  codes: string[];
  reason: string;
  created_at: string;
  /** Effective review date (stored, or created_at + hold_review_days). */
  review_on: string | null;
  floor_price: number | null;
  /** False once the review date passed or price broke the floor. */
  active: boolean;
  ended: "REVIEW" | "FLOOR" | null;
}

interface GuardScan {
  state: "OK" | "STARTING" | "ERROR" | "STALE" | "OFF";
  last_ok_at: string | null;
  last_error: string | null;
}

interface GuardAction {
  level: "RED" | "YELLOW" | "INFO";
  code: string;
  symbol: string | null;
  text: string;
  account_id?: string;
  yf_symbol?: string;
  first_entry?: string;
  override_id?: string;
  sector?: string;
  weight_pct?: number;
  option_id?: string;
}

/** An open option lot against its rules (trade_guard.option_rows). */
interface GuardOption {
  id: string;
  symbol: string;
  /** "465.00C 2027-01-15" */
  contract: string;
  /** The shares it stands for, % of NAV, signed; null without a delta. */
  size_pct: number | null;
  days_left: number;
  /** What a bought lot is worth now; null for a sold one. */
  max_loss: number | null;
  flags: string[];
}

interface GuardRow {
  account_id: string;
  symbol: string;
  yf_symbol: string;
  currency: string;
  sector: string;
  strategy: string | null;
  first_entry: string;
  entry_price: number;
  price: number;
  stop: number;
  stop_distance_pct: number;
  stop_source: "MANUAL" | "ATR" | "DEFAULT";
  atr_pct: number | null;
  return_pct: number;
  to_stop_pct: number | null;
  days_held: number | null;
  weight_pct: number;
  risk_to_stop: number;
  flags: string[];
  override: GuardOverride | null;
  /** Proposed HOLD floor: one R below the stop or below today's price. */
  hold_floor_default: number;
}

interface GuardData {
  light: Light;
  actions: GuardAction[];
  positions: GuardRow[];
  options: GuardOption[];
  invested_value: number;
  cash_value: number | null;
  nav_value: number | null;
  day_pnl_pct: number | null;
  nav_drawdown_pct: number | null;
  loss_streak: number;
  size_multiplier: number;
  size_multiplier_why: string[];
  heat_value: number;
  heat_pct: number | null;
  counts: Record<string, number>;
  skipped: { symbol: string; reason: string }[];
  atr_pending: string[];
  base_currency: string;
  rules: Record<string, number>;
  scan?: GuardScan;
}

interface StopPlan {
  dry_run: boolean;
  lots: number;
  backup?: string;
  plan: {
    symbol: string;
    stop: number;
    stop_distance_pct: number;
    below_stop: boolean;
    lot_ids: string[];
  }[];
  skipped: { symbol: string; reason: string }[];
}

interface RStats {
  n: number;
  win_pct: number | null;
  avg_return_pct: number | null;
  expectancy_r: number | null;
  avg_win_r: number | null;
  avg_loss_r: number | null;
}

interface ReportTrade {
  symbol: string;
  strategy: string | null;
  date_entry: string;
  date_exit: string;
  days_held: number | null;
  return_pct: number;
  stop_distance_pct: number;
  r: number;
  breaks: string[];
  overridden: boolean;
  mae_pct: number | null;
  mfe_pct: number | null;
  cf_return_pct: number | null;
  cf_stopped: boolean;
  entry_mismatch: boolean;
}

interface CfStats {
  n: number;
  actual_avg_pct?: number;
  stop_avg_pct?: number;
  actual_sum_pct?: number;
  stop_sum_pct?: number;
  actual_win_pct?: number;
  stop_win_pct?: number;
  actual_worst_pct?: number;
  stop_worst_pct?: number;
  stopped_pct?: number;
  winners_cut?: number;
  losses_saved?: number;
}

interface GuardReport {
  summary: RStats;
  followed: RStats;
  broke: RStats;
  overridden: RStats;
  capped_expectancy_r: number | null;
  break_counts: Record<string, number>;
  manual_stop_pct: number | null;
  monthly: (RStats & { month: string; breaks: number })[];
  by_strategy: (RStats & { strategy: string; breaks: number })[];
  worst: ReportTrade[];
  atr_pending: string[];
  counterfactual?: CfStats & {
    coverage_pct: number;
    entry_mismatch: { symbol: string; date_entry: string; return_pct: number }[];
  };
  sweep?: (CfStats & { kind: "pct" | "atr"; value: number })[];
}

const LIGHT_COLOR: Record<Light, string> = {
  GREEN: "#00C853",
  YELLOW: "#FFB300",
  RED: "#FF4444",
};

const LEVEL_COLOR: Record<GuardAction["level"], string> = {
  RED: "#FF4444",
  YELLOW: "#FFB300",
  INFO: "#666666",
};

const LIGHT_LABEL: Record<Light, string> = {
  GREEN: "OK",
  YELLOW: "CAUTION",
  RED: "NO NEW TRADES — clear the red rows first",
};

const FLAG_COLOR: Record<string, string> = {
  STOP_HIT: "#FF4444",
  NEAR_STOP: "#FFB300",
  TIME: "#FFB300",
  OVERWEIGHT: "#FF8800",
};

/** Codes a HOLD can silence — the per-holding exit signals. */
const HOLDABLE = new Set(["STOP_HIT", "NEAR_STOP", "TIME"]);

/** Short "what to do" per code — the long sentence stays in the row tooltip. */
const NEXT_STEP: Record<string, string> = {
  STOP_HIT: "Sell, or HOLD with a reason",
  NEAR_STOP: "Plan the exit",
  TIME: "Review: sell · HOLD · tag Value/Core",
  OVERWEIGHT: "Trim it",
  SECTOR: "Add nothing in this sector",
  OPTION_SIZE: "Review the size",
  OPTION_EXPIRY: "Close, roll or let it expire",
  DAY_LOSS: "No new trades today",
  DD_STOP: "No new trades · review the book",
  DD_HALF: "New trades at half size",
  STREAK: "Half size until one win",
};

/** Section heading per level — the list reads top-down by urgency. */
const SECTION: Record<GuardAction["level"], string> = {
  RED: "DO NOW",
  YELLOW: "WATCH",
  INFO: "HELD ON PURPOSE",
};

/** What each rule is called on the row — the code itself is in the tooltip. */
const CODE_TEXT: Record<string, string> = {
  STOP_HIT: "Stop hit",
  NEAR_STOP: "Near stop",
  TIME: "Going nowhere",
  OVERWEIGHT: "Too big",
  SECTOR: "Sector too big",
  OPTION_SIZE: "Option too big",
  OPTION_EXPIRY: "Near expiry",
  DAY_LOSS: "Bad day",
  DD_STOP: "Off the peak",
  DD_HALF: "Off the peak",
  STREAK: "Losing streak",
  DATA: "Missing data",
};

const SCAN_LABEL: Record<GuardScan["state"], { text: string; color: string; title: string }> = {
  OK: { text: "ON", color: "#00C853", title: "The notifier is running" },
  STARTING: { text: "STARTING", color: "#888888", title: "The first scan is not due yet" },
  ERROR: { text: "ERROR", color: "#FFB300", title: "The last scan failed — see logs/backend.log" },
  STALE: {
    text: "STALE",
    color: "#FF4444",
    title: "No scan has succeeded for 2 rounds — no STOP HIT alerts until it is back",
  },
  OFF: { text: "OFF", color: "#FF4444", title: "TRADE_GUARD_SCAN_INTERVAL=0 — notifier off" },
};

/** Row grid: ● · rule · symbol · three readings · next step · buttons. */
const ROW_GRID = "8px 92px 76px 116px 92px 132px minmax(120px,1fr) auto";

const fmtR = (r: number | null) => (r == null ? "—" : `${r >= 0 ? "+" : ""}${r.toFixed(2)}R`);

const signed = (v: number | null | undefined, d = 2) =>
  v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`;

interface Reading {
  label: string;
  value: string;
  color?: string;
}

/** The three numbers that decide each line, always in the same three columns. */
function readingsOf(
  a: GuardAction,
  row: GuardRow | undefined,
  d: GuardData,
  sym: string,
  colors: Colors
): Reading[] {
  const opt = optionOf(a, d);
  if (opt)
    return [
      {
        label: "As shares",
        value: opt.size_pct == null ? "—" : `${opt.size_pct.toFixed(2)}%`,
        color: a.code === "OPTION_SIZE" ? LEVEL_COLOR.YELLOW : undefined,
      },
      {
        label: "Days left",
        value: String(opt.days_left),
        color: opt.flags.includes("OPTION_EXPIRY") ? LEVEL_COLOR.YELLOW : undefined,
      },
      {
        label: "Can lose",
        value: opt.max_loss == null ? "sold side" : `${sym}${fmtAmt(opt.max_loss)}`,
      },
    ];
  const tone = (v: number | null | undefined) =>
    v == null ? undefined : v < 0 ? colors.negative : colors.positive;
  switch (a.code) {
    case "STOP_HIT":
    case "NEAR_STOP":
      return row
        ? [
            { label: "Price", value: fmtPx(row.price) },
            { label: "Stop", value: fmtPx(row.stop), color: LEVEL_COLOR.RED },
            {
              label: a.code === "STOP_HIT" ? "Below" : "Away",
              value: signed(row.to_stop_pct),
              color: a.code === "STOP_HIT" ? LEVEL_COLOR.RED : LEVEL_COLOR.YELLOW,
            },
          ]
        : [];
    case "TIME":
      return row
        ? [
            { label: "Days held", value: String(row.days_held ?? "—") },
            { label: "Gain", value: signed(row.return_pct), color: tone(row.return_pct) },
            { label: "Price", value: fmtPx(row.price) },
          ]
        : [];
    case "OVERWEIGHT": {
      if (!row) return [];
      const cap = d.rules.max_weight_pct;
      const trim = ((row.weight_pct - cap) / 100) * d.invested_value;
      return [
        { label: "Weight", value: `${row.weight_pct.toFixed(2)}%`, color: FLAG_COLOR.OVERWEIGHT },
        { label: "Cap", value: `${cap}%` },
        { label: "Trim by", value: `${sym}${fmtAmt(Math.max(trim, 0))}` },
      ];
    }
    case "SECTOR":
      return [
        { label: "Weight", value: `${(a.weight_pct ?? 0).toFixed(2)}%`, color: LEVEL_COLOR.YELLOW },
        { label: "Cap", value: `${d.rules.max_sector_pct}%` },
      ];
    case "DAY_LOSS":
      return [
        { label: "Today", value: signed(d.day_pnl_pct, 2), color: tone(d.day_pnl_pct) },
        { label: "Cap", value: `−${d.rules.day_loss_limit_pct}%` },
      ];
    case "DD_STOP":
    case "DD_HALF":
      return [
        { label: "Now", value: signed(d.nav_drawdown_pct), color: tone(d.nav_drawdown_pct) },
        {
          label: "Cap",
          value: `−${a.code === "DD_STOP" ? d.rules.dd_stop_pct : d.rules.dd_half_pct}%`,
        },
        { label: "New trades", value: `×${d.size_multiplier}` },
      ];
    case "STREAK":
      return [
        { label: "Losses", value: String(d.loss_streak) },
        { label: "Cap", value: String(d.rules.loss_streak) },
        { label: "New trades", value: `×${d.size_multiplier}` },
      ];
    default:
      return [];
  }
}

const optionOf = (a: GuardAction, d: GuardData) =>
  a.option_id ? d.options.find((o) => o.id === a.option_id) : undefined;

function subjectOf(a: GuardAction): string {
  if (a.symbol) return a.symbol;
  if (a.code === "SECTOR") return a.sector ?? "SECTOR";
  return "Whole book";
}

/** What to do next, including why a HOLD stopped covering the line. */
function nextOf(a: GuardAction, row: GuardRow | undefined, opt?: GuardOption): string {
  if (opt) return `${opt.contract} · ${NEXT_STEP[a.code] ?? "No IV — size unknown"}`;
  const ov = row?.override;
  if (a.level === "INFO" && ov) {
    const floor = ov.floor_price != null ? ` · floor ${fmtPx(ov.floor_price)}` : "";
    return `HOLD until ${reviewDay(ov.review_on)}${floor} — ${ov.reason || "no reason given"}`;
  }
  if (ov && !ov.active && ov.codes.includes(a.code)) {
    return ov.ended === "REVIEW"
      ? `HOLD ended ${reviewDay(ov.review_on)} → decide again`
      : `Broke the floor ${ov.floor_price != null ? fmtPx(ov.floor_price) : ""} → decide again`;
  }
  if (a.code === "DATA") return a.text.replace(a.symbol ? `${a.symbol} ` : "", "");
  return NEXT_STEP[a.code] ?? a.text;
}

export function TradeGuardCard({
  accountId,
  currency,
  colors,
  before,
  after,
}: {
  accountId: string;
  currency: "THB" | "USD";
  colors: Colors;
  /** Unread alerts, above the list. */
  before?: React.ReactNode;
  /** What the other RISK pages want looked at, under the list. */
  after?: React.ReactNode;
}) {
  const qc = useQueryClient();
  const openOptions = useOpenPortOptions();
  const [showHeld, setShowHeld] = useState(false);
  const [showTable, setShowTable] = useState(false);
  const [showReport, setShowReport] = useState(false);
  const [holding, setHolding] = useState<string | null>(null); // action key being held
  const [reason, setReason] = useState("");
  const [reviewDays, setReviewDays] = useState(14);
  const [floor, setFloor] = useState("");
  const [busy, setBusy] = useState(false);
  const [actErr, setActErr] = useState<string | null>(null);
  const [stopPlan, setStopPlan] = useState<StopPlan | null>(null);

  const queryKey = ["risk-guard", accountId, currency];
  const { data, isLoading, error } = useQuery<GuardData>({
    queryKey,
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

  const report = useQuery<GuardReport>({
    queryKey: ["risk-guard-report", accountId],
    queryFn: async () => {
      const qs = accountId !== "all" ? `?account_id=${encodeURIComponent(accountId)}` : "";
      const r = await fetch(`/api/v2/portfolio/risk/guard/report${qs}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    },
    enabled: showReport,
    staleTime: 15 * 60_000,
  });

  const sym = currency === "THB" ? "฿" : "$";
  const actionKey = (a: GuardAction) => `${a.account_id}|${a.yf_symbol}|${a.first_entry}`;
  const rowOf = (a: GuardAction) =>
    data?.positions.find((p) => p.account_id === a.account_id && p.yf_symbol === a.yf_symbol);

  const openHold = (a: GuardAction, k: string) => {
    const row = rowOf(a);
    // A live HOLD opens with what it says now, so changing one thing keeps the rest.
    const live = a.level === "INFO" ? row?.override : null;
    const floorNow = live ? live.floor_price : row?.hold_floor_default;
    setActErr(null);
    setHolding(k);
    setReason(live?.reason ?? "");
    setReviewDays(daysUntil(live?.review_on) ?? data?.rules.hold_review_days ?? 14);
    setFloor(floorNow ? String(floorNow) : "");
  };

  const submitHold = async (a: GuardAction) => {
    const row = rowOf(a);
    // Hold every exit signal the holding shows now, not only the clicked line —
    // one decision per holding.
    // An edited HOLD also keeps the signals it already covers.
    const kept = a.level === "INFO" ? (row?.override?.codes ?? []) : [];
    const codes = [...new Set([...kept, ...(row?.flags ?? [a.code])])].filter((f) =>
      HOLDABLE.has(f)
    );
    const floorNum = Number.parseFloat(floor);
    setBusy(true);
    setActErr(null);
    try {
      const r = await fetch("/api/v2/portfolio/risk/guard/override", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: a.account_id,
          yf_symbol: a.yf_symbol,
          first_entry: a.first_entry,
          symbol: a.symbol,
          codes: codes.length ? codes : [a.code],
          reason: reason.trim(),
          review_days: reviewDays,
          floor_price: floorNum > 0 ? floorNum : null,
        }),
      });
      const d = await r.json();
      if (!r.ok || d.ok === false) throw new Error(d.error || `HTTP ${r.status}`);
      setHolding(null);
      setReason("");
      await Promise.all([
        qc.invalidateQueries({ queryKey }),
        qc.invalidateQueries({ queryKey: ["risk-decisions"] }),
      ]);
    } catch (e) {
      setActErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const runStops = async (dryRun: boolean) => {
    setBusy(true);
    setActErr(null);
    try {
      const r = await fetch("/api/v2/portfolio/risk/guard/apply-stops", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: accountId !== "all" ? accountId : null,
          dry_run: dryRun,
        }),
      });
      const d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
      setStopPlan(d);
      if (!dryRun) await qc.invalidateQueries({ queryKey: ["risk-guard"] });
    } catch (e) {
      setActErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const undoHold = async (id: string) => {
    setBusy(true);
    setActErr(null);
    try {
      const r = await fetch(`/api/v2/portfolio/risk/guard/override/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      await qc.invalidateQueries({ queryKey });
    } catch (e) {
      setActErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const labelStyle = {
    color: colors.textDimmed,
    fontSize: 8,
    fontWeight: 700,
    letterSpacing: "0.1em",
  } as const;

  const groups = data
    ? (["RED", "YELLOW", "INFO"] as const)
        .map((lv) => ({ lv, items: data.actions.filter((a) => a.level === lv) }))
        .filter((g) => g.items.length > 0)
    : [];

  return (
    <Card
      title="NEEDS ACTION"
      sub="TRADE GUARD · stop-loss and position-size rules"
      colors={colors}
      right={
        data && (
          <span
            className="text-[9px] font-mono font-bold"
            style={{ color: LIGHT_COLOR[data.light] }}
          >
            ● {LIGHT_LABEL[data.light]}
          </span>
        )
      }
      note={data && <RulesNote rules={data.rules} />}
    >
      {isLoading ? (
        <span className="text-[10px] text-bb-text-sec">Checking the rules…</span>
      ) : error || !data ? (
        // The alerts and the other checks have answers of their own.
        <div className="flex flex-col gap-4 font-mono">
          <span className="text-[10px]" style={{ color: colors.negative }}>
            The rules could not be checked — {String(error ?? "no data")}
          </span>
          {before}
          {after}
        </div>
      ) : (
        <div className={ANALYTICS_SIDE_COLS}>
          <div className="min-w-0 flex flex-col gap-4 font-mono">
            {before}
            {groups.length === 0 ? (
              <span style={{ color: colors.textSecondary, fontSize: 10 }}>
                Nothing to do — every holding is above its stop, none has stalled, sizes are within
                the caps
              </span>
            ) : (
              <div className="overflow-x-auto">
                <div
                  className="grid items-baseline gap-x-4 gap-y-1"
                  style={{ gridTemplateColumns: ROW_GRID, fontSize: 10, minWidth: 700 }}
                >
                  {groups.map((g) => (
                    <div key={g.lv} className="contents">
                      <div
                        className="pt-2 pb-1 text-[9px]"
                        style={{ gridColumn: "1 / -1", color: LEVEL_COLOR[g.lv] }}
                      >
                        {g.lv === "INFO" ? (
                          <button
                            type="button"
                            aria-pressed={showHeld}
                            onClick={() => setShowHeld((v) => !v)}
                            className="text-bb-text-sec"
                          >
                            {showHeld ? "▾" : "▸"} {SECTION[g.lv]} {g.items.length}
                            {!showHeld && (
                              <span className="text-bb-text-dim">
                                {" "}
                                · {g.items.map(subjectOf).join(" · ")}
                              </span>
                            )}
                          </button>
                        ) : (
                          `${SECTION[g.lv]} ${g.items.length}`
                        )}
                      </div>
                      {(g.lv === "INFO" && !showHeld ? [] : g.items).map((a, i) => {
                        const k = a.yf_symbol ? actionKey(a) : null;
                        const row = a.yf_symbol ? rowOf(a) : undefined;
                        const canHold = HOLDABLE.has(a.code) && !!k;
                        const readings = readingsOf(a, row, data, sym, colors);
                        const dim = a.level === "INFO";
                        const until = dim ? row?.override?.review_on : null;
                        const daysLeft = daysUntil(until);
                        return (
                          <div key={`${a.code}-${a.symbol}-${a.sector}-${i}`} className="contents">
                            <span style={{ color: LEVEL_COLOR[a.level] }}>●</span>
                            <span
                              className={`whitespace-nowrap ${dim ? "text-bb-text-sec" : "text-bb-text"}`}
                              title={a.code}
                            >
                              {CODE_TEXT[a.code] ?? a.code}
                            </span>
                            <span
                              className="font-bold truncate"
                              style={{ color: dim ? colors.textSecondary : colors.text }}
                            >
                              {subjectOf(a)}
                            </span>
                            {[0, 1, 2].map((n) => {
                              const r = readings[n];
                              return (
                                <span
                                  key={n}
                                  className="flex justify-between gap-1 tabular-nums whitespace-nowrap"
                                >
                                  {r && (
                                    <>
                                      <span className="text-[9px] text-bb-text-dim">{r.label}</span>
                                      <span
                                        style={{
                                          color: dim
                                            ? colors.textSecondary
                                            : (r.color ?? colors.text),
                                        }}
                                      >
                                        {r.value}
                                      </span>
                                    </>
                                  )}
                                </span>
                              );
                            })}
                            <span
                              className="truncate"
                              style={{ color: colors.textSecondary }}
                              title={a.text}
                            >
                              {nextOf(a, row, optionOf(a, data))}
                            </span>
                            <span className="text-right whitespace-nowrap" style={{ fontSize: 9 }}>
                              {a.option_id && (
                                <button
                                  type="button"
                                  onClick={openOptions}
                                  className="font-bold text-bb-accent"
                                  title="Open PORT → OPTIONS"
                                >
                                  OPTIONS →
                                </button>
                              )}
                              {canHold && holding !== k && (
                                <button
                                  type="button"
                                  onClick={() => openHold(a, k)}
                                  style={{ color: colors.accent, fontWeight: 700 }}
                                  title={
                                    dim
                                      ? "Change the review date, the reason or the floor — saved as a new decision, the old one stays in the record"
                                      : "Record that you mean to keep it, with a reason, a review date and a floor — it warns again on that day or below the floor"
                                  }
                                >
                                  {dim ? "EDIT" : "HOLD"}
                                </button>
                              )}
                              {dim && a.override_id && (
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => a.override_id && undoHold(a.override_id)}
                                  className="ml-3"
                                  style={{ color: colors.textSecondary }}
                                  title="Undo the HOLD (pressed by mistake) — warnings return"
                                >
                                  UNDO
                                </button>
                              )}
                            </span>
                            {canHold && holding === k && (
                              <div
                                className="flex items-baseline gap-3 flex-wrap py-1 pl-4"
                                style={{ gridColumn: "1 / -1", fontSize: 9 }}
                              >
                                <input
                                  // biome-ignore lint/a11y/noAutofocus: opened by an explicit click
                                  autoFocus
                                  value={reason}
                                  onChange={(e) => setReason(e.target.value)}
                                  onKeyDown={(e) => {
                                    if (e.key === "Enter" && reason.trim()) submitHold(a);
                                    if (e.key === "Escape") setHolding(null);
                                  }}
                                  placeholder="Why keep it (required)"
                                  className="px-1 flex-1"
                                  style={{
                                    minWidth: 200,
                                    background: "transparent",
                                    color: colors.text,
                                    borderBottom: `1px solid ${colors.border}`,
                                  }}
                                />
                                <label className="flex items-baseline gap-1">
                                  <span style={labelStyle}>REVIEW</span>
                                  <select
                                    value={reviewDays}
                                    onChange={(e) => setReviewDays(Number(e.target.value))}
                                    style={{ color: colors.text, fontSize: 9 }}
                                  >
                                    {daysLeft != null && (
                                      <option value={daysLeft}>keep {reviewDay(until)}</option>
                                    )}
                                    {reviewChoices().map((c) => (
                                      <option key={c.days} value={c.days}>
                                        {c.label}
                                      </option>
                                    ))}
                                  </select>
                                </label>
                                <span
                                  className="flex items-baseline gap-1"
                                  title="At this price the HOLD ends and the red warning returns — default = 1R below the price now"
                                >
                                  <span style={labelStyle}>FLOOR</span>
                                  <NumInput
                                    aria-label="HOLD floor price"
                                    value={floor}
                                    onChange={(e) => setFloor(e.target.value)}
                                    className="px-1 tabular-nums"
                                    style={{
                                      width: 84,
                                      background: "transparent",
                                      color: colors.text,
                                      borderBottom: `1px solid ${colors.border}`,
                                    }}
                                  />
                                </span>
                                <button
                                  type="button"
                                  disabled={busy || !reason.trim()}
                                  onClick={() => submitHold(a)}
                                  style={{
                                    color: reason.trim() ? colors.accent : colors.textDimmed,
                                    fontWeight: 700,
                                  }}
                                >
                                  SAVE
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setHolding(null)}
                                  style={{ color: colors.textSecondary }}
                                >
                                  CANCEL
                                </button>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  ))}
                </div>
              </div>
            )}
            {actErr && <span style={{ color: colors.negative, fontSize: 9 }}>{actErr}</span>}

            <div className="flex items-baseline gap-5 flex-wrap text-[9px]">
              <button
                aria-pressed={showTable}
                type="button"
                onClick={() => setShowTable((v) => !v)}
                style={{ color: colors.accent }}
              >
                {showTable ? "▾" : "▸"} ALL STOPS {data.positions.length}
              </button>
              <button
                aria-pressed={showReport}
                type="button"
                onClick={() => setShowReport((v) => !v)}
                style={{ color: colors.accent }}
              >
                {showReport ? "▾" : "▸"} RESULTS OF FOLLOWING THE RULES
              </button>
              {(data.counts.manual_stops ?? 0) < (data.counts.positions ?? 0) && !stopPlan && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => runStops(true)}
                  style={{ color: colors.accent }}
                  title="Write the automatic (ATR) stop into S/L of lots that have none — review the list before confirming"
                >
                  WRITE MISSING STOPS
                </button>
              )}
              <span className="ml-auto tabular-nums" style={{ color: colors.textSecondary }}>
                Stops set {data.counts.manual_stops ?? 0}/{data.counts.positions ?? 0}
                {data.atr_pending.length > 0 && (
                  <span
                    style={{ color: "#B06000" }}
                    title="Price history still loading — an 8% stop is used for now"
                  >
                    {" · "}ATR pending {data.atr_pending.join(", ")}
                  </span>
                )}
                {data.skipped.some((s) => s.symbol === "OPTIONS") && (
                  <span role="alert" className="text-bb-warn">
                    {" · "}Options not judged: they could not be read
                  </span>
                )}
                {data.skipped.length > 0 && (
                  <span title={data.skipped.map((s) => `${s.symbol}: ${s.reason}`).join("\n")}>
                    {" · "}skipped {data.skipped.length}
                  </span>
                )}
              </span>
            </div>

            {stopPlan && (
              <div
                className="flex flex-col gap-0.5 pt-1"
                style={{ borderTop: `1px solid ${colors.border}`, fontSize: 9 }}
              >
                {stopPlan.dry_run ? (
                  stopPlan.lots === 0 ? (
                    <span style={{ color: colors.textSecondary }}>No lot needs a stop written</span>
                  ) : (
                    <>
                      <span style={{ color: colors.text }}>
                        Will write S/L to {stopPlan.lots} lots ({stopPlan.plan.length} symbols) —
                        the DB is backed up first, lots that have an S/L are left alone:
                      </span>
                      <span className="tabular-nums" style={{ color: colors.textSecondary }}>
                        {stopPlan.plan
                          .map(
                            (p) =>
                              `${p.symbol} ${fmtPx(p.stop)} (−${p.stop_distance_pct.toFixed(2)}%${p.below_stop ? ", already below" : ""})`
                          )
                          .join(" · ")}
                      </span>
                    </>
                  )
                ) : (
                  <span style={{ color: colors.positive }}>
                    S/L written to {stopPlan.lots} lots · backup{" "}
                    {stopPlan.backup?.split(/[\\/]/).pop()}
                  </span>
                )}
                {stopPlan.skipped.length > 0 && (
                  <span style={{ color: colors.textSecondary }}>
                    Skipped: {stopPlan.skipped.map((s) => `${s.symbol} (${s.reason})`).join(", ")}
                  </span>
                )}
                <span className="flex gap-3">
                  {stopPlan.dry_run && stopPlan.lots > 0 && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => runStops(false)}
                      style={{ color: colors.accent }}
                    >
                      CONFIRM WRITE
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setStopPlan(null)}
                    style={{ color: colors.textSecondary }}
                  >
                    {stopPlan.dry_run ? "CANCEL" : "CLOSE"}
                  </button>
                </span>
              </div>
            )}

            {showTable && <StopsTable rows={data.positions} rules={data.rules} colors={colors} />}
            {showReport && (
              <ReportPanel
                data={report.data}
                rules={data.rules}
                loading={report.isLoading}
                error={report.error}
                colors={colors}
              />
            )}

            {after}
          </div>
          <Limits data={data} colors={colors} sym={sym} />
        </div>
      )}
    </Card>
  );
}

/** Each rule as a bar: how much of its limit is used up now. */
function Limits({ data: d, colors, sym }: { data: GuardData; colors: Colors; sym: string }) {
  const big = d.positions.reduce<GuardRow | null>(
    (m, p) => (!m || p.weight_pct > m.weight_pct ? p : m),
    null
  );
  // The engine's order: the largest lot first.
  const opt = d.options.find((o) => o.size_pct != null);
  const sectors = new Map<string, number>();
  for (const p of d.positions)
    sectors.set(p.sector, (sectors.get(p.sector) ?? 0) + Math.max(p.weight_pct, 0));
  const sector = [...sectors].sort((a, b) => b[1] - a[1])[0];
  const R = d.rules;
  const rows: { label: string; now: string; cap: string; used: number; mark?: number }[] = [
    {
      label: "Loss today",
      now: signed(d.day_pnl_pct, 2),
      cap: `−${R.day_loss_limit_pct}%`,
      used: Math.max(0, -(d.day_pnl_pct ?? 0)) / R.day_loss_limit_pct,
    },
    {
      label: "Down from the peak",
      now: signed(d.nav_drawdown_pct),
      cap: `−${R.dd_stop_pct}%`,
      used: Math.max(0, -(d.nav_drawdown_pct ?? 0)) / R.dd_stop_pct,
      mark: R.dd_half_pct / R.dd_stop_pct,
    },
    {
      label: "Losses in a row",
      now: `${d.loss_streak} trades`,
      cap: `${R.loss_streak} trades`,
      used: d.loss_streak / R.loss_streak,
    },
    ...(opt?.size_pct != null
      ? [
          {
            label: `Largest option · ${opt.symbol}`,
            now: `${opt.size_pct.toFixed(2)}%`,
            cap: `${R.max_weight_pct}%`,
            used: Math.abs(opt.size_pct) / R.max_weight_pct,
          },
        ]
      : []),
    ...(big
      ? [
          {
            label: `Largest holding · ${big.symbol}`,
            now: `${big.weight_pct.toFixed(2)}%`,
            cap: `${R.max_weight_pct}%`,
            used: big.weight_pct / R.max_weight_pct,
          },
        ]
      : []),
    ...(sector
      ? [
          {
            label: `Largest sector · ${sector[0]}`,
            now: `${sector[1].toFixed(2)}%`,
            cap: `${R.max_sector_pct}%`,
            used: sector[1] / R.max_sector_pct,
          },
        ]
      : []),
  ];
  return (
    <div className="min-w-0 grid content-start gap-x-10 gap-y-3 font-mono sm:grid-cols-2 xl:grid-cols-1">
      <h4 className="col-span-full text-[9px] text-bb-text-sec">How much of each limit is used</h4>
      {rows.map((r) => (
        <div key={r.label}>
          <div className="flex items-baseline justify-between gap-2 text-[9px]">
            <span className="text-bb-text-sec truncate">{r.label}</span>
            <span className="whitespace-nowrap">
              <b className={r.used >= 1 ? "text-bb-down-soft" : "text-bb-text"}>{r.now}</b>
              <span className="text-bb-text-dim"> / {r.cap}</span>
            </span>
          </div>
          <svg width="100%" height={6} className="block mt-1" aria-hidden="true">
            <rect y={1} width="100%" height={4} rx={1.5} className="fill-bb-border-mid" />
            <rect
              y={1}
              width={`${Math.min(1, r.used) * 100}%`}
              height={4}
              rx={1.5}
              className={
                r.used >= 1
                  ? "fill-bb-down-soft"
                  : r.used >= (r.mark ?? 0.75)
                    ? "fill-bb-warn"
                    : "fill-bb-blue"
              }
            />
            {r.mark != null && (
              <line
                x1={`${r.mark * 100}%`}
                x2={`${r.mark * 100}%`}
                y1={0}
                y2={6}
                className="stroke-bb-text"
                strokeWidth={1}
              />
            )}
          </svg>
        </div>
      ))}
      <div className="pt-1">
        <LedgerRow
          colors={colors}
          rule
          label="Lost if every holding hits its stop"
          value={`${sym}${fmtAmt(d.heat_value)}`}
          title="Further loss from the prices now"
        />
        {d.scan && (
          <LedgerRow
            colors={colors}
            label="Automatic alerts"
            value={SCAN_LABEL[d.scan.state].text}
            color={SCAN_LABEL[d.scan.state].color}
            title={`${SCAN_LABEL[d.scan.state].title}${d.scan.last_ok_at ? `\nLast good scan ${new Date(d.scan.last_ok_at).toLocaleString("en-GB")}` : ""}${d.scan.last_error ? `\n${d.scan.last_error}` : ""}`}
          />
        )}
      </div>
    </div>
  );
}

function RulesNote({ rules: R }: { rules: Record<string, number> }) {
  return (
    <>
      Stop hit: price below your own S/L, or {R.stop_atr_mult}×ATR ({R.stop_min_pct}–
      {R.stop_max_pct}%) when none is set · Going nowhere: held {R.time_stop_days} days or more with
      a gain under {R.time_stop_min_gain_pct}% · Caps: {R.max_weight_pct}% a holding,{" "}
      {R.max_sector_pct}% a sector (of the money in stocks) · Options: counted as the shares they
      move like (delta), netted with the same stock, against the same {R.max_weight_pct}% but of
      NAV, and named with {R.option_expiry_days} days or less to expiry; no effect on the size of
      new trades · A {R.day_loss_limit_pct}% loss in one day: no new trades · Down from the peak:{" "}
      {R.dd_half_pct}% new trades at half size (the tick on the bar), {R.dd_stop_pct}% no new trades
      · {R.loss_streak} losses in a row: half size · A HOLD is reviewed every{" "}
      {R.hold_review_days ?? 14} days · It only warns, it never sends a sell order; a stop hit warns
      again once a day until sold or held · The numbers are not backtested; change them in SETTINGS
    </>
  );
}

function StopsTable({
  rows,
  rules,
  colors,
}: { rows: GuardRow[]; rules: Record<string, number>; colors: Colors }) {
  return (
    <div
      className="grid items-baseline gap-x-3"
      style={{
        gridTemplateColumns: "minmax(60px,1fr) repeat(7, auto) minmax(90px,1.5fr)",
        fontSize: 10,
      }}
    >
      {["SYMBOL", "ENTRY", "LAST", "STOP", "SRC", "P&L", "TO STOP", "DAYS", "FLAGS"].map((h, i) => (
        <span
          key={h}
          style={{
            color: colors.textSecondary,
            fontSize: 8.5,
            textAlign: i && i < 8 ? "right" : "left",
          }}
        >
          {h}
        </span>
      ))}
      {rows.map((r) => (
        <div key={`${r.account_id}-${r.symbol}`} className="contents">
          <span
            style={{ color: colors.text }}
            title={`${r.sector}${r.strategy ? ` · ${r.strategy}` : ""} · ${r.weight_pct.toFixed(2)}% of book${r.override ? `\nHOLD: ${r.override.reason}` : ""}`}
          >
            {r.symbol}
            {r.override && (
              <span style={{ color: colors.textSecondary, fontSize: 8.5 }}> hold</span>
            )}
          </span>
          <span
            className="tabular-nums"
            style={{ textAlign: "right", color: colors.textSecondary }}
          >
            {fmtPx(r.entry_price)}
          </span>
          <span className="tabular-nums" style={{ textAlign: "right", color: colors.text }}>
            {fmtPx(r.price)}
          </span>
          <span className="tabular-nums" style={{ textAlign: "right", color: colors.text }}>
            {fmtPx(r.stop)}
          </span>
          <span
            style={{ textAlign: "right", color: colors.textSecondary, fontSize: 8.5 }}
            title={
              r.stop_source === "ATR"
                ? `${rules.stop_atr_mult}×ATR ${r.atr_pct?.toFixed(2)}% at entry → stop ${r.stop_distance_pct.toFixed(2)}% away`
                : r.stop_source === "MANUAL"
                  ? "your own S/L"
                  : `no price history — ${rules.stop_default_pct}% used`
            }
          >
            {r.stop_source === "MANUAL"
              ? "S/L"
              : r.stop_source === "ATR"
                ? `-${r.stop_distance_pct.toFixed(2)}% away`
                : "8%"}
          </span>
          <span
            className="tabular-nums"
            style={{
              textAlign: "right",
              color: r.return_pct >= 0 ? colors.positive : colors.negative,
            }}
          >
            {r.return_pct >= 0 ? "+" : ""}
            {r.return_pct.toFixed(2)}%
          </span>
          <span className="tabular-nums" style={{ textAlign: "right", color: colors.text }}>
            {r.to_stop_pct == null ? "—" : `${r.to_stop_pct.toFixed(2)}%`}
          </span>
          <span
            className="tabular-nums"
            style={{ textAlign: "right", color: colors.textSecondary }}
          >
            {r.days_held ?? "—"}
          </span>
          <span>
            {r.flags.length === 0 ? (
              <span style={{ color: colors.textSecondary }}>—</span>
            ) : (
              r.flags.map((f) => (
                <span
                  key={f}
                  style={{
                    color: r.override?.codes.includes(f)
                      ? colors.textSecondary
                      : (FLAG_COLOR[f] ?? colors.text),
                    marginRight: 6,
                  }}
                >
                  {f.replace("_", " ")}
                </span>
              ))
            )}
          </span>
        </div>
      ))}
    </div>
  );
}

function StatCell({ label, s, colors }: { label: string; s: RStats; colors: Colors }) {
  return (
    <div className="flex flex-col" style={{ minWidth: 110 }}>
      <span style={{ color: colors.textSecondary, fontSize: 8.5 }}>{label}</span>
      <span
        className="tabular-nums"
        style={{
          color:
            s.expectancy_r == null
              ? colors.textSecondary
              : s.expectancy_r >= 0
                ? colors.positive
                : colors.negative,
          fontSize: 12,
          fontWeight: 700,
        }}
      >
        {fmtR(s.expectancy_r)}
      </span>
      <span className="tabular-nums" style={{ color: colors.textSecondary, fontSize: 8.5 }}>
        n {s.n} · win {s.win_pct == null ? "—" : `${s.win_pct.toFixed(2)}%`}
      </span>
    </div>
  );
}

function ReportPanel({
  data,
  rules,
  loading,
  error,
  colors,
}: {
  data: GuardReport | undefined;
  rules: Record<string, number>;
  loading: boolean;
  error: unknown;
  colors: Colors;
}) {
  if (loading)
    return (
      <span style={{ color: colors.textSecondary, fontSize: 10 }}>
        loading report… (the first time it loads the price history of everything ever traded)
      </span>
    );
  if (error || !data)
    return (
      <span style={{ color: colors.negative, fontSize: 10 }}>
        report unavailable — {String(error ?? "no data")}
      </span>
    );

  const th = (h: string, right = true) => (
    <span
      key={h}
      style={{ color: colors.textSecondary, fontSize: 8.5, textAlign: right ? "right" : "left" }}
    >
      {h}
    </span>
  );
  const num = (v: string, color?: string) => (
    <span className="tabular-nums" style={{ textAlign: "right", color: color ?? colors.text }}>
      {v}
    </span>
  );
  const rColor = (r: number | null) =>
    r == null ? colors.textSecondary : r >= 0 ? colors.positive : colors.negative;

  return (
    <div
      className="flex flex-col gap-2 pt-1"
      style={{ borderTop: `1px solid ${colors.border}`, fontSize: 10 }}
    >
      <span style={{ color: colors.textSecondary, fontSize: 9 }}>
        Closed trades in R (1R = the stop distance the rules would set at entry) · broke the rules =
        lost over 1.5R, or held a loser ≥{rules.time_stop_days} days
      </span>
      <div className="flex gap-4 flex-wrap">
        <StatCell label="All" s={data.summary} colors={colors} />
        <StatCell label="Followed" s={data.followed} colors={colors} />
        <StatCell label="Broke" s={data.broke} colors={colors} />
        {data.overridden.n > 0 && <StatCell label="HOLD" s={data.overridden} colors={colors} />}
        <div className="flex flex-col" style={{ minWidth: 150 }}>
          <span style={{ color: colors.textSecondary, fontSize: 8.5 }}>
            If every trade were cut at −1R
          </span>
          <span
            className="tabular-nums"
            style={{ color: rColor(data.capped_expectancy_r), fontSize: 12, fontWeight: 700 }}
          >
            {fmtR(data.capped_expectancy_r)}
          </span>
          <span style={{ color: colors.textSecondary, fontSize: 8.5 }}>
            upper bound: assumes the stop fills at its price
          </span>
        </div>
      </div>
      <span style={{ color: colors.textSecondary, fontSize: 9 }}>
        Lost past the stop {data.break_counts.LOSS_PAST_STOP ?? 0} · held a loser too long{" "}
        {data.break_counts.HELD_LOSER ?? 0} · own S/L on{" "}
        {data.manual_stop_pct == null ? "—" : `${data.manual_stop_pct.toFixed(2)}%`} of trades
        {data.atr_pending.length > 0 &&
          ` · ATR pending ${data.atr_pending.length} symbols (8% used)`}
      </span>

      {data.counterfactual && data.counterfactual.n > 0 && (
        <CounterfactualBlock
          cf={data.counterfactual}
          sweep={data.sweep ?? []}
          rules={rules}
          colors={colors}
        />
      )}

      <div className="flex gap-6 flex-wrap items-start">
        <div
          className="grid gap-x-3"
          style={{ gridTemplateColumns: "auto repeat(4, auto)", alignItems: "baseline" }}
        >
          {th("MONTH", false)}
          {th("N")}
          {th("WIN")}
          {th("EXP")}
          {th("BREAKS")}
          {data.monthly.slice(0, 12).map((m) => (
            <div key={m.month} className="contents">
              <span style={{ color: colors.text }}>{m.month}</span>
              {num(String(m.n))}
              {num(m.win_pct == null ? "—" : `${m.win_pct.toFixed(2)}%`)}
              {num(fmtR(m.expectancy_r), rColor(m.expectancy_r))}
              {num(String(m.breaks), m.breaks ? "#FFB300" : colors.textSecondary)}
            </div>
          ))}
        </div>

        <div
          className="grid gap-x-3"
          style={{ gridTemplateColumns: "auto repeat(4, auto)", alignItems: "baseline" }}
        >
          {th("STRATEGY", false)}
          {th("N")}
          {th("WIN")}
          {th("EXP")}
          {th("BREAKS")}
          {data.by_strategy.map((s) => (
            <div key={s.strategy} className="contents">
              <span
                style={{ color: s.strategy === "(none)" ? "#FFB300" : colors.text }}
                title={s.strategy === "(none)" ? "trades with no strategy" : undefined}
              >
                {s.strategy}
              </span>
              {num(String(s.n))}
              {num(s.win_pct == null ? "—" : `${s.win_pct.toFixed(2)}%`)}
              {num(fmtR(s.expectancy_r), rColor(s.expectancy_r))}
              {num(String(s.breaks), s.breaks ? "#FFB300" : colors.textSecondary)}
            </div>
          ))}
        </div>

        <div
          className="grid gap-x-3"
          style={{ gridTemplateColumns: "auto repeat(7, auto)", alignItems: "baseline" }}
        >
          {th("WORST", false)}
          {th("R")}
          {th("RET")}
          {th("MAE")}
          {th("MFE")}
          {th("WITH STOP")}
          {th("DAYS")}
          {th("WHY")}
          {data.worst.slice(0, 6).map((t) => (
            <div key={`${t.symbol}-${t.date_entry}-${t.date_exit}`} className="contents">
              <span style={{ color: colors.text }} title={`${t.date_entry} → ${t.date_exit}`}>
                {t.symbol}
              </span>
              {num(fmtR(t.r), rColor(t.r))}
              {num(`${t.return_pct.toFixed(2)}%`, rColor(t.return_pct))}
              {num(t.mae_pct == null ? "—" : `${t.mae_pct.toFixed(2)}%`)}
              {num(t.mfe_pct == null ? "—" : `${t.mfe_pct.toFixed(2)}%`)}
              {t.entry_mismatch
                ? num("AVCO?", "#B06000")
                : num(
                    t.cf_return_pct == null ? "—" : `${t.cf_return_pct.toFixed(2)}%`,
                    t.cf_return_pct == null ? undefined : rColor(t.cf_return_pct)
                  )}
              {num(t.days_held == null ? "—" : String(t.days_held))}
              <span style={{ color: "#FFB300", fontSize: 8.5 }}>
                {t.breaks
                  .map((b) => (b === "LOSS_PAST_STOP" ? "past stop" : "held loser"))
                  .join(" · ")}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function CounterfactualBlock({
  cf,
  sweep,
  rules,
  colors,
}: {
  cf: NonNullable<GuardReport["counterfactual"]>;
  sweep: NonNullable<GuardReport["sweep"]>;
  rules: Record<string, number>;
  colors: Colors;
}) {
  const pc = (v: number | undefined, d = 2) =>
    v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(d)}%`;
  const col = (v: number | undefined) =>
    v == null ? colors.textSecondary : v >= 0 ? colors.positive : colors.negative;
  const best = sweep.reduce<(typeof sweep)[number] | null>(
    (b, r) => (r.n && (b == null || (r.stop_avg_pct ?? -1e9) > (b.stop_avg_pct ?? -1e9)) ? r : b),
    null
  );
  const th = (h: string, left = false) => (
    <span
      key={h}
      style={{ color: colors.textSecondary, fontSize: 8.5, textAlign: left ? "left" : "right" }}
    >
      {h}
    </span>
  );
  return (
    <div
      className="flex flex-col gap-1"
      style={{ borderTop: `1px dashed ${colors.border}`, paddingTop: 4 }}
    >
      <span style={{ color: colors.text, fontSize: 9.5 }}>
        Had every stop been followed — replayed day by day on real prices (winners the stop would
        have cut and gaps through it included)
      </span>
      <div className="flex gap-6 flex-wrap tabular-nums" style={{ fontSize: 10 }}>
        <span>
          <span style={{ color: colors.textSecondary }}>Average a trade, actual </span>
          <span style={{ color: col(cf.actual_avg_pct) }}>{pc(cf.actual_avg_pct)}</span>
          <span style={{ color: colors.textSecondary }}> → with stops </span>
          <span style={{ color: col(cf.stop_avg_pct), fontWeight: 700 }}>
            {pc(cf.stop_avg_pct)}
          </span>
        </span>
        <span>
          <span style={{ color: colors.textSecondary }}>Worst trade </span>
          <span style={{ color: colors.negative }}>{pc(cf.actual_worst_pct)}</span>
          <span style={{ color: colors.textSecondary }}> → </span>
          <span style={{ color: colors.negative, fontWeight: 700 }}>{pc(cf.stop_worst_pct)}</span>
        </span>
        <span style={{ color: colors.textSecondary }}>
          win {cf.actual_win_pct?.toFixed(2)}% → {cf.stop_win_pct?.toFixed(2)}% · stopped out{" "}
          {cf.stopped_pct?.toFixed(2)}% of trades · winners cut{" "}
          <span style={{ color: "#FFB300" }}>{cf.winners_cut}</span> · losses reduced{" "}
          <span style={{ color: colors.positive }}>{cf.losses_saved}</span> · n {cf.n} (
          {cf.coverage_pct.toFixed(2)}% of trades)
        </span>
      </div>
      {cf.entry_mismatch.length > 0 && (
        <span style={{ color: "#B06000", fontSize: 8.5 }}>
          {cf.entry_mismatch.length} trades could not be replayed — the entry price is not a market
          price of that day (probably the average cost carried from earlier lots):{" "}
          {cf.entry_mismatch
            .map((m) => `${m.symbol} ${m.date_entry} (${m.return_pct.toFixed(2)}%)`)
            .join(", ")}
        </span>
      )}
      {sweep.length > 0 && (
        <div
          className="grid gap-x-3 items-baseline"
          style={{ gridTemplateColumns: "repeat(7, auto)", justifyContent: "start", fontSize: 9.5 }}
        >
          {th("STOP", true)}
          {th("AVERAGE")}
          {th("TOTAL")}
          {th("WORST")}
          {th("STOPPED")}
          {th("WINNERS CUT")}
          {th("SAVED")}
          <div className="contents">
            <span style={{ color: colors.textSecondary }}>no stop (actual)</span>
            <span
              className="tabular-nums"
              style={{ textAlign: "right", color: col(cf.actual_avg_pct) }}
            >
              {pc(cf.actual_avg_pct)}
            </span>
            <span className="tabular-nums" style={{ textAlign: "right" }}>
              {pc(cf.actual_sum_pct)}
            </span>
            <span className="tabular-nums" style={{ textAlign: "right" }}>
              {pc(cf.actual_worst_pct)}
            </span>
            <span />
            <span />
            <span />
          </div>
          {sweep.map((r) => (
            <div key={`${r.kind}-${r.value}`} className="contents">
              <span style={{ color: r === best ? colors.accent : colors.text }}>
                {r.kind === "pct" ? `−${r.value}%` : `${r.value}×ATR`}
                {r.kind === "atr" && r.value === 2 && (
                  <span style={{ color: colors.textSecondary, fontSize: 8 }}> (current*)</span>
                )}
                {r === best && <span style={{ fontSize: 8 }}> best</span>}
              </span>
              <span
                className="tabular-nums"
                style={{ textAlign: "right", color: col(r.stop_avg_pct) }}
              >
                {pc(r.stop_avg_pct)}
              </span>
              <span className="tabular-nums" style={{ textAlign: "right" }}>
                {pc(r.stop_sum_pct)}
              </span>
              <span className="tabular-nums" style={{ textAlign: "right" }}>
                {pc(r.stop_worst_pct)}
              </span>
              <span
                className="tabular-nums"
                style={{ textAlign: "right", color: colors.textSecondary }}
              >
                {r.stopped_pct?.toFixed(2)}%
              </span>
              <span className="tabular-nums" style={{ textAlign: "right", color: "#FFB300" }}>
                {r.winners_cut}
              </span>
              <span className="tabular-nums" style={{ textAlign: "right", color: colors.positive }}>
                {r.losses_saved}
              </span>
            </div>
          ))}
        </div>
      )}
      <span style={{ color: colors.textSecondary, fontSize: 8.5, opacity: 0.75 }}>
        * The rules use {rules.stop_atr_mult}×ATR held within {rules.stop_min_pct}–
        {rules.stop_max_pct}%; this table does not hold it. Every row uses the same trades. No fees
        and no buying back — a winner cut here is not entered again.
      </span>
    </div>
  );
}
