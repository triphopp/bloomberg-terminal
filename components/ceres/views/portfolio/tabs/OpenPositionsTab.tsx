"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSetAtom } from "jotai";
import { AlertTriangle, ChevronDown, ChevronRight, Clock, Loader2, RefreshCw } from "lucide-react";
import React, { useState, useCallback, useEffect, useMemo } from "react";
import { currentViewAtom, marketSearchSymbolAtom, optionsSymbolAtom } from "../../../atoms";
import { SessionGlyph } from "../../../core/market-session";
import { useLiveQuery } from "../../../hooks/useLiveQuery";
import { type QuoteTick, useQuoteStream } from "../../../hooks/useQuoteStream";
import { useSectorQuadrants } from "../../../hooks/useSectorQuadrants";
import {
  QUADRANTS,
  QUAD_COLOR,
  QUAD_MEANING,
  holdingQuadrant,
  quadrantTint,
} from "../../../lib/rrg-quadrant";
import {
  ALL_COLS,
  type ColName,
  DEFAULT_COLS,
  DENSE_COLS,
  GROUP_COLORS,
  SUBPORT_COLORS,
  headerShade,
} from "../constants";
import {
  type SigmaBlock,
  type ZTone,
  fmtZ,
  focusOrder,
  marketLive,
  zScore,
  zTone,
} from "../day-context";
import {
  type Colors,
  fmt,
  fmtAmt,
  fmtPct,
  fmtPx,
  fmtQty,
  fundScopeOf,
  groupKey,
  pnlColor,
  subPortLabel,
} from "../helpers";
import { applyTicks } from "../live-patch";
import { AvgCostModal } from "../modals/AvgCostModal";
import { SellModal } from "../modals/SellModal";
import { StockCardModal } from "../modals/StockCardModal";
import { TradeEditModal } from "../modals/TradeEditModal";
import { type OpenPositionsPayload, portfolioQueries } from "../queries";
import { subPortOf, subPortSections, subPortsIn } from "../sub-ports";
import { TRANSFER_PX, transferCostHint } from "../takeover-hint";
import type { Summary, Trade } from "../types";
import { AccBadge } from "../ui/AccBadge";
import {
  type CompanyEventLike,
  type CorporateMark,
  MARK_COLOR,
  MARK_HORIZON,
  corporateMarks,
} from "../ui/corporate-events";
import { LEVEL_COLOR, LEVEL_TEXT, pct1, useMarginAssetLevels } from "../ui/margin";
import { LEFT_HEADERS, byCostDesc } from "../ui/option-order";
import { usePortfolioNav } from "../ui/usePortfolioNav";
import { fmtWeight } from "../weights";
import type { OptionLot } from "./OptionsTab";

// Row tint by the sector's MKT → ROT quadrant (+ a solid bar on the left edge).
// 0.09 was too faint to tell the quadrants apart on a dark row.
const ROT_TINT = 0.17;

const NO_POSITIONS: never[] = [];

// ── Inline derivatives summary (read-only, no form) ──────────────────────────

// Columns actually rendered = user's showCols plus the auto PRE/POST column
// injected while a live session is active. PRE/POST is intentionally NOT a
// ColName so it can't be added/removed via the COLS picker. MGN is the same
// kind of auto column: shown only while an account in view has margin on.
type DisplayCol = ColName | "PRE/POST" | "MGN";

// Pre-/post-market session quote (from /api/v2/portfolio/premarket)
interface SessionQuote {
  market_state: string | null;
  regular_price: number | null;
  pre_price: number | null;
  pre_change: number | null;
  pre_change_pct: number | null;
  post_price: number | null;
  post_change: number | null;
  post_change_pct: number | null;
  /** Exchange-local dates of each extended-hours quote. The backend nulls the
   *  price when its date isn't today's; these stay so the UI can explain why. */
  pre_date?: string | null;
  post_date?: string | null;
  /** 20:00–04:00 ET print when a source has one (backend overnight_quotes.py), else null */
  ovn_price?: number | null;
  ovn_change?: number | null;
  ovn_change_pct?: number | null;
}

const SESSION_COLOR = { PRE: "#f59e0b", POST: "#38bdf8", OVN: "#2dd4bf" } as const;

/** The live extended-hours side of a session quote, or null when neither is on. */
function activeSession(
  s: SessionQuote | undefined
): { label: "PRE" | "POST" | "OVN"; price: number; change: number; pct: number | null } | null {
  if (!s) return null;
  // Overnight first: the backend sends it only inside 20:00–04:00 ET and only when a
  // source has it; otherwise null and the Yahoo pre/post sides below take over.
  if (s.ovn_price != null && s.ovn_change != null) {
    return {
      label: "OVN",
      price: s.ovn_price,
      change: s.ovn_change,
      pct: s.ovn_change_pct ?? null,
    };
  }
  const st = (s.market_state || "").toUpperCase();
  // Prices are already freshness-filtered server-side; marketState just picks
  // which side is the one currently running.
  if (st.startsWith("PRE") && s.pre_price != null && s.pre_change != null) {
    return { label: "PRE", price: s.pre_price, change: s.pre_change, pct: s.pre_change_pct };
  }
  if ((st.startsWith("POST") || st === "CLOSED") && s.post_price != null && s.post_change != null) {
    return { label: "POST", price: s.post_price, change: s.post_change, pct: s.post_change_pct };
  }
  return null;
}

