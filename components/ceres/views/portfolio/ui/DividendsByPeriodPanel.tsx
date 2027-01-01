"use client";

import { type CSSProperties, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Tooltip, XAxis, YAxis } from "recharts";
import { LazyResponsiveContainer as ResponsiveContainer } from "../../../ui/LazyResponsiveContainer";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt, fmtAxis, fmtPx } from "../helpers";
import type { DividendTotals } from "../queries";
import {
  type DivPeriod,
  OTHER_KEY,
  PENDING_KEY,
  bandAmount,
  stackPeriods,
} from "./dividend-growth";

// PORT → ANALYTICS → DIVIDENDS (2026-12-09): dividends per month / quarter /
// year, each bar split by the asset that paid it (the top 8 by total, the rest
// as OTHER). It took over the month-by-asset lists that sat under DIVIDEND
// GROWTH. Click a bar → that period's payouts on the right; click an asset in
// the legend → only its band lights up and the right column is its history.
// The sums are the server's (`/dividends/totals`); what is declared but not paid
// yet is the รอรับ band, never part of a received total.

const PALETTE = [
  "#60a5fa",
  "#4ade80",
  "#f59e0b",
  "#f472b6",
  "#a78bfa",
  "#2dd4bf",
  "#fb923c",
  "#facc15",
];
const OTHER_COLOR = "#52525b";
const PENDING_COLOR = "var(--bb-text-sec)";

