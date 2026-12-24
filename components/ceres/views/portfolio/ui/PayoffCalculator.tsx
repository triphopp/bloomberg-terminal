"use client";
import { LineStyle } from "lightweight-charts";
import { ChevronDown, ChevronRight, Plus, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChartPanel } from "../../../chart/ChartPanel";
import type { ChartPriceLine } from "../../../chart/ModularChart";
import type { BarInterval, TimePeriod } from "../../../chart/types";
import { type QuoteTick, useQuoteStream } from "../../../hooks/useQuoteStream";
import { SplitDivider, type SplitSpec, useSplitShare } from "../../options/split-divider";
import type { Colors } from "../helpers";
import { fmtAmt, fmtPx, pnlColor } from "../helpers";
import { LegsLeverage } from "./OptionLeverage";
import { PayoffChart } from "./PayoffChart";
import {
  type CalcState,
  type LegInput,
  type PayoffCalcFill,
  calcStateFromFill,
  newLeg,
} from "./payoff-fill";
import { type PayoffLeg, usePayoff } from "./usePayoff";

export type { PayoffCalcFill } from "./payoff-fill";

// PAYOFF CALCULATOR — type in an option (or a few legs) and see its payoff
// before trading it. Nothing is booked; fills are still entered in
// PORTFOLIO → ENTRY. The expiry curve is drawn locally on every keystroke;
// the T+0 line and POP arrive from `/api/options/payoff` when the contract
// is quoted on the chain.
//
// Beside the legs sits one chart area with two views, switched by its header:
// PAYOFF (default) and PRICE — the underlying's own chart, the MKT chart panel
// (same indicators, same timeframe control) with the strikes and breakevens
// drawn on it — so the trade can be read against the price without opening
// MKT in a second window. The stats row stays on top in both views. The price
// chart is mounted only while shown, so the payoff view fetches no history.

const STORAGE_KEY = "bloomberg_payoff_calc";

const DEFAULT_STATE: CalcState = { underlying: "", spot: "", legs: [newLeg()] };

const CHART_TF_KEY = `${STORAGE_KEY}_chart_tf`;
const DEFAULT_TF: { timePeriod: TimePeriod; barInterval: BarInterval } = {
  timePeriod: "3m",
  barInterval: "1d",
};
/** Chart area body — the payoff chart and the price chart take the same height,
 *  so switching between them does not move the page. */
const UNDERLYING_CHART_H = 340;
const STRIKE_COLOR = "#38bdf8";
/** Which chart the right column shows. */
type ChartView = "payoff" | "price";
const VIEW_KEY = `${STORAGE_KEY}_view`;
/** Left column (the legs) as % of the width — the divider moves it. A new key:
 *  the old one held a share sized for legs + the price chart (62%). */
const SPLIT: SplitSpec = { key: `${STORAGE_KEY}_split_v2`, def: 42, min: 25, max: 75 };

const num = (v: string) => {
  const n = Number.parseFloat(v);
  return Number.isFinite(n) ? n : null;
};