function DerivativesSection({
  lots,
  colors,
  pct,
  onOpenOptions,
}: {
  lots: OptionLot[];
  colors: Colors;
  /** value (display currency) → % of NAV for the selected scope. */
  pct: (v: number | null | undefined) => number | null;
  /** A click on a row (not its symbol) → PORT → OPTIONS. Absent = rows do nothing. */
  onOpenOptions?: () => void;
}) {
  const [collapsed, setCollapsed] = useState(false);
  // A click on the underlying → the OPT view on that symbol.
  const setOptionsSymbol = useSetAtom(optionsSymbolAtom);
  const setCurrentView = useSetAtom(currentViewAtom);
  const openOptView = (symbol: string) => {
    setOptionsSymbol(symbol.toUpperCase());
    setCurrentView("options");
  };

  if (lots.length === 0) return null;

  // Reported in USD, the contracts' own currency. The base-currency figures on
  // the same rows are what feeds NAV and the account rollup — that conversion
  // still happens, it just isn't what this table shows.
  const totalMv = lots.reduce((a, l) => a + (l.market_value_usd ?? 0), 0);
  const totalUnreal = lots.reduce((a, l) => a + (l.unrealized_pnl_usd ?? 0), 0);
  const totalDelta = lots.reduce((a, l) => a + (l.delta_exp_usd ?? 0), 0);
  const totalTheta = lots.reduce((a, l) => a + (l.theta_exp_usd ?? 0), 0);
  const totalGamma = lots.reduce((a, l) => a + (l.gamma_exp_usd ?? 0), 0);
  // Largest cost first — same order as PORT → OPTIONS.
  const sorted = [...lots].sort(byCostDesc);
  const noGreeks = lots.filter((l) => l.delta_exp_usd === null).length;

  return (
    <div className="flex-shrink-0 border-b" style={{ borderColor: "#f59e0b44" }}>
      <button
        aria-pressed={collapsed}
        type="button"
        // Wraps by whole figures on a narrow screen (nowrap inside each one).
        className="w-full flex flex-wrap items-center gap-x-2 gap-y-0.5 whitespace-nowrap px-3 py-1 text-left text-[9px] font-bold"
        style={{ background: "#f59e0b0a", color: "#f59e0b" }}
        onClick={() => setCollapsed((c) => !c)}
      >
        <span>{collapsed ? "▶" : "▼"}</span>
        DERIVATIVES · OPTIONS
        <span className="font-normal text-[8px] opacity-60">{lots.length} open · USD</span>
        <span className="font-normal text-[8px]" style={{ color: colors.text }}>
          ${fmtAmt(totalMv)}
        </span>
        <span className="font-normal text-[8px]" style={{ color: pnlColor(totalUnreal) }}>
          {totalUnreal >= 0 ? "+" : "-"}${fmtAmt(Math.abs(totalUnreal))}
        </span>
        <span
          className="font-normal text-[8px] opacity-60"
          title="Δ × qty × 100 × spot — dollars this book moves for a 100% move in the underlying, as opposed to what it cost"
        >
          Δexp ${fmtAmt(totalDelta)}
        </span>
        <span
          className="font-normal text-[8px] opacity-60"
          title="Γ × qty × 100 × spot² × 1% — dollar delta gained per 1% move in the underlying"
        >
          Γexp ${fmtAmt(totalGamma)}
        </span>
        <span
          className="font-normal text-[8px]"
          style={{ color: pnlColor(totalTheta) }}
          title="Θ × qty × 100 — dollars per calendar day. Negative while long options"
        >
          Θ/day {totalTheta >= 0 ? "+" : "-"}${fmtAmt(Math.abs(totalTheta))}
        </span>
        {noGreeks > 0 && (
          <span className="font-normal text-[8px]" style={{ color: "#f59e0b" }}>
            {noGreeks} no-IV excluded
          </span>
        )}
        <span className="ml-auto flex items-center gap-0.5 font-normal opacity-60">
          <Clock className="w-2.5 h-2.5" /> ~15m delay
        </span>
      </button>

      {!collapsed && (
        // On top of the stock table now — a long options book scrolls in its
        // own box instead of pushing the stocks off the screen.
        // nowrap: a narrow screen scrolls the table sideways instead of
        // breaking a date or an amount over two lines.
        <div className="overflow-auto" style={{ maxHeight: "35vh" }}>
          <table className="w-full whitespace-nowrap text-[9px] font-mono">
            <thead>
              <tr style={{ color: colors.textSecondary }}>
                {[
                  "Underlying",
                  "Type",
                  "Strike",
                  "Expiry",
                  "Qty",
                  "Entry",
                  "Mark",
                  "Value",
                  "Unrealized",
                  "Δ",
                  "Θ/day",
                  "Δ exp",
                  "Γ exp",
                  "% PORT",
                  "Δ % NAV",
                ].map((h) => (
                  <th
                    key={h}
                    className={`px-2 py-0.5 font-bold ${LEFT_HEADERS.has(h) ? "text-left" : "text-right"}`}
                    title={
                      h === "Γ exp"
                        ? "Γ × qty × 100 × spot² × 1% — dollar delta gained per 1% move (USD)"
                        : h === "% PORT"
                          ? "Premium market value ÷ NAV (holdings + options + cash)"
                          : h === "Δ % NAV"
                            ? "Delta notional ÷ NAV — stock-equivalent exposure, signed"
                            : undefined
                    }
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sorted.map((l) => {
                const typeColor = l.option_type === "call" ? "#00FF00" : "#FF4444";
                const nativeSym = l.currency === "USD" ? "$" : "";
                return (
                  <tr
                    key={l.id}
                    className={`border-b${onOpenOptions ? " cursor-pointer hover:bg-white/5" : ""}`}
                    style={{ borderColor: "#1a1a1a" }}
                    title={onOpenOptions ? "Open PORT → OPTIONS" : undefined}
                    onClick={onOpenOptions}
                    onKeyDown={
                      onOpenOptions
                        ? (e) => {
                            if (e.key === "Enter") onOpenOptions();
                          }
                        : undefined
                    }
                  >
                    <td className="px-2 py-1 font-bold">
                      <button
                        type="button"
                        className="font-bold hover:underline"
                        style={{ color: colors.text }}
                        title={`Open OPT on ${l.underlying}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          openOptView(l.underlying);
                        }}
                      >
                        {l.underlying}
                      </button>
                    </td>
                    <td className="px-2 py-1">
                      <span
                        className="text-[8px] px-0.5 rounded"
                        style={{ color: typeColor, border: `1px solid ${typeColor}` }}
                      >
                        {l.option_type.toUpperCase()}
                      </span>
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.text }}>
                      {nativeSym}
                      {fmtPx(l.strike)}
                    </td>
                    <td
                      className="px-2 py-1 text-right"
                      style={{ color: l.expired ? "#FF4444" : colors.textSecondary }}
                    >
                      {l.expiry}
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.text }}>
                      {fmtQty(l.quantity)}
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.textSecondary }}>
                      {nativeSym}
                      {fmtPx(l.entry_price)}
                    </td>
                    <td
                      className="px-2 py-1 text-right"
                      style={{ color: l.mark_stale ? "#f59e0b" : colors.text }}
                      title={l.mark_stale ? "No quote — held at entry cost" : undefined}
                    >
                      {nativeSym}
                      {fmtPx(l.mark)}
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.text }}>
                      {fmtAmt(l.market_value_usd)}
                    </td>
                    <td className="px-2 py-1 text-right">
                      <span style={{ color: pnlColor(l.unrealized_pnl_usd) }}>
                        {l.unrealized_pnl_usd >= 0 ? "+" : "-"}
                        {fmtAmt(Math.abs(l.unrealized_pnl_usd))}
                        {l.unrealized_pct_usd !== null && (
                          <span className="text-[8px] ml-0.5">
                            ({l.unrealized_pct_usd >= 0 ? "+" : ""}
                            {fmt(l.unrealized_pct_usd, 1)}%)
                          </span>
                        )}
                      </span>
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.textSecondary }}>
                      {l.delta === null ? (
                        <span style={{ color: "#444" }}>—</span>
                      ) : (
                        fmt(l.delta, 3)
                      )}
                    </td>
                    <td className="px-2 py-1 text-right">
                      {l.theta_exp_usd === null ? (
                        <span style={{ color: "#444" }}>—</span>
                      ) : (
                        <span style={{ color: pnlColor(l.theta_exp_usd) }}>
                          {fmt(l.theta_exp_usd, 2)}
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.textSecondary }}>
                      {l.delta_exp_usd === null ? (
                        <span
                          style={{ color: "#444" }}
                          title="No IV — greeks undefined for this lot"
                        >
                          —
                        </span>
                      ) : (
                        fmtAmt(l.delta_exp_usd)
                      )}
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.textSecondary }}>
                      {l.gamma_exp_usd == null ? (
                        <span
                          style={{ color: "#444" }}
                          title="No IV — greeks undefined for this lot"
                        >
                          —
                        </span>
                      ) : (
                        fmtAmt(l.gamma_exp_usd)
                      )}
                    </td>
                    <td className="px-2 py-1 text-right" style={{ color: colors.text }}>
                      {fmtWeight(pct(l.market_value_base))}
                    </td>
                    <td
                      className="px-2 py-1 text-right"
                      style={{
                        color:
                          l.delta_notional_base == null ? "#444" : pnlColor(l.delta_notional_base),
                      }}
                      title={
                        l.delta_notional_base == null
                          ? "No IV — delta undefined, exposure unknown"
                          : undefined
                      }
                    >
                      {fmtWeight(pct(l.delta_notional_base))}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

type NativeCurrency = "USD" | "USDT" | "THB";

function toBaseCcy(v: number, from: NativeCurrency, display: string, thbPerUsd: number): number {
  if ((from === "USD" || from === "USDT") && display === "THB") return v * thbPerUsd;
  if (from === "THB" && display === "USD") return v / thbPerUsd;
  return v;
}

// Native currency is per-instrument (pos_currency), not per-account — a .BK
// position inside a USD account is THB. Fall back to acc_currency for rows
// served before the backend added pos_currency.
function posCurrency(p: Trade): NativeCurrency {
  return (p.currency ?? p.pos_currency ?? p.acc_currency ?? "THB") as NativeCurrency;
}

/**
 * Position cost in the display currency.
 *
 * Module-level and pure so the row renderer and the group sort call the exact
 * same thing — a sort computed from a second copy of this formula would drift
 * from the COST column the moment either one changed.
 *
 * Prefers the backend's entry-date-FX cost basis (what the summary badge and
 * ANALYTICS totals use); falls back to live FX only when the backend supplied
 * none, or when the user has set a manual cost override.
 */
function positionCost(
  p: MergedPosition,
  display: string,
  thbPerUsd: number,
  override?: number
): number {
  const acc = posCurrency(p);
  if (override != null) return toBaseCcy(override, acc, display, thbPerUsd) * p.volume;
  return p.cost_basis_base ?? toBaseCcy(p.price_entry, acc, display, thbPerUsd) * p.volume;
}

function DelayBadge({ warning, delay }: { warning: string; delay: number }) {
  const [show, setShow] = useState(false);
  return (
    <span
      className="relative inline-flex items-center gap-0.5 cursor-help text-[8px]"
      style={{ color: "#f59e0b" }}
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      <Clock className="w-2 h-2" />~{delay}m
      {show && (
        <span
          className="absolute bottom-full left-0 mb-1 z-50 w-52 rounded px-2 py-1.5 text-[9px] leading-snug shadow-lg border"
          style={{ background: "#1a1a1a", borderColor: "#f59e0b", color: "#f59e0b" }}
        >
          <AlertTriangle className="inline w-2.5 h-2.5 mr-1" />
          {warning}
        </span>
      )}
    </span>
  );
}

interface MergedPosition extends Trade {
  lots: Trade[];
  total_volume: number;
  avg_entry: number;
  rowKey: string; // stable per rendered row — same symbol across sub-ports must differ
}

function mergePositions(positions: Trade[]): MergedPosition[] {
  const map = new Map<string, Trade[]>();
  for (const p of positions) {
    // Keep sub-ports separate so lots from different sub-accounts (DCON held
    // in both 6065151 and 6065157) never merge into one row — and lots of ONE
    // sub-port do, whatever else their notes say (the backend pools average
    // cost per sub-port, backend/sub_port.py).
    const key = `${p.account_id}::${p.symbol}::${subPortOf(p.note)}`;
    if (!map.has(key)) map.set(key, []);
    map.get(key)?.push(p);
  }
  const result: MergedPosition[] = [];
  for (const [rowKey, lots] of map.entries()) {
    if (lots.length === 1) {
      result.push({
        ...lots[0],
        lots,
        total_volume: lots[0].volume,
        avg_entry: lots[0].price_entry,
        rowKey,
      });
      continue;
    }
    const totalVol = lots.reduce((s, l) => s + l.volume, 0);
    const avgEntry = lots.reduce((s, l) => s + l.price_entry * l.volume, 0) / totalVol;
    const base = lots[0];
    const unrealPnl = lots.reduce((s, l) => s + (l.unrealized_pnl ?? 0), 0);
    const unrealThb = lots.reduce((s, l) => s + (l.unrealized_pnl_thb ?? 0), 0);
    const unrealBase = lots.reduce((s, l) => s + (l.unrealized_pnl_base ?? 0), 0);
    const costBase = lots.reduce((s, l) => s + (l.cost_basis_base ?? 0), 0);
    const marketBase = lots.reduce((s, l) => s + (l.market_value_base ?? 0), 0);
    const dayPnl = lots.reduce((s, l) => s + (l.day_pnl ?? 0), 0);
    const dayPnlThb = lots.reduce((s, l) => s + (l.day_pnl_thb ?? 0), 0);
    const dayPnlBase = lots.reduce((s, l) => s + (l.day_pnl_base ?? 0), 0);
    const curPrice = base.current_price ?? null;
    result.push({
      ...base,
      lots,
      total_volume: totalVol,
      avg_entry: avgEntry,
      volume: totalVol,
      price_entry: avgEntry,
      unrealized_pnl: unrealPnl || null,
      unrealized_pnl_thb: unrealThb || null,
      unrealized_pnl_base: unrealBase || null,
      cost_basis_base: costBase || null,
      market_value_base: marketBase || null,
      unrealized_pct: curPrice && avgEntry > 0 ? ((curPrice - avgEntry) / avgEntry) * 100 : null,
      day_pnl: dayPnl || null,
      day_pnl_thb: dayPnlThb || null,
      day_pnl_base: dayPnlBase || null,
      day_pct: base.day_pct ?? null,
      rowKey,
    } as MergedPosition);
  }
  return result;
}

/** Colour of a z-score. Direction is already in the sign and the P&L colour
 *  beside it, so this only says how unusual the day is. */
const Z_COLOR: Record<ZTone, string> = { quiet: "#555", normal: "#aaa", watch: "#f59e0b" };

/** Right-aligned so digits line up by place value down the column. */
const NUMERIC_COLS = new Set<DisplayCol>([
  "ENTRY",
  "CURRENT",
  "PRE/POST",
  "MGN",
  "VOL",
  "COST",
  "% PORT",
  "DAY P&L",
  "UNREAL",
  "% RTN",
  "TARGET",
  "S/L",
]);

/** Column-header row height — the sticky account rows park right under it. */
const HEAD_H = 16;

/** Row actions: hidden until the row is hovered; always shown on touch screens. */
const ROW_ACTION =
  "opacity-0 group-hover:opacity-100 focus:opacity-100 [@media(hover:none)]:opacity-100";

/**
 * Where the screen is too small for the fixed strips over a scrolling table —
 * a phone upright (< md) or on its side (short) — the whole tab scrolls, and
 * the table box is one screen tall inside it (TABLE_BOX_SMALL).
 */
const WHOLE_TAB_SCROLL = "max-md:overflow-y-auto [@media(max-height:560px)]:overflow-y-auto";
const TABLE_BOX_SMALL =
  "max-md:h-full max-md:flex-none [@media(max-height:560px)]:h-full [@media(max-height:560px)]:flex-none";

/** Stable fallbacks — a fresh `{}` each render would re-run every memo below. */
const EMPTY_THESES: Record<string, { count: number; status: string }> = {};
const EMPTY_SESSION: Record<string, SessionQuote> = {};

export function OpenPositionsTab({
  accountId,
  currency,
  colors,
  onOpenThesis,
  onOpenOptions,
}: {
  accountId: string;
  currency: "THB" | "USD";
  colors: Colors;
  /** Jump to TOOLS → THESES for this symbol (existing thesis, or a new one). */
  onOpenThesis?: (symbol: string) => void;
  /** Jump to PORT → OPTIONS (a click on a derivatives row). */
  onOpenOptions?: () => void;
}) {
  const setCurrentView = useSetAtom(currentViewAtom);
  const setMarketSearchSymbol = useSetAtom(marketSearchSymbolAtom);
  const {
    data = null,
    isFetching: loading,
    refetch: reloadPositions,
  } = useLiveQuery<OpenPositionsPayload>({
    // Live cadence like MKT — current price, day P&L and unrealized all move
    // with the market. Stops when the tab unmounts.
    queryKey: portfolioQueries.openPositions(currency, accountId).queryKey,
    queryFn: portfolioQueries.openPositions(currency, accountId).queryFn,
    placeholderData: (prev) => prev,
  });
  const load = useCallback(() => {
    void reloadPositions();
  }, [reloadPositions]);
  const openInMarket = useCallback(
    (symbol: string) => {
      const sym = symbol.trim().toUpperCase();
      if (!sym) return;
      setMarketSearchSymbol(sym);
      setCurrentView("market");
    },
    [setCurrentView, setMarketSearchSymbol]
  );

  // Live prices between polls: each tick moves the cached payload by its price
  // delta, so this table, NAV (usePortfolioNav) and anything else reading the
  // same query update together. The 60s refetch still lands on top as truth.
  const qc = useQueryClient();
  const streamSymbols = useMemo(
    () => (data?.positions ?? []).map((p) => p.yf_symbol).filter((s): s is string => !!s),
    [data]
  );
  const onTicks = useCallback(
    (ticks: Record<string, QuoteTick>) => {
      qc.setQueryData<OpenPositionsPayload>(
        portfolioQueries.openPositions(currency, accountId).queryKey,
        (prev) => (prev ? applyTicks(prev, ticks, currency) : prev)
      );
    },
    [qc, currency, accountId]
  );
  useQuoteStream(streamSymbols, onTicks);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [expandedLots, setExpandedLots] = useState<Record<string, boolean>>({});
  const [dense, setDense] = useState(false);
  const [showCols, setShowCols] = useState<ColName[]>(() => {
    if (typeof window === "undefined") return DEFAULT_COLS;
    try {
      const saved = localStorage.getItem("bloomberg_portfolio_cols");
      if (saved) {
        const parsed = JSON.parse(saved) as string[];
        const valid = parsed.filter((c): c is ColName =>
          (ALL_COLS as readonly string[]).includes(c)
        );
        // "% PORT" arrived after users had saved a selection. Add it once, next
        // to COST; if they untick it afterwards the flag keeps it off. The flag
        // is written by the persist effect below, NOT here: StrictMode runs this
        // initializer twice, and a flag set on the first run made the second
        // skip the insert.
        if (
          !valid.includes("% PORT") &&
          !localStorage.getItem("bloomberg_portfolio_cols_port_added")
        ) {
          const i = valid.indexOf("COST");
          valid.splice(i >= 0 ? i + 1 : valid.length, 0, "% PORT");
        }
        if (valid.length > 0) return valid;
      }
    } catch {
      /* ignore */
    }
    return DEFAULT_COLS;
  });
  const [showColPicker, setShowColPicker] = useState(false);
  const [filter, setFilter] = useState("");
  // RRG: tint each row by where its sector sits on MKT → ROT (Leading /
  // Improving / Weakening / Lagging). The tint describes the sector, not the
  // position, and its palette has no green/red — P&L keeps those.
  const [rrgTint, setRrgTint] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      return localStorage.getItem("bloomberg_portfolio_rrg_tint") !== "0";
    } catch {
      return true;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem("bloomberg_portfolio_rrg_tint", rrgTint ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [rrgTint]);
  const rrg = useSectorQuadrants(rrgTint);
  const [stockCard, setStockCard] = useState<{
    accountId: string;
    symbol: string;
    subPort?: string;
  } | null>(null);
  // Sub-port chip: "" = every sub-port. Remembered across reloads.
  const [subFilter, setSubFilter] = useState<string>(() => {
    if (typeof window === "undefined") return "";
    try {
      return localStorage.getItem("bloomberg_portfolio_subport") ?? "";
    } catch {
      return "";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem("bloomberg_portfolio_subport", subFilter);
    } catch {
      /* ignore */
    }
  }, [subFilter]);
  const [sellCtx, setSellCtx] = useState<{
    target: Trade;
    avgEntry?: number;
    allLots?: Trade[];
  } | null>(null);
  const [editTarget, setEditTarget] = useState<Trade | null>(null);
  const [editMeta, setEditMeta] = useState<{
    mergedAvg: number;
    volume: number;
    costOverride?: number;
    siblingLotIds?: string[];
  } | null>(null);
  const { data: thesesData } = useQuery(portfolioQueries.thesesSummary());
  const theses = thesesData?.by_symbol ?? EMPTY_THESES;

  const symbols = useMemo(() => [...new Set((data?.positions ?? []).map((p) => p.symbol))], [data]);

  // Hangs off the positions list and is slow on a cold backend (~4s), which is
  // exactly why the terminal shell warms it in the background — see
  // `prewarmPortfolio`.
  const { data: premarketData } = useLiveQuery({
    queryKey: portfolioQueries.premarket(accountId).queryKey,
    queryFn: portfolioQueries.premarket(accountId).queryFn,
    enabled: symbols.length > 0,
  });
  const session = (premarketData?.quotes ?? EMPTY_SESSION) as Record<string, SessionQuote>;

  // Daily sigma (EWMA) + VaR/CVaR — what makes "today +3%" readable as 1.5σ.
  const { data: sigma } = useQuery({
    ...portfolioQueries.sigma(currency, accountId),
    enabled: symbols.length > 0,
  });

  // XD / earnings / split after the symbol — the CAL feed's COMPANY events of
  // the holdings (backend/calendar_feed.py); nothing stored here.
  const calToday = useMemo(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }, []);
  const { data: calEvents } = useQuery({
    queryKey: ["port-corporate-marks", calToday],
    queryFn: async (): Promise<CompanyEventLike[]> => {
      const end = new Date(`${calToday}T00:00:00`);
      end.setDate(end.getDate() + Math.max(...Object.values(MARK_HORIZON)));
      const endStr = `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, "0")}-${String(end.getDate()).padStart(2, "0")}`;
      const r = await fetch(`/api/calendar?start=${calToday}&end=${endStr}`);
      if (!r.ok) return [];
      const d = (await r.json()) as { events?: CompanyEventLike[] };
      return d.events ?? [];
    },
    enabled: symbols.length > 0,
    staleTime: 15 * 60_000,
    refetchInterval: 30 * 60_000,
  });
  const marksBySymbol = useMemo(
    () => corporateMarks(calEvents ?? [], calToday),
    [calEvents, calToday]
  );

  const { data: costRows } = useQuery(portfolioQueries.costOverrides(accountId));
  const costOverrides = useMemo(() => {
    const map: Record<string, number> = {};
    for (const row of costRows ?? []) map[row.symbol] = row.avg_cost;
    return map;
  }, [costRows]);

  // Persist cols to localStorage whenever they change
  useEffect(() => {
    try {
      localStorage.setItem("bloomberg_portfolio_cols", JSON.stringify(showCols));
      localStorage.setItem("bloomberg_portfolio_cols_port_added", "1");
    } catch {
      /* ignore */
    }
  }, [showCols]);

  const positions = data?.positions ?? NO_POSITIONS; // stable while loading — `?? []` re-ran the memos below every render
  const thb_per_usd = data?.thb_per_usd ?? 33.5;
  const { breakdown: navParts, pct: navPct } = usePortfolioNav(accountId, currency);
  // Cash per account, for the account header lines. Same query the NAV hook
  // reads (one request), and a fund's own summary — never the personal one.
  const { data: summaryRaw } = useQuery(portfolioQueries.summary(currency, fundScopeOf(accountId)));
  const cashByAccount = useMemo(() => {
    const map = new Map<string, { cash: number; reconciledAt: string | null }>();
    for (const a of (summaryRaw as Summary | undefined)?.accounts ?? []) {
      if (a.cash_base == null) continue;
      map.set(a.account.id, { cash: a.cash_base, reconciledAt: a.cash_reconciled_at ?? null });
    }
    return map;
  }, [summaryRaw]);
  const csym = currency === "THB" ? "฿" : "$";

  // Portfolio taken over for management: returns start at the transfer-date
  // fair value; the previous owner's loss before that is memo, shown apart.
  const { data: takeover } = useQuery(portfolioQueries.takeover(currency, accountId));
  const takeoverMemo = useMemo(() => {
    if (!takeover?.lots.length) return null;
    const byId = new Map(positions.map((p) => [p.id, p]));
    const unrealSince = takeover.lots.reduce(
      (s, l) => s + (l.open ? (byId.get(l.id)?.unrealized_pnl_base ?? 0) : 0),
      0
    );
    const since = unrealSince + takeover.totals.realized_since;
    return {
      ...takeover.totals,
      since,
      total: takeover.totals.inherited_pnl + since,
      dates: takeover.transfer_dates,
    };
  }, [takeover, positions]);

  // Takeover debt: a sub-portfolio taken over at a loss carries that loss as
  // debt until its own P&L since the transfer (realized on every trade closed
  // there + unrealized on what it holds now) pays it back. Live — if the book
  // falls back under water, the debt shows again. Keyed by account_id.
  const takeoverDebt = useMemo(() => {
    const out = new Map<
      string,
      { debt: number; inherited: number; recovered: number; subs: string[]; date: string }
    >();
    for (const s of takeover?.scopes ?? []) {
      if (s.inherited_pnl >= 0) continue;
      const unreal = positions.reduce(
        (a, p) =>
          p.account_id === s.account_id && (subPortLabel(p) ?? "") === s.sub_port
            ? a + (p.unrealized_pnl_base ?? 0)
            : a,
        0
      );
      const recovered = s.realized_since + unreal;
      const cur = out.get(s.account_id) ?? {
        debt: 0,
        inherited: 0,
        recovered: 0,
        subs: [],
        date: s.transfer_date,
      };
      cur.inherited += s.inherited_pnl;
      cur.recovered += recovered;
      cur.debt = cur.inherited + cur.recovered;
      cur.subs.push(s.sub_port);
      if (s.transfer_date < cur.date) cur.date = s.transfer_date;
      out.set(s.account_id, cur);
    }
    for (const [k, v] of out) if (v.debt >= 0) out.delete(k);
    return out;
  }, [takeover, positions]);

  // The same debt per sub-port — each sub-port section header carries its own.
  // Keyed `${account_id}::${sub_port}`.
  const subTakeoverDebt = useMemo(() => {
    const out = new Map<
      string,
      { debt: number; inherited: number; recovered: number; date: string }
    >();
    for (const s of takeover?.scopes ?? []) {
      if (s.inherited_pnl >= 0) continue;
      const unreal = positions.reduce(
        (a, p) =>
          p.account_id === s.account_id && subPortOf(p.note) === s.sub_port
            ? a + (p.unrealized_pnl_base ?? 0)
            : a,
        0
      );
      const recovered = s.realized_since + unreal;
      const debt = s.inherited_pnl + recovered;
      if (debt < 0)
        out.set(`${s.account_id}::${s.sub_port}`, {
          debt,
          inherited: s.inherited_pnl,
          recovered,
          date: s.transfer_date,
        });
    }
    return out;
  }, [takeover, positions]);

  const subPorts = useMemo(() => subPortsIn(positions), [positions]);
  // A remembered sub-port that no longer holds anything shows everything.
  const activeSub = subPorts.includes(subFilter) ? subFilter : "";

  // Auto PRE/POST column: appears only while ≥1 position is in a live pre- or
  // post-market session, collapses on its own once the session ends. Not a
  // user-toggled col — never enters showCols / the COLS picker.
  const sessionActive = useMemo(
    () => positions.some((p) => activeSession(session[p.symbol]) != null),
    [positions, session]
  );

  // MGN: Reg T colour per underlying (ui/MarginCard) — only for margin accounts.
  const margin = useMarginAssetLevels("port");
  const marginActive =
    accountId === "all" ? margin.enabledIds.size > 0 : margin.enabledIds.has(accountId);

  const displayCols = useMemo<DisplayCol[]>(() => {
    const cols = [...showCols] as DisplayCol[];
    if (sessionActive) {
      const i = cols.indexOf("CURRENT");
      cols.splice(i >= 0 ? i + 1 : cols.length, 0, "PRE/POST");
    }
    if (marginActive) cols.push("MGN");
    return cols;
  }, [showCols, sessionActive, marginActive]);
  // SYMBOL sticks to the left edge while the table scrolls sideways — only
  // when it is the first column (COLS can move or hide it).
  const pinFirst = displayCols[0] === "SYMBOL";

  const merged = useMemo(() => mergePositions(positions), [positions]);

  const filtered = useMemo(() => {
    const bySub = activeSub ? merged.filter((p) => subPortOf(p.note) === activeSub) : merged;
    if (!filter.trim()) return bySub;
    const q = filter.trim().toUpperCase();
    return bySub.filter(
      (p) => p.symbol.toUpperCase().includes(q) || (p.sector || "").toUpperCase().includes(q)
    );
  }, [merged, filter, activeSub]);

  const toBase = (v: number, acc: NativeCurrency) => toBaseCcy(v, acc, currency, thb_per_usd);
  const posCcy = posCurrency;

  // Decorate: cost is computed ONCE per position, not once per comparison.
  // Array.sort calls its comparator O(n log n) times, so a naive
  // `(a, b) => cost(b) - cost(a)` would redo the FX conversion on every one of
  // them. The COST cells read from this map too, so the number shown and the
  // number sorted on are the same value rather than two evaluations that can
  // drift apart.
  const costByKey = useMemo(() => {
    const m = new Map<string, number>();
    for (const p of filtered) {
      m.set(p.rowKey, positionCost(p, currency, thb_per_usd, costOverrides[p.symbol]));
    }
    return m;
  }, [filtered, currency, thb_per_usd, costOverrides]);

  const costOf = (p: MergedPosition) => costByKey.get(p.rowKey) ?? 0;

  const groups = useMemo(() => {
    const map = new Map<string, MergedPosition[]>();
    for (const p of filtered) {
      const key = groupKey(p);
      if (!map.has(key)) map.set(key, []);
      map.get(key)?.push(p);
    }
    // Sort key only — the raw value stays in costByKey so a broken number still
    // renders as itself in the cell. A NaN reaching the comparator would break
    // sort's ordering contract and the whole group would come out in an
    // engine-defined order, which reads as a random shuffle rather than a bug.
    const rank = (p: MergedPosition) => {
      const c = costByKey.get(p.rowKey);
      return c != null && Number.isFinite(c) ? c : Number.NEGATIVE_INFINITY;
    };
    // Biggest money first, within each account. Group order itself is left
    // alone — it follows the order the backend returned the accounts in.
    // Array.sort is stable (ES2019+), so equal-cost rows keep backend order
    // instead of swapping places between renders.
    for (const rows of map.values()) rows.sort((a, b) => rank(b) - rank(a));
    return Array.from(map.entries());
  }, [filtered, costByKey]);

  // FOCUS: a row on a market that is shut is dimmed and its account sinks under
  // the ones still trading — nothing is hidden, the book stays on one screen.
  // null = no session quote yet, treated as live: never dim on missing data.
  const rowLive = useCallback(
    (p: Trade) =>
      marketLive(session[p.symbol]?.market_state, activeSession(session[p.symbol]) != null),
    [session]
  );
  // With no market open at all (a weekend) there is nothing to focus on.
  const anyLive = useMemo(() => filtered.some((p) => rowLive(p) === true), [filtered, rowLive]);
  const orderedGroups = useMemo(
    () =>
      anyLive ? focusOrder(groups, ([, rows]) => rows.some((p) => rowLive(p) !== false)) : groups,
    [groups, anyLive, rowLive]
  );

  const totalUnreal = positions.reduce((a, p) => {
    if (p.unrealized_pnl_base != null) return a + p.unrealized_pnl_base;
    if (currency === "THB") return a + (p.unrealized_pnl_thb ?? 0);
    if (posCcy(p) === "USD" || posCcy(p) === "USDT") return a + (p.unrealized_pnl ?? 0);
    return a + (p.unrealized_pnl ?? 0) / thb_per_usd;
  }, 0);
  /** Today's P&L for one position in the display currency, or null when its
   *  market has printed no regular-session move yet. */
  const dayPnlOf = (p: Trade): number | null => {
    if (p.day_pnl_base != null) return p.day_pnl_base;
    if (currency === "THB") return p.day_pnl_thb ?? null;
    if (p.day_pnl == null) return null;
    if (posCcy(p) === "USD" || posCcy(p) === "USDT") return p.day_pnl;
    return p.day_pnl / thb_per_usd;
  };
  const marketValueOf = (p: Trade): number => {
    if (p.market_value_base != null) return p.market_value_base;
    const cost = p.cost_basis_base ?? toBase(p.price_entry * p.volume, posCcy(p));
    const unreal =
      p.unrealized_pnl_base ??
      (currency === "THB"
        ? (p.unrealized_pnl_thb ?? 0)
        : posCcy(p) === "USD" || posCcy(p) === "USDT"
          ? (p.unrealized_pnl ?? 0)
          : (p.unrealized_pnl ?? 0) / thb_per_usd);
    return cost + unreal;
  };
  /**
   * Today's move of a set of rows against the value they STARTED the day at —
   * all of them, including the ones whose market has not traded yet (their move
   * so far is zero). That is the figure a sigma of the whole set is compared
   * with; `dayReturnPct` below counts only the rows that moved.
   */
  const dayOf = (rows: Trade[]) => {
    let pnl = 0;
    let mv = 0;
    let moved = 0;
    for (const p of rows) {
      const d = dayPnlOf(p);
      mv += marketValueOf(p);
      if (d == null) continue;
      pnl += d;
      moved++;
    }
    const prior = mv - pnl;
    return { pnl, mv, prior, moved, pct: moved > 0 && prior > 0 ? (pnl / prior) * 100 : null };
  };
  /**
   * The day's return for an account / sub-port header (2026-12-09): today's
   * move when its market has traded today, else the LAST session's move
   * (price − previous close, the quote's own last session) with that session's
   * date — a shut market still says how its last day went instead of nothing.
   */
  const sessionDay = (rows: Trade[]) => {
    const today = dayOf(rows);
    if (today.pct != null) return { ...today, session: null as string | null };
    let pnl = 0;
    let mv = 0;
    let session: string | null = null;
    for (const p of rows) {
      mv += marketValueOf(p);
      if (p.current_price == null || p.prev_close == null || !(p.prev_close > 0)) continue;
      pnl += toBase((p.current_price - p.prev_close) * (p.volume ?? 0), posCcy(p));
      if (p.day_session_date && (!session || p.day_session_date > session)) {
        session = p.day_session_date;
      }
    }
    const prior = mv - pnl;
    if (!(prior > 0) || pnl === 0) return null;
    return { pnl, mv, prior, moved: 0, pct: (pnl / prior) * 100, session: session ?? "last" };
  };
  /** Today's loss has passed the 1-day VaR — the line was set before the day began. */
  const breached = (day: { pnl: number; prior: number }, varPct: number | null) =>
    varPct != null && day.pnl < 0 && -day.pnl > (varPct / 100) * day.prior;
  /**
   * Header lines (account + sub-port) put each figure in a slot of fixed width,
   * in `ch`, so a figure sits in the same column on every header and the eye can
   * run down it. A figure a header lacks leaves its slot empty rather than
   * pulling the next one left. minWidth, not width: an unusually long figure
   * pushes its neighbours instead of being cut.
   */
  const slot = (w: number, children?: React.ReactNode, title?: string) => (
    <span className="shrink-0" style={{ minWidth: `${w}ch` }} title={title}>
      {children}
    </span>
  );
  const SLOT = {
    name: 14,
    day: 30,
    count: 3,
    mv: 25,
    cost: 20,
    cash: 24,
    sigma: 21,
    var: 18,
    pnl: 16,
    closed: 9,
  } as const;
  const riskEmpty = (
    <>
      {slot(SLOT.sigma)}
      {slot(SLOT.var)}
    </>
  );
  /** σ / today / VaR of one account or sub-port, for its header line — always three slots. */
  const riskLine = (rows: Trade[], blk: SigmaBlock | null | undefined, withVar: boolean) => {
    if (!blk || blk.sigma_pct == null) return riskEmpty;
    const day = dayOf(rows);
    // Money figures stand on the value the day STARTED at, so they hold still
    // while prices run — a VaR that shrank with the book could not be passed.
    const amt = (pct: number) => fmtAmt((pct / 100) * day.prior);
    const hit = breached(day, blk.var_pct);
    const partial =
      blk.coverage_pct < 99.5
        ? ` Covers ${blk.coverage_pct.toFixed(0)}% of the value — the rest has under 60 days of prices.`
        : "";
    return (
      <>
        <span
          className="shrink-0"
          style={{ color: colors.textSecondary, minWidth: `${SLOT.sigma}ch` }}
          title={`Daily sigma: an ordinary day moves this book about ±${blk.sigma_pct.toFixed(2)}% (two days in three stay inside it). EWMA λ ${sigma?.lambda ?? 0.94} on ${blk.obs} days to ${sigma?.as_of ?? "?"}, from the book's own return series with today's weights — not a sum of the rows. Price only, no FX.${partial}`}
        >
          σ <span style={{ color: colors.text }}>±{blk.sigma_pct.toFixed(2)}%</span>
          <span className="ml-1">
            ±{csym}
            {amt(blk.sigma_pct)}
          </span>
        </span>
        {!(withVar && blk.var_pct != null) && slot(SLOT.var)}
        {withVar && blk.var_pct != null && (
          <span
            className="shrink-0"
            style={{ color: colors.textSecondary, minWidth: `${SLOT.var}ch` }}
            title={`${hit ? "PASSED TODAY — today's loss is larger than this line. " : ""}1-day VaR ${Math.round((sigma?.confidence ?? 0.95) * 100)}%: on 19 days out of 20 the loss is not expected to pass ${blk.var_pct.toFixed(2)}% of this book. Set on the value and weights at the last close, so it does not move during the day. Currency moves included. ${blk.method === "normal" ? "Normal quantile (under 120 days of history)." : "Filtered historical: past days rescaled to today's sigma, so fat tails stay."}${blk.cvar_pct != null ? ` When it does pass, the average loss (CVaR) is ${blk.cvar_pct.toFixed(2)}% = ${csym}${amt(blk.cvar_pct)}.` : ""}`}
          >
            VaR95{" "}
            <span
              className={hit ? "font-bold" : undefined}
              style={{ color: hit ? "#ef4444" : colors.text }}
            >
              {csym}
              {amt(blk.var_pct)}
              {hit && " PASSED"}
            </span>
          </span>
        )}
      </>
    );
  };
  /** DAY figure of a header line — the first thing after the name. */
  const dayCell = (rows: Trade[], blk: SigmaBlock | null | undefined, big: boolean) => {
    const d = sessionDay(rows);
    if (!d || d.pct == null) return slot(SLOT.day);
    const z = d.session ? null : zScore(d.pct, blk?.sigma_pct ?? null);
    const tone = zTone(z);
    return (
      <span
        className="shrink-0 inline-flex items-baseline gap-1.5"
        style={{ minWidth: `${SLOT.day}ch` }}
        title={
          d.session
            ? `No session today yet — the move of the last session (${d.session}): price vs the close before it, ÷ the value it started that day at.`
            : `Today's P&L ÷ the value these positions started the day at. ${d.moved} of ${rows.length} row(s) have traded today.${z != null ? ` ${fmtZ(z)} = that move ÷ sigma; 2σ or more is about one day in twenty.` : ""}`
        }
      >
        <span className="text-[8px] tracking-wider" style={{ color: "#9ca3af" }}>
          {d.session ? `LAST ${d.session === "last" ? "SESSION" : d.session.slice(5)}` : "TODAY"}
        </span>
        <span
          className={`font-bold ${big ? "text-[12px]" : "text-[10px]"}`}
          style={{ color: pnlColor(d.pnl), opacity: d.session ? 0.85 : 1 }}
        >
          {d.pct >= 0 ? "+" : ""}
          {d.pct.toFixed(2)}%
        </span>
        <span className={big ? "text-[10px]" : "text-[9px]"} style={{ color: pnlColor(d.pnl) }}>
          {d.pnl >= 0 ? "+" : "-"}
          {csym}
          {fmtAmt(Math.abs(d.pnl))}
        </span>
        {tone && (
          <span className="font-bold" style={{ color: Z_COLOR[tone] }}>
            {fmtZ(z)}
          </span>
        )}
      </span>
    );
  };
  const totalDayPnl = positions.reduce((a, p) => a + (dayPnlOf(p) ?? 0), 0);
  const hasDayData = positions.some((p) => p.day_pnl != null);
  // Positions whose market has not traded today. Their day P&L is deliberately
  // absent, so the "Today" total covers only part of the book — say how much.
  const stalePositions = positions.filter((p) => p.day_stale).length;

  /**
   * Today's return for the book as a whole.
   *
   * Denominator is the value the book STARTED the day at — market value now
   * minus what today moved it — not cost basis. Dividing a day's move by what
   * a position cost years ago answers a different question entirely.
   *
   * Only positions that actually reported a day move are counted, on both
   * sides. A market that has not opened contributes nothing to the numerator,
   * so leaving its value in the denominator would quietly dilute the figure.
   */
  const dayReturnPct = (() => {
    let pnl = 0;
    let mv = 0;
    for (const p of positions) {
      const d = dayPnlOf(p);
      if (d == null) continue;
      pnl += d;
      mv += marketValueOf(p);
    }
    const prior = mv - pnl;
    return prior > 0 ? (pnl / prior) * 100 : null;
  })();
  const maxWeight = Math.max(1e-9, ...filtered.map((p) => navPct(marketValueOf(p)) ?? 0));
  const totalCost = positions.reduce((a, p) => {
    if (p.cost_basis_base != null) return a + p.cost_basis_base;
    return a + toBase(p.price_entry * p.volume, posCcy(p));
  }, 0);

  /** Unrealized P&L, cost and market value of a set of rows — one formula for
   *  the account header and its sub-port sections. */
  const statsOf = (rows: MergedPosition[]) => {
    let pnl = 0;
    let cost = 0;
    let mv = 0;
    for (const p of rows) {
      pnl +=
        p.unrealized_pnl_base ??
        (currency === "THB"
          ? (p.unrealized_pnl_thb ?? 0)
          : toBase(p.unrealized_pnl ?? 0, posCcy(p)));
      cost += p.cost_basis_base ?? toBase(p.price_entry * p.volume, posCcy(p));
      mv += marketValueOf(p);
    }
    return { pnl, cost, mv };
  };

  const py = dense ? "py-0" : "py-0.5";
  const rowH = dense ? "16px" : undefined;

  return (
    // Desktop: the strips above stay put and only the table scrolls. A phone
    // has no room for that — the strips alone filled the screen — so there the
    // whole tab scrolls and the table box is one screen tall: scroll the strips
    // away and the table, with its sticky header, has the screen.
    <div className={`flex flex-col ${WHOLE_TAB_SCROLL}`} style={{ height: "100%" }}>
      {/* Fixed toolbar */}
      <div
        className="flex-shrink-0 border-b"
        style={{ borderColor: colors.border, background: "#080808" }}
      >
        {/* Book stats left, table controls right. Only the stats wrap: when
            the row is too narrow (110–125% zoom) they fold onto a second line
            under themselves and the controls stay where they are. Each stat is
            one unit (nowrap) — it moves to the next line whole, never splits
            between its label and its number. On a phone the controls go under
            the stats: kept beside them they took the width and squeezed every
            stat into a column of one word per line. */}
        <div className="flex flex-col gap-x-4 gap-y-0.5 px-3 py-0.5 text-[9px] font-mono md:flex-row md:items-start">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 whitespace-nowrap">
            <span style={{ color: colors.textSecondary }} title={`${groups.length} accounts`}>
              {filtered.length}
              {filter || activeSub ? `/${merged.length}` : ""} sym · {positions.length} lots
            </span>
            <span style={{ color: colors.textSecondary }}>
              Cost{" "}
              <span className="font-bold" style={{ color: colors.text }}>
                {csym}
                {fmtAmt(totalCost)}
              </span>
            </span>
            {navParts && navParts.nav > 0 && (
              <span
                style={{ color: colors.textSecondary }}
                title={`NAV = equities ${csym}${fmtAmt(navParts.equity)} + options ${csym}${fmtAmt(navParts.options)} + cash ${csym}${fmtAmt(navParts.cash)}${accountId === "all" ? " (all accounts)" : ""}. Every % PORT is a share of this.${navParts.cashKnown ? "" : " Cash not loaded yet — counted as 0."}${navParts.unpriced ? ` ${navParts.unpriced} position(s) have no price and are left out.` : ""}`}
              >
                NAV{" "}
                <span className="font-bold" style={{ color: colors.text }}>
                  {csym}
                  {fmtAmt(navParts.nav)}
                </span>
                <span className="ml-1">
                  EQ {fmtWeight(navPct(navParts.equity))}
                  {navParts.options !== 0 && ` · OPT ${fmtWeight(navPct(navParts.options))}`}
                  {` · CASH ${fmtWeight(navPct(navParts.cash))}`}
                </span>
                {(!navParts.cashKnown || navParts.unpriced > 0) && (
                  <span className="ml-0.5" style={{ color: "#f59e0b" }}>
                    *
                  </span>
                )}
              </span>
            )}
            {hasDayData && (
              <span>
                Today{" "}
                <span className="font-bold" style={{ color: pnlColor(totalDayPnl) }}>
                  {totalDayPnl >= 0 ? "+" : "-"}
                  {csym}
                  {fmtAmt(Math.abs(totalDayPnl))}
                </span>
                {dayReturnPct != null && (
                  <span
                    className="font-bold ml-1"
                    style={{ color: pnlColor(totalDayPnl) }}
                    title="Daily return = today's P&L ÷ the market value the book started the day at (market value now − today's P&L). Covers only the positions whose market has moved today. Positions opened today are measured from the previous close, which is not a price you paid."
                  >
                    ({dayReturnPct >= 0 ? "+" : ""}
                    {dayReturnPct.toFixed(2)}%)
                  </span>
                )}
                {(() => {
                  const z = zScore(dayOf(positions).pct, sigma?.total?.sigma_pct);
                  const tone = zTone(z);
                  return tone ? (
                    <span
                      className="font-bold ml-1"
                      style={{ color: Z_COLOR[tone] }}
                      title={`Today's P&L ÷ the value the whole book started the day at, in daily sigmas (σ ±${sigma?.total?.sigma_pct?.toFixed(2)}%). Under 1σ is an ordinary day; 2σ or more is about one day in twenty.`}
                    >
                      {fmtZ(z)}
                    </span>
                  ) : null;
                })()}
                {stalePositions > 0 && (
                  <span
                    className="text-[8px] ml-0.5"
                    style={{ color: colors.textSecondary }}
                    title={`${stalePositions} position(s) sit on markets that have not opened today. Their regular-session move does not exist yet, so they are excluded here — any pre-market move is shown per row instead.`}
                  >
                    ({stalePositions} pending)
                  </span>
                )}
              </span>
            )}
            {sigma?.total?.sigma_pct != null &&
              (() => {
                const t = sigma.total;
                const day = dayOf(positions);
                const hit = breached(day, t.var_pct);
                const amt = (pct: number | null) =>
                  pct == null ? "—" : `${csym}${fmtAmt((pct / 100) * day.prior)}`;
                return (
                  <span
                    style={{ color: colors.textSecondary }}
                    title={`Whole book, one day, on ${t.obs} days to ${sigma.as_of ?? "?"} (EWMA λ ${sigma.lambda}).\nσ — an ordinary day: ±${t.sigma_pct?.toFixed(2)}% = ±${amt(t.sigma_pct)} (price only).\nVaR95 — on 19 days out of 20 the loss stays under ${t.var_pct?.toFixed(2)}%.\nCVaR95 — the average loss on the 20th day: ${t.cvar_pct?.toFixed(2)}%.\nAll three stand on the value and weights at the last close — fixed for the day.\nVaR and CVaR include currency moves; options are not in these figures.${t.coverage_pct < 99.5 ? `\nCovers ${t.coverage_pct.toFixed(0)}% of the value.` : ""}`}
                  >
                    σ{" "}
                    <span className="font-bold" style={{ color: colors.text }}>
                      ±{t.sigma_pct?.toFixed(2)}%
                    </span>
                    {" · "}VaR95{" "}
                    <span className="font-bold" style={{ color: hit ? "#ef4444" : colors.text }}>
                      {amt(t.var_pct)}
                      {hit && " PASSED"}
                    </span>
                    {" · "}CVaR95{" "}
                    <span className="font-bold" style={{ color: colors.text }}>
                      {amt(t.cvar_pct)}
                    </span>
                  </span>
                );
              })()}
            {totalUnreal !== 0 && (
              <span>
                Unreal{" "}
                <span className="font-bold" style={{ color: pnlColor(totalUnreal) }}>
                  {csym}
                  {fmtAmt(Math.abs(totalUnreal))} {totalUnreal >= 0 ? "▲" : "▼"}
                </span>
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 md:ml-auto md:shrink-0 md:flex-nowrap">
            {subPorts.length > 1 && (
              <fieldset
                className="flex items-center gap-1.5 text-[8px] font-bold border-0 p-0 m-0"
                aria-label="Sub-port"
              >
                {["", ...subPorts].map((sp) => (
                  <button
                    type="button"
                    key={sp || "all"}
                    aria-pressed={activeSub === sp}
                    onClick={() => setSubFilter(sp)}
                    title={sp ? `Only sub-port ${sp}` : "Every sub-port"}
                    style={{
                      color:
                        activeSub === sp
                          ? sp
                            ? (SUBPORT_COLORS[sp] ?? colors.accent)
                            : colors.accent
                          : colors.textSecondary,
                    }}
                  >
                    {sp || "ALL"}
                  </button>
                ))}
              </fieldset>
            )}
            <input
              className="text-[8px] px-1.5 py-0.5 border-b outline-none font-mono w-[110px]"
              style={{ background: "transparent", borderColor: colors.border, color: colors.text }}
              placeholder="filter sym / sector"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <button
              type="button"
              onClick={() =>
                setDense((d) => {
                  const next = !d;
                  setShowCols(next ? DENSE_COLS : DEFAULT_COLS);
                  return next;
                })
              }
              className="text-[8px] font-bold"
              style={{ color: dense ? colors.accent : colors.textSecondary }}
            >
              DENSE
            </button>
            <button
              type="button"
              aria-pressed={rrgTint}
              onClick={() => setRrgTint((v) => !v)}
              className="text-[8px] font-bold"
              style={{ color: rrgTint ? colors.accent : colors.textSecondary }}
              title={`Row tint = the sector's quadrant on MKT → ROT (weekly RRG vs ${rrg.bench.US ?? "SPY"} / ${rrg.bench.TH ?? "SET"})${rrg.asOf ? ` · as of ${rrg.asOf}` : ""}\nUS = GICS sector (SPDR) · TH = the SET's sector for the symbol (label if the SET list lacks it) · ETF / crypto / other: no tint\nColours are not gain / loss — those stay green / red`}
            >
              RRG
            </button>
            {rrgTint && (
              <span className="flex items-center gap-1.5 text-[7px] font-mono">
                {QUADRANTS.map((q) => (
                  <span
                    key={q}
                    className="cursor-help"
                    style={{ color: QUAD_COLOR[q] }}
                    title={`${QUAD_MEANING[q]}
สีแถว = quadrant ของ sector บน MKT → ROT — ไม่ใช่กำไร/ขาดทุน`}
                  >
                    ■{q[0]}
                  </span>
                ))}
              </span>
            )}
            <div className="relative">
              <button
                aria-pressed={showColPicker}
                type="button"
                onClick={() => setShowColPicker((v) => !v)}
                className="text-[8px] font-bold"
                style={{ color: showColPicker ? colors.accent : colors.textSecondary }}
              >
                COLS ▾
              </button>
              {showColPicker && (
                <div
                  className="absolute top-full right-0 z-50 mt-0.5 border p-2 flex flex-col gap-0.5"
                  style={{ background: "#0a0a0a", borderColor: colors.border, minWidth: 130 }}
                >
                  {ALL_COLS.map((col) => (
                    <label
                      key={col}
                      className="flex items-center gap-1.5 cursor-pointer text-[8px] font-mono hover:opacity-80"
                      style={{ color: showCols.includes(col) ? colors.text : colors.textSecondary }}
                    >
                      <input
                        type="checkbox"
                        className="w-2.5 h-2.5"
                        checked={showCols.includes(col)}
                        onChange={(e) =>
                          setShowCols((prev) => {
                            return e.target.checked
                              ? [...prev, col]
                              : prev.filter((c) => c !== col);
                          })
                        }
                      />
                      {col}
                    </label>
                  ))}
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={() => load()}
              disabled={loading}
              className="p-0.5 hover:opacity-70"
              title="Refresh positions"
            >
              {loading ? (
                <Loader2 className="h-2.5 w-2.5 animate-spin" style={{ color: colors.accent }} />
              ) : (
                <RefreshCw className="h-2.5 w-2.5" style={{ color: colors.textSecondary }} />
              )}
            </button>
          </div>
        </div>

        {takeoverMemo && (
          <div
            className="flex flex-wrap items-center gap-x-4 gap-y-0.5 whitespace-nowrap px-3 py-0.5 border-t text-[9px] font-mono"
            style={{ borderColor: colors.border }}
            title="Fund practice: lots received in kind are carried at fair value on the transfer date, so every return in PORT starts there. The previous owner's cost is memo only."
          >
            <span className="font-bold tracking-widest" style={{ color: colors.textSecondary }}>
              TAKEOVER {takeoverMemo.dates.join(", ")}
            </span>
            <span style={{ color: colors.textSecondary }}>
              Prior cost{" "}
              <span style={{ color: colors.text }}>
                {csym}
                {fmtAmt(takeoverMemo.original_cost)}
              </span>
            </span>
            <span style={{ color: colors.textSecondary }}>
              Value at transfer{" "}
              <span style={{ color: colors.text }}>
                {csym}
                {fmtAmt(takeoverMemo.transfer_value)}
              </span>
            </span>
            <span
              style={{ color: colors.textSecondary }}
              title="Loss/gain before the takeover. Fixed; not part of your returns."
            >
              Before takeover{" "}
              <span className="font-bold" style={{ color: pnlColor(takeoverMemo.inherited_pnl) }}>
                {takeoverMemo.inherited_pnl >= 0 ? "+" : "-"}
                {csym}
                {fmtAmt(Math.abs(takeoverMemo.inherited_pnl))}
              </span>
            </span>
            <span
              style={{ color: colors.textSecondary }}
              title="Realized + unrealized P&L of the transferred lots since the transfer date — your result on them."
            >
              Since takeover{" "}
              <span className="font-bold" style={{ color: pnlColor(takeoverMemo.since) }}>
                {takeoverMemo.since >= 0 ? "+" : "-"}
                {csym}
                {fmtAmt(Math.abs(takeoverMemo.since))}
              </span>
            </span>
            <span
              style={{ color: colors.textSecondary }}
              title="Before + since = result against the previous owner's cost."
            >
              vs prior cost{" "}
              <span className="font-bold" style={{ color: pnlColor(takeoverMemo.total) }}>
                {takeoverMemo.total >= 0 ? "+" : "-"}
                {csym}
                {fmtAmt(Math.abs(takeoverMemo.total))}
              </span>
            </span>
          </div>
        )}
      </div>

      {/* Derivatives first, outside the scroll box: the riskiest lines of the
          book stay in sight however far the stock table is scrolled. */}
      <DerivativesSection
        lots={data?.options ?? []}
        colors={colors}
        pct={navPct}
        onOpenOptions={onOpenOptions}
      />

      {/* Scrollable positions zone */}
      {positions.length === 0 && !loading ? (
        <div className="py-8 text-center text-[10px]" style={{ color: colors.textSecondary }}>
          No open positions{accountId !== "all" ? " for this account" : ""}
        </div>
      ) : (
        <div
          // Small screen: one screen tall inside the tab's own scroll (see the root).
          className={`flex-1 overflow-y-auto overflow-x-auto ${TABLE_BOX_SMALL}`}
          style={{ scrollbarWidth: "thin", scrollbarColor: "#333 transparent" }}
          onClick={() => setShowColPicker(false)}
          onKeyDown={() => setShowColPicker(false)}
          role="presentation"
        >
          {/* Query container as wide as the visible area (the scroll box's
              own cqw would include its scrollbar), so the group headers can pin
              themselves to it (`cqw` below) — their colSpan cell is as wide as
              the TABLE, which on a narrow screen pushes the account P&L off the
              right edge. It was a ResizeObserver → state → width loop; at 110%
              zoom the header overflowed by a fraction of a pixel, toggled the
              scrollbar and re-rendered forever (screen shook, memory climbed). */}
          <div style={{ containerType: "inline-size" }}>
            <table className="w-full text-[10px] font-mono" style={{ borderCollapse: "collapse" }}>
              {/* One header for every account — repeating it under each group
                header cost a row per account and said nothing new. */}
              <thead>
                <tr
                  style={{
                    background: "#0a0a0a",
                    position: "sticky",
                    top: 0,
                    zIndex: 11,
                    height: HEAD_H,
                  }}
                >
                  {displayCols.map((h, i) => (
                    <th
                      key={h}
                      className={`px-2 whitespace-nowrap text-[7px] font-bold tracking-wider border-b ${NUMERIC_COLS.has(h) ? "text-right" : "text-left"} ${pinFirst && i === 0 ? "sticky left-0" : ""}`}
                      style={{
                        color: colors.textSecondary,
                        borderColor: colors.border,
                        background: pinFirst && i === 0 ? "#0a0a0a" : undefined,
                      }}
                    >
                      {h}
                    </th>
                  ))}
                  <th className="border-b" style={{ borderColor: colors.border }} />
                </tr>
              </thead>
              {orderedGroups.map(([gk, groupPositions]: [string, MergedPosition[]], gi: number) => {
                const groupColor = GROUP_COLORS[gk] ?? colors.accent;
                const isCollapsed = !!collapsed[gk];
                const { pnl: groupPnl, cost: groupCost, mv: groupMv } = statsOf(groupPositions);
                const acctId = groupPositions[0]?.account_id ?? "";
                // Filtered to one sub-port: the header speaks for that sub-port only.
                const subDebt = activeSub
                  ? subTakeoverDebt.get(`${acctId}::${activeSub}`)
                  : undefined;
                const groupDebt = activeSub
                  ? subDebt && { ...subDebt, subs: [activeSub] }
                  : takeoverDebt.get(acctId);
                // Cash belongs to the account, not to one of its sub-ports.
                const groupCash = activeSub ? undefined : cashByAccount.get(acctId);
                const sections = subPortSections(groupPositions);
                const groupShut = anyLive && !groupPositions.some((p) => rowLive(p) !== false);
                // One sub-port in view → its own sigma, not the account's.
                const groupSigma = activeSub
                  ? sigma?.sub_ports[`${acctId}::${activeSub}`]
                  : sigma?.accounts[acctId];

                return (
                  <tbody key={gk}>
                    {/* Gap above every account but the first: bands packed edge
                      to edge read as one striped block. Scrolls away; only the
                      header below it is sticky. */}
                    {gi > 0 && (
                      <tr>
                        <td
                          colSpan={displayCols.length + 1}
                          style={{ height: 14, padding: 0, background: "#000", border: "none" }}
                        />
                      </tr>
                    )}
                    {/* Sticky group header */}
                    <tr
                      style={{
                        // Solid shade of the account's colour — the band that
                        // tells one account from the next at a glance.
                        background: headerShade(groupColor, 30),
                        cursor: "pointer",
                        position: "sticky",
                        top: HEAD_H,
                        zIndex: 10,
                      }}
                      onClick={() => setCollapsed((c) => ({ ...c, [gk]: !isCollapsed }))}
                      onKeyDown={(e) =>
                        e.key === "Enter" && setCollapsed((c) => ({ ...c, [gk]: !isCollapsed }))
                      }
                    >
                      <td
                        colSpan={displayCols.length + 1}
                        className="px-3 border-b border-t"
                        style={{
                          borderColor: groupColor,
                          borderLeftWidth: 3,
                          borderLeftColor: groupColor,
                        }}
                      >
                        {/* flex-wrap: wider than the screen (125% zoom, a phone) the
                          figures go onto a second line instead of running past
                          the right edge — that is where P&L and CLOSED were lost. */}
                        <div
                          className="flex flex-wrap items-center gap-x-3 gap-y-0.5 py-0.5 text-[9px] whitespace-nowrap tabular-nums"
                          style={{
                            position: "sticky",
                            left: 12,
                            // scroll box − td padding (px-3 ×2) − 3px left border
                            // − 1px so sub-pixel rounding at odd zoom never overflows
                            width: "max(0px, calc(100cqw - 28px))",
                          }}
                        >
                          {/* Fixed slots (SLOT) — the same columns as the sub-port lines. */}
                          <span
                            className="shrink-0 flex items-center gap-1.5"
                            style={{ minWidth: `${SLOT.name}ch` }}
                          >
                            <span className="text-[7px] w-2" style={{ color: "#bbb" }}>
                              {isCollapsed ? "▶" : "▼"}
                            </span>
                            {/* The account name is the loudest thing on the line
                              (2026-12-09): white, larger, the account colour
                              in the band and the left rule. */}
                            <span
                              className="text-[13px] font-extrabold tracking-wider"
                              style={{ color: "#fff" }}
                            >
                              {gk.toUpperCase()}
                            </span>
                          </span>
                          {dayCell(groupPositions, groupSigma, true)}
                          <span
                            className="shrink-0 text-right"
                            style={{ color: colors.textSecondary, minWidth: `${SLOT.count}ch` }}
                          >
                            {groupPositions.length}
                          </span>
                          {/* MV next to the weight because the weight is computed
                            from IT, not from cost. Two accounts that paid ฿1.0M and
                            ฿1.85M can carry the same weight today. */}
                          <span
                            className="shrink-0"
                            style={{ color: colors.textSecondary, minWidth: `${SLOT.mv}ch` }}
                            title="Market value today ÷ NAV of the selected scope — weight is what you hold TODAY, not what you paid for it"
                          >
                            MV{" "}
                            <span style={{ color: colors.text }}>
                              {csym}
                              {fmtAmt(groupMv)}
                            </span>
                            {navPct(groupMv) != null && (
                              <span className="ml-1 font-bold" style={{ color: colors.text }}>
                                {fmtWeight(navPct(groupMv))}
                              </span>
                            )}
                          </span>
                          <span
                            className="shrink-0"
                            style={{ color: colors.textSecondary, minWidth: `${SLOT.cost}ch` }}
                            title="What this account paid for the positions it still holds"
                          >
                            COST {csym}
                            {fmtAmt(groupCost)}
                          </span>
                          {!groupCash && slot(SLOT.cash)}
                          {groupCash && (
                            <span
                              className="shrink-0"
                              style={{ color: colors.textSecondary, minWidth: `${SLOT.cash}ch` }}
                              title={`Idle cash of this account ÷ NAV of the selected scope. Derived from the trade log (deposits + realized + dividends − cost of what is still open), so fees, tax and margin interest that were never recorded are missing from it. ${groupCash.reconciledAt ? `Reconciled against the broker on ${groupCash.reconciledAt}.` : "Never reconciled against the broker — an estimate (≈). PORTFOLIO → CASH → RECONCILE."}`}
                            >
                              CASH{" "}
                              <span style={{ color: groupCash.cash < 0 ? "#ef4444" : colors.text }}>
                                {!groupCash.reconciledAt && "≈"}
                                {groupCash.cash < 0 && "-"}
                                {csym}
                                {fmtAmt(Math.abs(groupCash.cash))}
                              </span>
                              {navPct(groupCash.cash) != null && (
                                <span className="ml-1" style={{ color: colors.text }}>
                                  {fmtWeight(navPct(groupCash.cash))}
                                </span>
                              )}
                            </span>
                          )}
                          {filter.trim() ? riskEmpty : riskLine(groupPositions, groupSigma, true)}
                          {groupDebt && (
                            <span
                              style={{ color: colors.textSecondary }}
                              title={`Taken over ${groupDebt.date} at a loss (${groupDebt.subs.join(", ")}). The loss before takeover (${csym}${fmtAmt(groupDebt.inherited)}) is this book's debt until its own P&L since then pays it back: realized on every trade closed there + unrealized on what it holds now. Recovered so far ${groupDebt.recovered >= 0 ? "+" : "-"}${csym}${fmtAmt(Math.abs(groupDebt.recovered))}. Disappears at zero; comes back if the book falls under water again.`}
                            >
                              TAKEOVER DEBT{" "}
                              <span
                                className="font-bold"
                                style={{ color: pnlColor(groupDebt.debt) }}
                              >
                                -{csym}
                                {fmtAmt(Math.abs(groupDebt.debt))}
                              </span>
                              <span className="ml-1">
                                {fmtWeight(
                                  (Math.max(0, groupDebt.recovered) /
                                    Math.abs(groupDebt.inherited)) *
                                    100
                                )}{" "}
                                repaid
                              </span>
                            </span>
                          )}
                          <span
                            className="ml-auto shrink-0 text-right font-bold"
                            style={{ color: pnlColor(groupPnl), minWidth: `${SLOT.pnl}ch` }}
                            title="Unrealized P&L of this account"
                          >
                            <span
                              className="mr-1 text-[8px] font-normal tracking-wider"
                              style={{ color: "#9ca3af" }}
                            >
                              UNREAL.
                            </span>
                            {groupPnl !== 0
                              ? `${groupPnl >= 0 ? "+" : "-"}${csym}${fmtAmt(Math.abs(groupPnl))}`
                              : "—"}
                          </span>
                          {!groupShut && slot(SLOT.closed)}
                          {groupShut && (
                            <span
                              className="shrink-0 inline-flex items-center gap-1 font-bold tracking-wider"
                              style={{ color: "#9ca3af", minWidth: `${SLOT.closed}ch` }}
                              title="No market this account trades on is open now — its rows are dimmed and it sits under the accounts still trading. A row that closed 2σ or more from an ordinary day stays lit."
                            >
                              <SessionGlyph state="CLOSED" />
                              CLOSED
                            </span>
                          )}
                        </div>
                      </td>
                    </tr>

                    {/* Position rows — one section per sub-port when the account
                      has two or more (each is its own average-cost book) */}
                    {!isCollapsed &&
                      sections.map((section, si) => {
                        const secKey = `${gk}::${section.sub}`;
                        const secCollapsed = sections.length > 1 && !!collapsed[secKey];
                        const sec = sections.length > 1 ? statsOf(section.rows) : null;
                        const secColor = SUBPORT_COLORS[section.sub] ?? "#555";
                        const secDebt = subTakeoverDebt.get(
                          `${section.rows[0]?.account_id ?? ""}::${section.sub}`
                        );
                        return (
                          <React.Fragment key={secKey}>
                            {/* Half the account gap between sub-ports. */}
                            {sec && si > 0 && (
                              <tr>
                                <td
                                  colSpan={displayCols.length + 1}
                                  style={{
                                    height: 7,
                                    padding: 0,
                                    background: "#000",
                                    border: "none",
                                  }}
                                />
                              </tr>
                            )}
                            {sec && (
                              <tr
                                // A lighter solid band than the account's: same
                                // family of headers, one step down.
                                style={{ background: headerShade(secColor, 18), cursor: "pointer" }}
                                onClick={() =>
                                  setCollapsed((c) => ({ ...c, [secKey]: !secCollapsed }))
                                }
                                onKeyDown={(e) =>
                                  e.key === "Enter" &&
                                  setCollapsed((c) => ({ ...c, [secKey]: !secCollapsed }))
                                }
                              >
                                <td
                                  colSpan={displayCols.length + 1}
                                  className="px-3 border-b"
                                  style={{
                                    borderColor: `${secColor}88`,
                                    borderLeftWidth: 3,
                                    borderLeftColor: groupColor,
                                  }}
                                >
                                  {/* Same padding, size and SLOT columns as the
                                    account line above it; the indent lives
                                    inside the name slot, so every figure below
                                    lines up with the account's. */}
                                  <div
                                    className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9px] whitespace-nowrap tabular-nums"
                                    style={{
                                      position: "sticky",
                                      left: 12,
                                      width: "max(0px, calc(100cqw - 28px))",
                                    }}
                                  >
                                    <span
                                      className="shrink-0 flex items-center gap-1.5 pl-3"
                                      style={{ minWidth: `${SLOT.name}ch` }}
                                    >
                                      <span className="text-[7px] w-2" style={{ color: "#bbb" }}>
                                        {secCollapsed ? "▶" : "▼"}
                                      </span>
                                      <span
                                        className="font-bold tracking-wider px-1"
                                        style={{ background: secColor, color: "#000" }}
                                      >
                                        {section.sub || "NO SUB-PORT"}
                                      </span>
                                    </span>
                                    {dayCell(
                                      section.rows,
                                      sigma?.sub_ports[
                                        `${section.rows[0]?.account_id ?? ""}::${section.sub}`
                                      ],
                                      false
                                    )}
                                    <span
                                      className="shrink-0 text-right"
                                      style={{
                                        color: colors.textSecondary,
                                        minWidth: `${SLOT.count}ch`,
                                      }}
                                    >
                                      {section.rows.length}
                                    </span>
                                    <span
                                      className="shrink-0"
                                      style={{
                                        color: colors.textSecondary,
                                        minWidth: `${SLOT.mv}ch`,
                                      }}
                                    >
                                      MV{" "}
                                      <span style={{ color: colors.text }}>
                                        {csym}
                                        {fmtAmt(sec.mv)}
                                      </span>
                                      {navPct(sec.mv) != null && (
                                        <span className="ml-1" style={{ color: colors.text }}>
                                          {fmtWeight(navPct(sec.mv))}
                                        </span>
                                      )}
                                    </span>
                                    <span
                                      className="shrink-0"
                                      style={{
                                        color: colors.textSecondary,
                                        minWidth: `${SLOT.cost}ch`,
                                      }}
                                    >
                                      COST {csym}
                                      {fmtAmt(sec.cost)}
                                    </span>
                                    {/* cash belongs to the account → empty slot */}
                                    {slot(SLOT.cash)}
                                    {filter.trim()
                                      ? riskEmpty
                                      : riskLine(
                                          section.rows,
                                          sigma?.sub_ports[
                                            `${section.rows[0]?.account_id ?? ""}::${section.sub}`
                                          ],
                                          false
                                        )}
                                    {secDebt && (
                                      <span
                                        style={{ color: colors.textSecondary }}
                                        title={`Sub-port ${section.sub} taken over ${secDebt.date} at a loss of ${csym}${fmtAmt(Math.abs(secDebt.inherited))}. Recovered so far ${secDebt.recovered >= 0 ? "+" : "-"}${csym}${fmtAmt(Math.abs(secDebt.recovered))} (realized since + unrealized now).`}
                                      >
                                        TAKEOVER DEBT{" "}
                                        <span style={{ color: pnlColor(secDebt.debt) }}>
                                          -{csym}
                                          {fmtAmt(Math.abs(secDebt.debt))}
                                        </span>
                                        <span className="ml-1">
                                          {fmtWeight(
                                            (Math.max(0, secDebt.recovered) /
                                              Math.abs(secDebt.inherited)) *
                                              100
                                          )}{" "}
                                          repaid
                                        </span>
                                      </span>
                                    )}
                                    <span
                                      className="ml-auto shrink-0 text-right font-bold"
                                      style={{
                                        color: pnlColor(sec.pnl),
                                        minWidth: `${SLOT.pnl}ch`,
                                      }}
                                      title={`Unrealized P&L of sub-port ${section.sub}`}
                                    >
                                      {sec.pnl !== 0
                                        ? `${sec.pnl >= 0 ? "+" : "-"}${csym}${fmtAmt(Math.abs(sec.pnl))}`
                                        : "—"}
                                    </span>
                                    {slot(SLOT.closed)}
                                  </div>
                                </td>
                              </tr>
                            )}
                            {!secCollapsed &&
                              section.rows.map((p: MergedPosition) => {
                                const acc = posCcy(p);
                                const backendPnl = (() => {
                                  if (p.unrealized_pnl_base != null) return p.unrealized_pnl_base;
                                  if (currency === "THB") return p.unrealized_pnl_thb ?? null;
                                  if (acc === "USD" || acc === "USDT")
                                    return p.unrealized_pnl ?? null;
                                  return p.unrealized_pnl != null
                                    ? p.unrealized_pnl / thb_per_usd
                                    : null;
                                })();
                                const sym = csym;
                                const overrideRaw = costOverrides[p.symbol];
                                const overrideNative =
                                  overrideRaw != null ? toBase(overrideRaw, acc) : null;
                                const entryNative = overrideNative ?? toBase(p.price_entry, acc);
                                const curNative =
                                  p.current_price != null ? toBase(p.current_price, acc) : null;
                                const pnl =
                                  overrideNative != null && curNative != null
                                    ? (curNative - overrideNative) * p.total_volume
                                    : backendPnl;
                                const unrealPct =
                                  overrideNative != null && curNative != null && overrideNative > 0
                                    ? ((curNative - overrideNative) / overrideNative) * 100
                                    : p.unrealized_pct;
                                // Use backend's entry-date-FX cost basis (matches badge/ANALYTICS totals);
                                // only fall back to live-FX entry when backend didn't supply one
                                // (no live quote) or the user set a manual cost override.
                                // Same helper the group sort uses — one formula, no drift.
                                const costVal = costOf(p);
                                const targetNative =
                                  p.price_target != null ? toBase(p.price_target, acc) : null;
                                const slNative =
                                  p.price_stoploss != null ? toBase(p.price_stoploss, acc) : null;
                                const hasMultiLots = p.lots.length > 1;
                                const lotKey = p.rowKey;
                                const lotsExpanded = !!expandedLots[lotKey];
                                const thesis = theses[p.symbol.toUpperCase()];
                                const pxText = (n: number) => `${sym}${fmtPx(toBase(n, acc))}`;
                                const transferHint = transferCostHint(p.lots, pxText, fmtQty);
                                const rowSigma = p.yf_symbol
                                  ? sigma?.symbols[p.yf_symbol]
                                  : undefined;
                                const rowZ = zScore(p.day_pct, rowSigma?.sigma_eff_pct);
                                const rowTone = zTone(rowZ);
                                // Market shut and the day was ordinary → step back.
                                const dimmed =
                                  anyLive && rowLive(p) === false && rowTone !== "watch";
                                const sq = rrgTint
                                  ? holdingQuadrant(rrg.map, rrg.setSectorOf, p.sector, p.yf_symbol)
                                  : null;
                                const sqArrow =
                                  sq?.momDir === "up" ? " ↗" : sq?.momDir === "down" ? " ↘" : "";

                                const cellMap: Record<DisplayCol, React.ReactNode> = {
                                  SYMBOL: (
                                    <div className="flex items-center gap-1">
                                      {hasMultiLots && (
                                        <button
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            setExpandedLots((x) => ({
                                              ...x,
                                              [lotKey]: !lotsExpanded,
                                            }));
                                          }}
                                          className="opacity-60 hover:opacity-100"
                                        >
                                          {lotsExpanded ? (
                                            <ChevronDown
                                              className="h-2.5 w-2.5"
                                              style={{ color: groupColor }}
                                            />
                                          ) : (
                                            <ChevronRight
                                              className="h-2.5 w-2.5"
                                              style={{ color: groupColor }}
                                            />
                                          )}
                                        </button>
                                      )}
                                      <button
                                        type="button"
                                        className="font-bold focus:outline-none"
                                        style={{ color: groupColor }}
                                        title={`Open ${p.symbol} in MKT chart · priced in ${acc}${thesis ? ` · ${thesis.count} thesis (${thesis.status})` : ""}`}
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          openInMarket(p.yf_symbol || p.symbol);
                                        }}
                                      >
                                        {p.symbol}
                                      </button>
                                      {hasMultiLots && (
                                        <span
                                          className="text-[8px]"
                                          style={{ color: colors.textSecondary }}
                                        >
                                          ×{p.lots.length}
                                        </span>
                                      )}
                                      {/* The sub-port is already the section header above
                                      the row — shown here only when no header carries it. */}
                                      {subPortLabel(p) &&
                                        !(sec && subPortLabel(p) === section.sub) && (
                                          <span
                                            className="text-[7px]"
                                            style={{
                                              color:
                                                SUBPORT_COLORS[subPortLabel(p) as string] ?? "#555",
                                            }}
                                          >
                                            {subPortLabel(p)}
                                          </span>
                                        )}
                                      {(marksBySymbol.get(p.symbol.toUpperCase()) ?? []).map(
                                        (m: CorporateMark) => (
                                          <span
                                            key={m.kind}
                                            className="text-[7px] font-bold"
                                            style={{
                                              color: MARK_COLOR[m.kind],
                                              opacity: m.estimated ? 0.6 : 1,
                                            }}
                                            title={m.hint}
                                          >
                                            {m.label}
                                            {m.estimated ? "≈" : ""}
                                          </span>
                                        )
                                      )}
                                      {thesis && (
                                        <span className="text-[7px]" style={{ color: "#a78bfa" }}>
                                          TH
                                        </span>
                                      )}
                                    </div>
                                  ),
                                  SECTOR: (
                                    <span
                                      className="block max-w-[120px] truncate"
                                      style={{
                                        color: sq ? QUAD_COLOR[sq.quadrant] : colors.textSecondary,
                                      }}
                                      title={
                                        sq
                                          ? `${sq.basis === "SET" && sq.groupId !== p.sector ? `${p.sector || "—"} (label) · SET lists it under ${sq.groupId}` : p.sector} → ${sq.groupName} (${sq.groupId}): ${sq.quadrant}${sqArrow} on MKT → ROT`
                                          : p.sector || undefined
                                      }
                                    >
                                      {p.sector || "—"}
                                    </span>
                                  ),
                                  ENTRY: (
                                    <span
                                      className={transferHint ? TRANSFER_PX : undefined}
                                      title={
                                        [
                                          overrideNative
                                            ? "Manual cost override"
                                            : hasMultiLots
                                              ? "Volume-weighted average of the lots"
                                              : null,
                                          transferHint,
                                        ]
                                          .filter(Boolean)
                                          .join("\n") || undefined
                                      }
                                    >
                                      {sym}
                                      {fmtPx(entryNative)}
                                      {overrideNative && (
                                        <span style={{ color: "#f59e0b" }}>*</span>
                                      )}
                                    </span>
                                  ),
                                  CURRENT:
                                    curNative != null ? (
                                      <span style={{ color: colors.text }}>
                                        {sym}
                                        {fmtPx(curNative)}
                                      </span>
                                    ) : (
                                      <Loader2 className="h-2 w-2 animate-spin inline" />
                                    ),
                                  "PRE/POST": (() => {
                                    const s = session[p.symbol];
                                    const ext = activeSession(s);
                                    if (!s || !ext)
                                      return <span style={{ color: colors.textSecondary }}>—</span>;
                                    const px = ext.price;
                                    const pct = ext.pct;
                                    const label = ext.label;
                                    const labelColor = SESSION_COLOR[label];
                                    const pxNative = toBase(px, acc);
                                    return (
                                      <span className="inline-flex items-center gap-1">
                                        <span
                                          className="text-[7px] font-bold"
                                          style={{ color: labelColor }}
                                          title={`marketState: ${s.market_state ?? "?"}`}
                                        >
                                          {label}
                                        </span>
                                        <span
                                          className="font-bold"
                                          style={{
                                            color: pct != null ? pnlColor(pct) : colors.text,
                                          }}
                                        >
                                          {sym}
                                          {fmtPx(pxNative)}
                                          {pct != null && (
                                            <span className="text-[8px] ml-0.5 font-normal">
                                              ({pct >= 0 ? "+" : ""}
                                              {pct.toFixed(2)}%)
                                            </span>
                                          )}
                                        </span>
                                      </span>
                                    );
                                  })(),
                                  MGN: (() => {
                                    const key = (p.yf_symbol || p.symbol || "").toUpperCase();
                                    const m = margin.map.get(`${p.account_id}|${key}`);
                                    if (!m)
                                      return <span style={{ color: colors.textSecondary }}>—</span>;
                                    const c = LEVEL_COLOR[m.asset.level];
                                    const d = m.asset.drop_to_call;
                                    return (
                                      <span
                                        className="font-bold"
                                        style={{ color: c }}
                                        title={`MARGIN ${m.asset.level}: ${LEVEL_TEXT[m.asset.level]}\nตัวนี้ลงอีก ${d == null ? "เท่าไรก็ไม่ถึง call (ตัวเดียว)" : pct1(d)} → Excess Liquidity < 0\nmaint ${fmtAmt(m.asset.maint)} (${pct1(m.asset.mm_share)} ของ MM บัญชี) · บัญชี ${m.account.level} cushion ${pct1(m.account.cushion)}`}
                                      >
                                        ● {d == null ? "" : `−${pct1(d)}`}
                                      </span>
                                    );
                                  })(),
                                  VOL: <>{fmtQty(p.volume)}</>,
                                  COST: (
                                    <span style={{ color: colors.textSecondary }}>
                                      {sym}
                                      {fmtAmt(costVal)}
                                    </span>
                                  ),
                                  "% PORT": (() => {
                                    const mv = marketValueOf(p);
                                    const w = navPct(mv);
                                    if (w == null)
                                      return <span style={{ color: colors.textSecondary }}>—</span>;
                                    return (
                                      <span
                                        className="inline-flex items-center gap-1"
                                        title={`${csym}${fmtAmt(mv)} market value ÷ NAV ${csym}${fmtAmt(navParts?.nav ?? 0)}`}
                                      >
                                        <span
                                          className="inline-block h-1.5"
                                          style={{
                                            width: `${Math.max(1, Math.round((w / maxWeight) * 30))}px`,
                                            background: `${groupColor}aa`,
                                          }}
                                        />
                                        <span className="font-bold" style={{ color: colors.text }}>
                                          {fmtWeight(w)}
                                        </span>
                                      </span>
                                    );
                                  })(),
                                  "DAY P&L": (() => {
                                    const dayPnl =
                                      p.day_pnl_base != null
                                        ? p.day_pnl_base
                                        : currency === "THB"
                                          ? (p.day_pnl_thb ?? null)
                                          : acc === "USD" || acc === "USDT"
                                            ? (p.day_pnl ?? null)
                                            : p.day_pnl != null
                                              ? p.day_pnl / thb_per_usd
                                              : null;
                                    if (dayPnl == null) {
                                      // The regular session has not traded today. If an
                                      // extended-hours session IS running, show that move
                                      // instead of a blank — it is the only live number
                                      // there is, and it is what the position is actually
                                      // doing right now.
                                      const ext = p.day_stale
                                        ? activeSession(session[p.symbol])
                                        : null;
                                      if (ext) {
                                        const extPnl = toBase(ext.change * p.volume, acc);
                                        const extColor = SESSION_COLOR[ext.label];
                                        return (
                                          <span
                                            className="inline-flex items-center gap-1"
                                            title={`${ext.label}-market move — the regular session has not opened yet (last close ${p.day_session_date ?? "unknown"})`}
                                          >
                                            <span
                                              className="text-[7px] font-bold"
                                              style={{ color: extColor }}
                                            >
                                              {ext.label}
                                            </span>
                                            <span
                                              className="font-bold"
                                              style={{ color: pnlColor(extPnl) }}
                                            >
                                              {extPnl >= 0 ? "+" : "-"}
                                              {sym}
                                              {fmtAmt(Math.abs(extPnl))}
                                              {ext.pct != null && (
                                                <span className="text-[8px] ml-0.5 font-normal">
                                                  ({ext.pct >= 0 ? "+" : ""}
                                                  {ext.pct.toFixed(2)}%)
                                                </span>
                                              )}
                                            </span>
                                          </span>
                                        );
                                      }
                                      // Blank because that market has not traded today —
                                      // say so, otherwise it reads as missing data.
                                      const staleHint = p.day_stale
                                        ? `Market has not opened yet — last session ${p.day_session_date ?? "unknown"}`
                                        : undefined;
                                      return (
                                        <span
                                          style={{ color: colors.textSecondary }}
                                          title={staleHint}
                                        >
                                          —
                                        </span>
                                      );
                                    }
                                    return (
                                      <span style={{ color: pnlColor(dayPnl) }}>
                                        {dayPnl >= 0 ? "+" : "-"}
                                        {sym}
                                        {fmtAmt(Math.abs(dayPnl))}
                                        {p.day_pct != null && (
                                          <span className="text-[8px] ml-0.5 font-normal">
                                            ({p.day_pct >= 0 ? "+" : ""}
                                            {p.day_pct.toFixed(2)}%)
                                          </span>
                                        )}
                                        {rowTone && rowSigma && (
                                          <span
                                            className={`inline-block w-[34px] text-right text-[8px] ${rowTone === "watch" ? "font-bold" : "font-normal"}`}
                                            style={{ color: Z_COLOR[rowTone] }}
                                            title={`Today's move ÷ daily sigma ±${rowSigma.sigma_pct?.toFixed(2)}% (EWMA λ ${sigma?.lambda ?? 0.94}, ${rowSigma.obs} days). Under 1σ ordinary · 2σ or more about one day in twenty.${rowSigma.coarse ? ` ≈ one price step is ${rowSigma.tick_pct?.toFixed(2)}% of this price, so the move cannot be read finer than that.` : ""}`}
                                          >
                                            {fmtZ(rowZ, rowSigma.coarse)}
                                          </span>
                                        )}
                                      </span>
                                    );
                                  })(),
                                  UNREAL:
                                    pnl != null ? (
                                      <span className="font-bold" style={{ color: pnlColor(pnl) }}>
                                        {pnl >= 0 ? "+" : "-"}
                                        {sym}
                                        {fmtAmt(Math.abs(pnl))}
                                      </span>
                                    ) : (
                                      <span style={{ color: colors.textSecondary }}>—</span>
                                    ),
                                  "% RTN":
                                    unrealPct != null ? (
                                      <span
                                        className="font-bold"
                                        style={{ color: pnlColor(unrealPct) }}
                                      >
                                        {fmtPct(unrealPct)}
                                      </span>
                                    ) : (
                                      <span style={{ color: colors.textSecondary }}>—</span>
                                    ),
                                  TARGET:
                                    targetNative != null ? (
                                      <span style={{ color: "#4ade80" }}>
                                        {sym}
                                        {fmtPx(targetNative)}
                                      </span>
                                    ) : (
                                      <span style={{ color: colors.textSecondary }}>—</span>
                                    ),
                                  "S/L":
                                    slNative != null ? (
                                      <span style={{ color: "#f87171" }}>
                                        {sym}
                                        {fmtPx(slNative)}
                                      </span>
                                    ) : (
                                      <span style={{ color: colors.textSecondary }}>—</span>
                                    ),
                                  STRATEGY: (
                                    <span
                                      className="block max-w-[120px] truncate text-[8px]"
                                      style={{ color: colors.textSecondary }}
                                      title={p.strategy_name || undefined}
                                    >
                                      {p.strategy_name || "—"}
                                    </span>
                                  ),
                                };

                                return (
                                  <React.Fragment key={p.rowKey}>
                                    <tr
                                      className={`group hover:bg-[#111] ${dimmed ? "opacity-[0.45] hover:opacity-100" : ""}`}
                                      style={{
                                        borderBottom: "1px solid #141414",
                                        height: rowH,
                                        // An image layer, not background-color, so hover:bg-[#111]
                                        // still shows underneath the tint.
                                        backgroundImage: sq
                                          ? `linear-gradient(${quadrantTint(sq.quadrant, ROT_TINT)}, ${quadrantTint(sq.quadrant, ROT_TINT)})`
                                          : undefined,
                                        boxShadow: sq
                                          ? `inset 3px 0 0 ${QUAD_COLOR[sq.quadrant]}`
                                          : undefined,
                                      }}
                                    >
                                      {displayCols.map((col, ci) =>
                                        pinFirst && ci === 0 ? (
                                          // Pinned to the left edge: scrolled sideways on a
                                          // narrow screen, the row still says which stock it
                                          // is. Opaque, so it repeats the row's tint and bar.
                                          <td
                                            key={col}
                                            className={`px-2 ${py} whitespace-nowrap sticky left-0 z-[1] bg-black group-hover:bg-[#111]`}
                                            style={{
                                              backgroundImage: sq
                                                ? `linear-gradient(${quadrantTint(sq.quadrant, ROT_TINT)}, ${quadrantTint(sq.quadrant, ROT_TINT)})`
                                                : undefined,
                                              boxShadow: sq
                                                ? `inset 3px 0 0 ${QUAD_COLOR[sq.quadrant]}`
                                                : undefined,
                                            }}
                                          >
                                            {cellMap[col]}
                                          </td>
                                        ) : (
                                          <td
                                            key={col}
                                            className={`px-2 ${py} whitespace-nowrap ${NUMERIC_COLS.has(col) ? "text-right" : ""}`}
                                          >
                                            {cellMap[col]}
                                          </td>
                                        )
                                      )}
                                      {/* Pinned to the right edge: on a table wider than the
                                screen the actions would otherwise sit off-screen. Not on
                                a touch screen: there the buttons are always shown (no
                                hover), and pinned they covered half of every row on a
                                phone — they sit at the row's end, a sideways scroll away. */}
                                      <td
                                        className={`px-2 ${py} whitespace-nowrap text-right sticky right-0 [@media(hover:none)]:static`}
                                      >
                                        <div
                                          className={`inline-flex gap-2 text-[8px] font-bold px-1 bg-[#111] ${ROW_ACTION}`}
                                        >
                                          <button
                                            type="button"
                                            style={{ color: colors.textSecondary }}
                                            title="Stock card: compare AVCO and FIFO"
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              setStockCard({
                                                accountId: p.account_id,
                                                symbol: p.symbol,
                                                subPort: subPortOf(p.note) || undefined,
                                              });
                                            }}
                                          >
                                            CARD
                                          </button>
                                          {onOpenThesis && (
                                            <button
                                              type="button"
                                              style={{
                                                color: thesis ? "#a78bfa" : colors.textSecondary,
                                              }}
                                              title={
                                                thesis ? "Open thesis" : "No thesis yet — write one"
                                              }
                                              onClick={(e) => {
                                                e.stopPropagation();
                                                onOpenThesis(p.symbol);
                                              }}
                                            >
                                              {thesis ? "THESIS" : "+THESIS"}
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            style={{ color: "#ff9900" }}
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              setEditTarget(p.lots[0]);
                                              setEditMeta({
                                                mergedAvg: p.avg_entry,
                                                volume: p.total_volume,
                                                costOverride: costOverrides[p.symbol],
                                                siblingLotIds: p.lots.slice(1).map((l) => l.id),
                                              });
                                            }}
                                          >
                                            EDIT
                                          </button>
                                          <button
                                            type="button"
                                            style={{ color: "#f87171" }}
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              setSellCtx({
                                                target: p.lots[0],
                                                avgEntry: costOverrides[p.symbol] ?? p.avg_entry,
                                                allLots: p.lots,
                                              });
                                            }}
                                          >
                                            SELL
                                          </button>
                                        </div>
                                      </td>
                                    </tr>
                                    {/* Expanded lots */}
                                    {hasMultiLots &&
                                      lotsExpanded &&
                                      p.lots.map((lot, li) => {
                                        const lotEntry = toBase(lot.price_entry, acc);
                                        const lotHint = transferCostHint([lot], pxText, fmtQty);
                                        const lotPnl =
                                          lot.unrealized_pnl_base != null
                                            ? lot.unrealized_pnl_base
                                            : currency === "THB"
                                              ? (lot.unrealized_pnl_thb ?? null)
                                              : toBase(lot.unrealized_pnl ?? 0, posCcy(lot));
                                        return (
                                          <tr
                                            key={`${lot.id}_lot`}
                                            className="group"
                                            style={{
                                              background: "#0a0a0a",
                                              borderBottom: "1px solid #0f0f0f",
                                            }}
                                          >
                                            <td
                                              colSpan={displayCols.length + 1}
                                              className="px-4 py-0.5"
                                            >
                                              <div className="flex items-center gap-4 text-[8px] font-mono">
                                                <span className="opacity-40">└ Lot {li + 1}</span>
                                                <span style={{ color: colors.textSecondary }}>
                                                  {lot.date_entry}
                                                </span>
                                                <span
                                                  className={lotHint ? TRANSFER_PX : undefined}
                                                  title={lotHint ?? undefined}
                                                >
                                                  {sym}
                                                  {fmtPx(lotEntry)} × {fmtQty(lot.volume)}
                                                </span>
                                                <span style={{ color: colors.textSecondary }}>
                                                  Cost {sym}
                                                  {fmtAmt(lotEntry * lot.volume)}
                                                </span>
                                                {lotPnl != null && (
                                                  <span style={{ color: pnlColor(lotPnl) }}>
                                                    {lotPnl >= 0 ? "+" : "-"}
                                                    {sym}
                                                    {fmtAmt(Math.abs(lotPnl))}
                                                    {lot.unrealized_pct != null &&
                                                      ` (${lot.unrealized_pct >= 0 ? "+" : ""}${lot.unrealized_pct.toFixed(2)}%)`}
                                                  </span>
                                                )}
                                                <div
                                                  className={`ml-auto flex gap-2 font-bold ${ROW_ACTION}`}
                                                >
                                                  <button
                                                    type="button"
                                                    style={{ color: "#ff9900" }}
                                                    onClick={(e) => {
                                                      e.stopPropagation();
                                                      setEditTarget(lot);
                                                    }}
                                                  >
                                                    EDIT
                                                  </button>
                                                  <button
                                                    type="button"
                                                    style={{ color: "#f87171" }}
                                                    onClick={(e) => {
                                                      e.stopPropagation();
                                                      setSellCtx({
                                                        target: lot,
                                                        avgEntry:
                                                          costOverrides[lot.symbol] ?? undefined,
                                                      });
                                                    }}
                                                  >
                                                    SELL
                                                  </button>
                                                </div>
                                              </div>
                                            </td>
                                          </tr>
                                        );
                                      })}
                                  </React.Fragment>
                                );
                              })}
                          </React.Fragment>
                        );
                      })}
                  </tbody>
                );
              })}
            </table>
          </div>
        </div>
      )}

      {sellCtx && (
        <SellModal
          target={sellCtx.target}
          avgEntry={sellCtx.avgEntry}
          allLots={sellCtx.allLots}
          colors={colors}
          onClose={() => setSellCtx(null)}
          onSold={load}
        />
      )}
      {stockCard && (
        <StockCardModal {...stockCard} colors={colors} onClose={() => setStockCard(null)} />
      )}
      {editTarget && (
        <TradeEditModal
          trade={editTarget}
          colors={colors}
          mergedAvg={editMeta?.mergedAvg}
          mergedVolume={editMeta?.volume}
          costOverride={editMeta?.costOverride}
          siblingLotIds={editMeta?.siblingLotIds}
          onClose={() => {
            setEditTarget(null);
            setEditMeta(null);
          }}
          onSaved={load}
        />
      )}
    </div>
  );
}