export function DividendsByPeriodPanel({
  totals,
  period,
  colors,
  sym,
  tooltipContentStyle,
  startYear = "ALL",
}: {
  totals: DividendTotals;
  period: DivPeriod;
  colors: Colors;
  sym: string;
  tooltipContentStyle: Record<string, unknown>;
  /** The year picked at the top of the page. */
  startYear?: string;
}) {
  // Year (2026-12-09): ALL, or one calendar year by pay date. The top assets
  // and their colours are picked inside the year shown.
  const years = totals.years.map((y) => y.period).reverse();
  const [yearWant, setYear] = useState<string>(startYear);
  const year = yearWant !== "ALL" && years.includes(yearWant) ? yearWant : "ALL";
  const inYear = totals.years.find((y) => y.period === year);
  const { bars, keys } = useMemo(() => {
    const all = { M: totals.months, Q: totals.quarters, Y: totals.years }[period];
    return stackPeriods(year === "ALL" ? all : all.filter((b) => b.period.startsWith(year)));
  }, [totals, period, year]);
  const colorOf = useMemo(() => {
    const m: Record<string, string> = {};
    keys.forEach((k, i) => {
      m[k] =
        k === PENDING_KEY
          ? PENDING_COLOR
          : k === OTHER_KEY
            ? OTHER_COLOR
            : PALETTE[i % PALETTE.length];
    });
    return m;
  }, [keys]);
  const [periodWant, setPeriod] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  // A period that is no longer on the chart (M → Y) falls back to the latest.
  const paid = bars.filter((b) => b.received > 0);
  const selected = bars.find((b) => b.period === periodWant) ?? paid.at(-1) ?? bars.at(-1) ?? null;
  const focused = focus && keys.includes(focus) ? focus : null;

  const chart = useMemo(() => bars.map((b) => ({ period: b.period, ...b.stack })), [bars]);

  // The focused asset's payouts, period by period (OTHER = the small payers).
  const history = useMemo(() => {
    if (!focused) return [];
    const named = new Set(keys.filter((k) => k !== OTHER_KEY && k !== PENDING_KEY));
    return bars
      .map((b) => {
        const ps = b.payouts.filter(
          (p) =>
            bandAmount(p, focused) > 0 &&
            (focused === PENDING_KEY ||
              (focused === OTHER_KEY ? !named.has(p.asset) : p.asset === focused))
        );
        return {
          period: b.period,
          amount: b.stack[focused] ?? 0,
          dps: named.has(focused) ? (ps[0]?.per_unit ?? null) : null,
          currency: ps[0]?.currency ?? "",
          who: ps.map((p) => p.asset),
        };
      })
      .filter((h) => h.amount > 0)
      .reverse();
  }, [bars, keys, focused]);

  const money = (v: number) => `${sym}${fmtAmt(v)}`;
  const totalText = (b: { received: number; pending: number }) =>
    [
      (b.received > 0 || !b.pending) && money(b.received),
      b.pending > 0 && `${PENDING_KEY} ${money(b.pending)}`,
    ]
      .filter(Boolean)
      .join(" · ");
  const tip = { ...tooltipContentStyle, padding: "4px 6px" } as CSSProperties;

  return (
    <div className={`${ANALYTICS_SIDE_COLS} font-mono`}>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[8px] mb-1.5">
          {["ALL", ...years].map((y) => (
            <button
              type="button"
              key={y}
              onClick={() => setYear(y)}
              aria-pressed={year === y}
              className="font-bold tracking-wider"
              style={{ color: year === y ? colors.accent : "#666" }}
            >
              {y}
            </button>
          ))}
          {inYear && (
            <span style={{ color: colors.textSecondary }}>
              {totalText(inYear)} in {year}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[8px] mb-1">
          {keys.map((k) => (
            <button
              type="button"
              key={k}
              onClick={() => setFocus((f) => (f === k ? null : k))}
              aria-pressed={focused === k}
              className="font-bold"
              style={{
                color: colorOf[k],
                opacity: focused && focused !== k ? 0.35 : 1,
              }}
              title={
                focused === k
                  ? "show every asset"
                  : k === PENDING_KEY
                    ? "ประกาศแล้ว ยังไม่ถึงวันจ่าย — ยังไม่นับเป็นเงินสด"
                    : `${k}: only this band, and its history`
              }
            >
              ■ {k}
            </button>
          ))}
        </div>
        <ResponsiveContainer width="100%" height={200}>
          <BarChart
            data={chart}
            margin={{ top: 4, right: 4, left: 0, bottom: 0 }}
            // biome-ignore lint/suspicious/noExplicitAny: recharts click state
            onClick={(st: any) => {
              const p = st?.activeLabel as string | undefined;
              if (p) setPeriod(p);
            }}
            style={{ cursor: "pointer" }}
          >
            <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
            <XAxis dataKey="period" tick={{ fill: "#666", fontSize: 7 }} tickLine={false} />
            <YAxis
              tick={{ fill: "#666", fontSize: 7 }}
              tickLine={false}
              axisLine={false}
              domain={[0, "auto"]}
              tickFormatter={(v: number) => fmtAxis(v)}
            />
            <Tooltip
              cursor={{ fill: "#ffffff08" }}
              // biome-ignore lint/suspicious/noExplicitAny: recharts tooltip props
              content={({ active, label }: any) => {
                if (!active) return null;
                const b = bars.find((x) => x.period === label);
                if (!b) return null;
                return (
                  <div style={tip}>
                    <div>
                      {label} · {totalText(b)}
                    </div>
                    {b.payouts.slice(0, 8).map((p) => (
                      <div key={p.asset} style={{ color: "#aaa", paddingLeft: 8 }}>
                        {p.asset} {money(p.amount)}
                        {p.pending > 0 && ` · ${PENDING_KEY}`}
                      </div>
                    ))}
                    {b.payouts.length > 8 && (
                      <div style={{ color: "#666", paddingLeft: 8 }}>
                        +{b.payouts.length - 8} more
                      </div>
                    )}
                    <div style={{ color: "#666" }}>click: list it on the right</div>
                  </div>
                );
              }}
            />
            {keys.map((k, i) => (
              <Bar
                key={k}
                dataKey={k}
                stackId="div"
                fill={colorOf[k]}
                isAnimationActive={false}
                maxBarSize={28}
                radius={i === keys.length - 1 ? [2, 2, 0, 0] : undefined}
              >
                {chart.map((row) => (
                  <Cell
                    key={row.period}
                    fillOpacity={
                      (focused && focused !== k ? 0.15 : 0.85) *
                      (selected && row.period !== selected.period && !focused ? 0.6 : 1)
                    }
                  />
                ))}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>

      <div className="min-w-0 text-[9px]">
        {focused ? (
          <>
            <div className="flex items-baseline justify-between mb-1">
              <span className="font-bold" style={{ color: colorOf[focused] }}>
                {focused}
                <span className="ml-2 font-normal" style={{ color: "#666" }}>
                  every period it paid
                </span>
              </span>
              <span style={{ color: colors.text }}>
                {money(history.reduce((t, h) => t + h.amount, 0))}
              </span>
            </div>
            <div className="overflow-y-auto" style={{ maxHeight: 210 }}>
              {history.map((h) => (
                <div
                  key={h.period}
                  className="flex items-baseline justify-between gap-2 py-[3px]"
                  style={{ borderBottom: "1px solid #151515" }}
                  title={h.who.join(" ")}
                >
                  <span style={{ color: colors.textSecondary }}>{h.period}</span>
                  <span className="ml-auto" style={{ color: "#777" }}>
                    {h.dps == null ? `${h.who.length} assets` : `${fmtPx(h.dps)} ${h.currency}/u`}
                  </span>
                  <span className="w-[84px] text-right" style={{ color: colors.text }}>
                    {money(h.amount)}
                  </span>
                </div>
              ))}
            </div>
          </>
        ) : (
          selected && (
            <>
              <div className="flex items-baseline justify-between mb-1">
                <span className="font-bold" style={{ color: colors.accent }}>
                  {selected.period}
                  <span className="ml-2 font-normal" style={{ color: "#666" }}>
                    {selected.payouts.length} payer{selected.payouts.length === 1 ? "" : "s"}
                  </span>
                </span>
                <span style={{ color: colors.text }}>{totalText(selected)}</span>
              </div>
              <div className="overflow-y-auto" style={{ maxHeight: 210 }}>
                {selected.payouts.map((p) => {
                  const k = keys.includes(p.asset)
                    ? p.asset
                    : p.pending === p.amount
                      ? PENDING_KEY
                      : OTHER_KEY;
                  const share = selected.total > 0 ? (p.amount / selected.total) * 100 : 0;
                  return (
                    <div
                      key={p.asset}
                      className="flex items-center gap-2 py-[3px]"
                      style={{ borderBottom: "1px solid #151515" }}
                      title={`${p.payments} payment${p.payments === 1 ? "" : "s"} · last ${p.last_day} · ${fmtPx(p.per_unit)} ${p.currency} per unit`}
                    >
                      <span className="w-[64px] truncate font-bold" style={{ color: colorOf[k] }}>
                        {p.asset}
                      </span>
                      {p.pending > 0 && <span className="text-bb-text-sec">{PENDING_KEY}</span>}
                      <span className="flex-1 h-[4px] relative" style={{ background: "#151515" }}>
                        <span
                          className="absolute left-0 top-0 h-full"
                          style={{ width: `${share}%`, background: colorOf[k], opacity: 0.7 }}
                        />
                      </span>
                      <span className="w-[30px] text-right" style={{ color: "#777" }}>
                        {share.toFixed(0)}%
                      </span>
                      <span className="w-[78px] text-right" style={{ color: colors.text }}>
                        {money(p.amount)}
                      </span>
                    </div>
                  );
                })}
              </div>
            </>
          )
        )}
      </div>
    </div>
  );
}