export function PayoffCalculator({
  colors,
  accountId,
  held = false,
  fill,
  onClear,
}: {
  colors: Colors;
  /** Whose NAV the legs are measured against. */
  accountId: string;
  /** The legs shown are a lot already in the book. */
  held?: boolean;
  /** When this changes (a new object), the calculator is replaced by it and
   *  opened. `null` = empty calculator. `undefined` = leave it alone. */
  fill?: PayoffCalcFill | null;
  /** CLEAR was pressed. */
  onClear?: () => void;
}) {
  const [open, setOpen] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      return localStorage.getItem(`${STORAGE_KEY}_open`) !== "0";
    } catch {
      return true;
    }
  });
  const [st, setSt] = useState<CalcState>(() => {
    if (typeof window === "undefined") return DEFAULT_STATE;
    try {
      const s = localStorage.getItem(STORAGE_KEY);
      if (s) {
        const parsed = JSON.parse(s) as CalcState;
        if (Array.isArray(parsed.legs) && parsed.legs.length) return parsed;
      }
    } catch {
      /* ignore */
    }
    return DEFAULT_STATE;
  });

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(st));
    } catch {
      /* ignore */
    }
  }, [st]);
  // A row picked (or un-picked) in the positions table replaces what is typed.
  // Keyed on the object, so the first render with `undefined` does nothing and
  // the state restored from localStorage survives a reload.
  useEffect(() => {
    if (fill === undefined) return;
    setSt(fill ? calcStateFromFill(fill) : DEFAULT_STATE);
    if (fill) setOpen(true);
  }, [fill]);

  useEffect(() => {
    try {
      localStorage.setItem(`${STORAGE_KEY}_open`, open ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [open]);

  const underlying = st.underlying.trim().toUpperCase();

  // The chart follows the typed symbol after a pause, so typing "AAPL" does
  // not fetch history for A, AA and AAP on the way.
  const [chartSymbol, setChartSymbol] = useState(underlying);
  useEffect(() => {
    const t = setTimeout(() => setChartSymbol(underlying), 500);
    return () => clearTimeout(t);
  }, [underlying]);
  // Divider between the underlying chart and the payoff chart (the OPT page's
  // splitter): drag, arrow keys, double-click = default. Kept in localStorage.
  const gridRef = useRef<HTMLDivElement>(null);
  const [split, setSplit] = useSplitShare(SPLIT);

  const [chartTf, setChartTf] = useState(() => {
    if (typeof window === "undefined") return DEFAULT_TF;
    try {
      const s = localStorage.getItem(CHART_TF_KEY);
      if (s) return { ...DEFAULT_TF, ...(JSON.parse(s) as typeof DEFAULT_TF) };
    } catch {
      /* ignore */
    }
    return DEFAULT_TF;
  });
  useEffect(() => {
    try {
      localStorage.setItem(CHART_TF_KEY, JSON.stringify(chartTf));
    } catch {
      /* ignore */
    }
  }, [chartTf]);
  const [view, setView] = useState<ChartView>(() => {
    if (typeof window === "undefined") return "payoff";
    try {
      return localStorage.getItem(VIEW_KEY) === "price" ? "price" : "payoff";
    } catch {
      return "payoff";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(VIEW_KEY, view);
    } catch {
      /* ignore */
    }
  }, [view]);
  const setLeg = (id: string, patch: Partial<LegInput>) =>
    setSt((s) => ({ ...s, legs: s.legs.map((l) => (l.id === id ? { ...l, ...patch } : l)) }));

  // Only complete legs are priced; a half-typed row is skipped, not zeroed.
  const legs: PayoffLeg[] = useMemo(
    () =>
      underlying
        ? st.legs.flatMap((l) => {
            const strike = num(l.strike);
            const premium = num(l.premium);
            const contracts = num(l.contracts);
            const mult = num(l.multiplier) ?? 100;
            if (!strike || strike <= 0 || premium === null || premium < 0) return [];
            if (!contracts || contracts <= 0 || !/^\d{4}-\d{2}-\d{2}$/.test(l.expiry)) return [];
            return [
              {
                underlying,
                expiry: l.expiry,
                strike,
                option_type: l.option_type,
                quantity: l.side === "BUY" ? contracts : -contracts, // signed
                entry_price: premium,
                multiplier: mult > 0 ? mult : 100,
                fees: 0,
              },
            ];
          })
        : [],
    [underlying, st.legs]
  );

  // The underlying's price, live from the Yahoo stream (1–2 s). A typed SPOT
  // still wins. Option premiums here are the ones typed in, not streamed.
  const [streamPx, setStreamPx] = useState<{ sym: string; px: number } | null>(null);
  const onTicks = useCallback(
    (t: Record<string, QuoteTick>) => {
      const q = t[underlying];
      if (q && q.price > 0) setStreamPx({ sym: underlying, px: q.price });
    },
    [underlying]
  );
  useQuoteStream(underlying ? [underlying] : [], onTicks, open && !!underlying);
  const streamSpot = streamPx?.sym === underlying ? streamPx.px : null;

  const spotOverride = num(st.spot);
  const { payoff, loading, spot, error, retry } = usePayoff(legs.length ? legs : null, {
    spot: spotOverride && spotOverride > 0 ? spotOverride : null,
    streamSpot,
  });

  // Strikes (one line per price, legs on it named together) and breakevens,
  // drawn across the underlying's candles.
  const chartLines: ChartPriceLine[] = useMemo(() => {
    const byStrike = new Map<number, string[]>();
    for (const l of legs) {
      const tag = `${l.quantity < 0 ? "−" : "+"}${l.option_type === "call" ? "C" : "P"}`;
      byStrike.set(l.strike, [...(byStrike.get(l.strike) ?? []), tag]);
    }
    const lines: ChartPriceLine[] = [...byStrike].map(([k, tags]) => ({
      price: k,
      color: STRIKE_COLOR,
      title: `K ${tags.join("/")}`,
    }));
    for (const b of payoff?.breakevens ?? []) {
      lines.push({
        price: b.price,
        color: colors.accent,
        title: "BE",
        lineStyle: LineStyle.Dashed,
      });
    }
    return lines;
  }, [legs, payoff, colors.accent]);

  // Premium paid (−) or received (+) to open the whole set.
  const netPremium = legs.reduce((a, l) => a - l.quantity * l.entry_price * l.multiplier, 0);

  const iField = "text-[10px] font-mono px-1.5 py-0.5 border outline-none w-full";
  const iStyle = { background: "#0a0a0a", color: colors.text, borderColor: colors.border };
  const head = (h: string) => (
    <th
      key={h}
      className="text-left py-0.5 pr-1 font-normal"
      style={{ color: colors.textSecondary }}
    >
      {h}
    </th>
  );

  return (
    <div className="border rounded mb-2" style={{ borderColor: colors.border }}>
      <button
        aria-pressed={open}
        type="button"
        onClick={() => setOpen((o) => !o)}
        // flex-wrap + text-left: on a phone the note goes under the title
        // instead of squeezing it into two centred lines.
        className="w-full flex flex-wrap items-center gap-1 px-2 py-1 text-left text-[10px] font-bold"
        style={{ color: colors.accent }}
      >
        {open ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
        <span className="whitespace-nowrap">PAYOFF CALCULATOR</span>
        <span className="font-normal text-[9px]" style={{ color: colors.textSecondary }}>
          · กรอกข้อมูล option แล้วดู payoff ก่อนเทรด — ไม่บันทึกเป็นเทรด
        </span>
      </button>

      {open && (
        <div
          ref={gridRef}
          className="grid gap-3 px-2 pb-2 lg:gap-x-1 lg:[grid-template-columns:minmax(0,var(--split-l))_5px_minmax(260px,var(--split-r))]"
          style={
            {
              "--split-l": `${split}fr`,
              "--split-r": `${100 - split}fr`,
            } as React.CSSProperties
          }
        >
          {/* Inputs + the underlying's chart */}
          <div className="min-w-0">
            <div className="flex items-end gap-2 mb-2">
              <label className="text-[8px]" style={{ color: colors.textSecondary }}>
                UNDERLYING *
                <input
                  className={`${iField} uppercase font-bold`}
                  style={iStyle}
                  placeholder="AAPL"
                  value={st.underlying}
                  onChange={(e) =>
                    setSt((s) => ({ ...s, underlying: e.target.value.toUpperCase() }))
                  }
                />
              </label>
              <label
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
                title="Leave blank to use the live price. Type one to see the payoff around a price of your own."
              >
                SPOT (ว่าง = ราคาล่าสุด
                {streamSpot && !(spotOverride && spotOverride > 0) ? " · LIVE" : ""})
                <input
                  className={iField}
                  style={iStyle}
                  type="number"
                  step="any"
                  placeholder={spot ? fmtPx(spot) : "auto"}
                  value={st.spot}
                  onChange={(e) => setSt((s) => ({ ...s, spot: e.target.value }))}
                />
              </label>
              <button
                type="button"
                onClick={() => {
                  setSt(DEFAULT_STATE);
                  onClear?.();
                }}
                className="px-2 py-0.5 text-[8px] font-bold border rounded shrink-0"
                style={{ borderColor: colors.border, color: colors.textSecondary }}
              >
                CLEAR
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-[9px] font-mono">
                <thead>
                  <tr style={{ borderBottom: `1px solid ${colors.border}` }}>
                    {[
                      "SIDE",
                      "TYPE",
                      "STRIKE *",
                      "EXPIRY *",
                      "PREMIUM *",
                      "CONTRACTS",
                      "MULT",
                      "",
                    ].map(head)}
                  </tr>
                </thead>
                <tbody>
                  {st.legs.map((l) => (
                    <tr key={l.id}>
                      <td className="py-0.5 pr-1">
                        <select
                          className={`${iField} min-w-[3.9rem]`}
                          style={{ ...iStyle, color: l.side === "BUY" ? "#4ade80" : "#FF4444" }}
                          value={l.side}
                          onChange={(e) =>
                            setLeg(l.id, { side: e.target.value as LegInput["side"] })
                          }
                        >
                          <option value="BUY">BUY</option>
                          <option value="SELL">SELL</option>
                        </select>
                      </td>
                      <td className="py-0.5 pr-1">
                        <select
                          className={`${iField} min-w-[3.9rem]`}
                          style={iStyle}
                          value={l.option_type}
                          onChange={(e) =>
                            setLeg(l.id, { option_type: e.target.value as LegInput["option_type"] })
                          }
                        >
                          <option value="call">CALL</option>
                          <option value="put">PUT</option>
                        </select>
                      </td>
                      <td className="py-0.5 pr-1">
                        <input
                          className={`${iField} min-w-[3.8rem]`}
                          style={iStyle}
                          type="number"
                          step="any"
                          placeholder="150"
                          value={l.strike}
                          onChange={(e) => setLeg(l.id, { strike: e.target.value })}
                        />
                      </td>
                      <td className="py-0.5 pr-1">
                        <input
                          className={`${iField} min-w-[6.8rem]`}
                          style={iStyle}
                          type="date"
                          min="2000-01-01"
                          value={l.expiry}
                          onChange={(e) => setLeg(l.id, { expiry: e.target.value })}
                        />
                      </td>
                      <td className="py-0.5 pr-1">
                        <input
                          className={`${iField} min-w-[3.8rem]`}
                          style={iStyle}
                          type="number"
                          step="any"
                          min={0}
                          placeholder="5.20"
                          title="Price per share (the quoted premium), not per contract"
                          value={l.premium}
                          onChange={(e) => setLeg(l.id, { premium: e.target.value })}
                        />
                      </td>
                      <td className="py-0.5 pr-1">
                        <input
                          className={`${iField} min-w-[2.8rem]`}
                          style={iStyle}
                          type="number"
                          step="any"
                          min={0}
                          value={l.contracts}
                          onChange={(e) => setLeg(l.id, { contracts: e.target.value })}
                        />
                      </td>
                      <td className="py-0.5 pr-1">
                        <input
                          className={`${iField} min-w-[2.8rem]`}
                          style={iStyle}
                          type="number"
                          step="any"
                          value={l.multiplier}
                          onChange={(e) => setLeg(l.id, { multiplier: e.target.value })}
                        />
                      </td>
                      <td className="py-0.5">
                        {st.legs.length > 1 && (
                          <button
                            type="button"
                            onClick={() =>
                              setSt((s) => ({ ...s, legs: s.legs.filter((x) => x.id !== l.id) }))
                            }
                            className="opacity-50 hover:opacity-100"
                            title="Remove leg"
                          >
                            <X className="w-3 h-3" style={{ color: colors.textSecondary }} />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex items-center justify-between mt-1.5">
              <button
                type="button"
                onClick={() =>
                  setSt((s) => ({ ...s, legs: [...s.legs, newLeg(s.legs[s.legs.length - 1])] }))
                }
                className="flex items-center gap-1 px-2 py-0.5 text-[8px] font-bold border rounded"
                style={{ borderColor: colors.accent, color: colors.accent }}
                title="Add another leg — spreads, straddles, collars"
              >
                <Plus className="w-2.5 h-2.5" />
                LEG
              </button>
              {legs.length > 0 && (
                <span className="text-[9px] font-mono" style={{ color: colors.textSecondary }}>
                  {netPremium >= 0 ? "NET CREDIT " : "NET DEBIT "}
                  <span className="font-bold" style={{ color: pnlColor(netPremium) }}>
                    ${fmtAmt(Math.abs(netPremium))}
                  </span>
                  {loading && " · loading"}
                </span>
              )}
            </div>
            {legs.length > 0 && (
              <LegsLeverage
                accountId={accountId}
                payoff={payoff}
                netPremium={netPremium}
                underlying={underlying}
                held={held}
              />
            )}
            {legs.length < st.legs.length && underlying && (
              <div className="text-[8px] mt-1" style={{ color: "#f59e0b" }}>
                {st.legs.length - legs.length} leg ยังกรอกไม่ครบ (strike, expiry, premium) —
                ยังไม่นับในกราฟ
              </div>
            )}
          </div>

          <div className="hidden lg:flex">
            <SplitDivider
              share={split}
              onChange={setSplit}
              rowRef={gridRef}
              colors={colors}
              spec={SPLIT}
              label="ปรับความกว้างช่องกรอก / กราฟ"
            />
          </div>

          {/* Chart area — PAYOFF or the underlying's PRICE chart */}
          <div className="min-w-0">
            <div className="flex items-center gap-3 mb-1.5 text-[9px] font-mono font-bold">
              {(
                [
                  ["payoff", "PAYOFF", "Profit / loss of the legs against the underlying's price"],
                  [
                    "price",
                    underlying ? `PRICE · ${underlying}` : "PRICE",
                    "The underlying's chart, with the strikes and breakevens drawn on it",
                  ],
                ] as const
              ).map(([v, label, title]) => (
                <button
                  key={v}
                  type="button"
                  aria-pressed={view === v}
                  onClick={() => setView(v)}
                  title={title}
                  style={{ color: view === v ? colors.accent : colors.textSecondary }}
                >
                  {label}
                </button>
              ))}
            </div>
            {view === "payoff" ? (
              <PayoffChart data={payoff} colors={colors} height={UNDERLYING_CHART_H - 20} narrow />
            ) : (
              <>
                <PayoffChart data={payoff} colors={colors} narrow statsOnly />
                <div
                  className="border rounded overflow-hidden"
                  style={{ borderColor: colors.border, height: UNDERLYING_CHART_H }}
                >
                  {chartSymbol ? (
                    <ChartPanel
                      symbol={chartSymbol}
                      timePeriod={chartTf.timePeriod}
                      barInterval={chartTf.barInterval}
                      onTimeframeChange={setChartTf}
                      priceLines={chartSymbol === underlying ? chartLines : undefined}
                    />
                  ) : (
                    <div
                      className="h-full flex items-center justify-center text-[10px]"
                      style={{ color: colors.textSecondary }}
                    >
                      กรอก UNDERLYING เพื่อดูกราฟราคา — strike และ breakeven จะขึ้นเป็นเส้นบนกราฟ
                    </div>
                  )}
                </div>
              </>
            )}
            {error && !loading && (
              <div className="text-[9px] mt-1" style={{ color: "#f59e0b" }}>
                {payoff
                  ? "โหลดเส้น today / POP ไม่สำเร็จ — เส้น at expiry ยังถูกต้อง"
                  : "ดึงราคา spot ไม่ได้ — กรอก SPOT เอง หรือ"}{" "}
                <button type="button" onClick={retry} className="underline font-bold">
                  RETRY
                </button>
                <span className="ml-1" style={{ color: colors.textSecondary }}>
                  ({error.slice(0, 120)})
                </span>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
