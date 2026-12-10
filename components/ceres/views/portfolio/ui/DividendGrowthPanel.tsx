"use client";

import type { CSSProperties } from "react";
import { Bar, CartesianGrid, ComposedChart, Line, Tooltip, XAxis, YAxis } from "recharts";
import { LazyResponsiveContainer as ResponsiveContainer } from "../../../ui/LazyResponsiveContainer";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt, fmtAxis, pnlColor } from "../helpers";
import type { DividendGrowth, TtmPoint } from "./dividend-growth";

// The body of PORT → ANALYTICS → DIVIDEND GROWTH. All figures come from
// `dividend-growth.ts`; this file only lays them out.
//
// 2026-12-09: cut to the trend and the figures beside it. Gone: the
// month-by-asset lists under the chart (the chart's hover already says it, and
// DIVIDENDS stacks every period by asset), the WHY IT CHANGED bridge and the
// per-asset table. The headline was "GROWTH" = all dividends now ÷ all before,
// which read +219% when nearly all of it was stocks taken over in 2026-02 —
// money added, not dividends grown. Dividend growth is now the same stocks'
// DPS change; the total is labelled INCOME CHANGE and says how much is new.

const PAID_COLOR = "#4ade80";
const TTM_COLOR = "#60a5fa";
const PARTIAL_COLOR = "#71717a";
const UP = "#22c55e";
const DOWN = "#ef4444";

const signed = (sym: string, v: number) => `${v >= 0 ? "+" : "−"}${sym}${fmtAmt(Math.abs(v))}`;
const pct = (v: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);

function Swatch({
  color,
  dashed = false,
  bar = false,
}: { color: string; dashed?: boolean; bar?: boolean }) {
  return (
    <svg
      width={bar ? 8 : 16}
      height={8}
      className="inline-block align-middle mr-1"
      aria-hidden="true"
    >
      {bar ? (
        <rect x={0} y={0} width={8} height={8} fill={color} fillOpacity={0.5} />
      ) : (
        <line
          x1={0}
          y1={4}
          x2={16}
          y2={4}
          stroke={color}
          strokeWidth={2}
          strokeDasharray={dashed ? "4 3" : undefined}
        />
      )}
    </svg>
  );
}

function Kpi({
  label,
  value,
  color,
  sub,
  title,
  colors,
}: {
  label: string;
  value: string;
  color?: string;
  sub?: string;
  title?: string;
  colors: Colors;
}) {
  return (
    <div className="min-w-0" title={title}>
      <div className="text-[8px] tracking-wider" style={{ color: colors.textSecondary }}>
        {label}
      </div>
      <div className="text-[12px] font-bold" style={{ color: color ?? colors.text }}>
        {value}
      </div>
      {sub && (
        <div className="text-[8px] truncate" style={{ color: "#666" }}>
          {sub}
        </div>
      )}
    </div>
  );
}

export function DividendGrowthPanel({
  growth,
  ttm,
  colors,
  sym,
  tooltipContentStyle,
}: {
  growth: DividendGrowth;
  ttm: TtmPoint[];
  colors: Colors;
  sym: string;
  tooltipContentStyle: Record<string, unknown>;
}) {
  const g = growth;
  const span = (w: { start: string; end: string }) => `${w.start} → ${w.end}`;

  // The TTM line is drawn grey and dashed while it still holds fewer than 12
  // months; the two parts share the first full point so the line is unbroken.
  const firstFull = ttm.findIndex((p) => !p.partial);
  const ttmChart = ttm.map((p, i) => ({
    month: p.month,
    paid: p.paid,
    full: p.partial ? null : p.ttm,
    partial: p.partial || i === firstFull ? p.ttm : null,
    paidBy: p.paidBy,
    ttmBy: p.ttmBy,
  }));

  const b = g.bridge;
  const change = g.totalCurrent - g.totalPrior;
  // The part of the income change that is stocks paid in one window only.
  const fromNew = b.newPayers + b.stopped;
  const mostlyNew = Math.abs(change) > 0 && Math.abs(fromNew) / Math.abs(change) >= 0.5;

  return (
    <div className="flex flex-col gap-4 font-mono">
      {g.priorIncomplete && (
        <div className="text-[8px]" style={{ color: "#f59e0b" }}>
          ⚠ ช่วงก่อนหน้าเริ่ม {g.prior.start} แต่ปันผลแรกที่บันทึกไว้คือ {g.firstPayout} —
          ถ้าก่อนหน้านั้นมีปันผลที่ไม่ได้บันทึก ตัวเลขช่วงก่อนจะต่ำเกินจริง
        </div>
      )}

      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0">
          <div
            className="flex flex-wrap items-center gap-x-3 text-[8px] mb-1"
            style={{ color: colors.textSecondary }}
          >
            <span className="font-bold" style={{ color: colors.accent }}>
              TREND
            </span>
            <span style={{ color: TTM_COLOR }}>
              <Swatch color={TTM_COLOR} />
              ROLLING 12 MONTHS
            </span>
            <span
              style={{ color: PARTIAL_COLOR }}
              title="ยังมีข้อมูลไม่ครบ 12 เดือน — เส้นขึ้นเพราะข้อมูลสะสม ไม่ใช่ปันผลโต"
            >
              <Swatch color={PARTIAL_COLOR} dashed />
              &lt; 12 MONTHS OF DATA
            </span>
            <span style={{ color: PAID_COLOR }}>
              <Swatch color={PAID_COLOR} bar />
              PAID IN MONTH
            </span>
          </div>
          <ResponsiveContainer width="100%" height={210}>
            <ComposedChart data={ttmChart} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
              <XAxis dataKey="month" tick={{ fill: "#666", fontSize: 7 }} tickLine={false} />
              <YAxis
                tick={{ fill: "#666", fontSize: 7 }}
                tickLine={false}
                axisLine={false}
                domain={[0, "auto"]}
                tickFormatter={(v: number) => fmtAxis(v)}
              />
              <Tooltip
                // biome-ignore lint/suspicious/noExplicitAny: recharts tooltip props
                content={({ active, payload, label }: any) => {
                  if (!active || !payload?.length) return null;
                  const row = payload[0].payload as (typeof ttmChart)[number];
                  const t = row.full ?? row.partial;
                  return (
                    <div style={{ ...tooltipContentStyle, padding: "4px 6px" } as CSSProperties}>
                      <div>{label}</div>
                      <div style={{ color: PAID_COLOR }}>
                        PAID {sym}
                        {fmtAmt(row.paid)}
                      </div>
                      {row.paidBy.slice(0, 6).map((a) => (
                        <div key={a.asset} style={{ color: "#aaa", paddingLeft: 8 }}>
                          {a.asset} {sym}
                          {fmtAmt(a.amount)}
                        </div>
                      ))}
                      {row.paidBy.length > 6 && (
                        <div style={{ color: "#666", paddingLeft: 8 }}>
                          +{row.paidBy.length - 6} more
                        </div>
                      )}
                      <div style={{ color: row.full == null ? PARTIAL_COLOR : TTM_COLOR }}>
                        12 MONTHS {t == null ? "—" : `${sym}${fmtAmt(t)}`}
                        {row.full == null ? " (data < 12 months)" : ""}
                      </div>
                    </div>
                  );
                }}
              />
              <Bar
                dataKey="paid"
                fill={PAID_COLOR}
                fillOpacity={0.45}
                maxBarSize={14}
                isAnimationActive={false}
              />
              <Line
                dataKey="partial"
                stroke={PARTIAL_COLOR}
                strokeWidth={1.4}
                strokeDasharray="4 3"
                dot={false}
                isAnimationActive={false}
              />
              <Line
                dataKey="full"
                stroke={TTM_COLOR}
                strokeWidth={2.2}
                dot={false}
                isAnimationActive={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </div>

        <div className="flex flex-col gap-3 content-start">
          <div className="grid grid-cols-2 gap-x-4 gap-y-3">
            <Kpi
              colors={colors}
              label={g.mode === "TTM" ? "LAST 12 MONTHS" : "THIS YEAR TO DATE"}
              value={`${sym}${fmtAmt(g.totalCurrent)}`}
              sub={span(g.current)}
            />
            <Kpi
              colors={colors}
              label="SAME PERIOD BEFORE"
              value={`${sym}${fmtAmt(g.totalPrior)}`}
              sub={span(g.prior)}
            />
            <Kpi
              colors={colors}
              label="DIVIDEND GROWTH"
              value={pct(g.organicPct)}
              color={g.organicPct == null ? colors.text : pnlColor(g.organicPct)}
              sub={
                g.sameStocks === 0
                  ? "no stock paid in both periods"
                  : `${g.sameStocks} stock${g.sameStocks > 1 ? "s" : ""} paid in both · DPS only`
              }
              title="ปันผลต่อหุ้นที่เพิ่ม/ลด ของหุ้นที่ได้ปันผลทั้งสองช่วง หารด้วยปันผลที่หุ้นกลุ่มเดียวกันจ่ายในช่วงก่อน — ไม่นับการซื้อหุ้นเพิ่ม หุ้นใหม่ หรือค่าเงิน. นี่คือปันผลที่โตขึ้นเอง"
            />
            <Kpi
              colors={colors}
              label="INCOME CHANGE"
              value={pct(g.growthPct)}
              sub={g.growthPct == null ? "no payout before" : signed(sym, change)}
              title="ปันผลรวมช่วงนี้ เทียบช่วงก่อน — รวมหุ้นที่ซื้อ/รับโอนเข้ามาใหม่ จึงไม่ใช่การเติบโตของปันผล"
            />
            <Kpi
              colors={colors}
              label="PAYERS"
              value={`${g.payersCurrent}`}
              sub={`before ${g.payersPrior}`}
              title="จำนวนหุ้นที่จ่ายปันผลให้ในแต่ละช่วง"
            />
            <Kpi
              colors={colors}
              label="DPS RAISED · CUT · HELD"
              value={`${g.dpsRaised} · ${g.dpsCut} · ${g.dpsHeld}`}
              color={g.dpsCut > g.dpsRaised ? DOWN : g.dpsRaised > 0 ? UP : colors.text}
              sub="stocks paid in both periods"
              title="หุ้นที่ได้ปันผลทั้งสองช่วง: ปันผลต่อหุ้นเพิ่ม · ลด · เท่าเดิม (±0.5%)"
            />
          </div>
          {mostlyNew && (
            <div className="text-[9px] leading-relaxed" style={{ color: colors.textSecondary }}>
              <span style={{ color: colors.text }}>{signed(sym, fromNew)}</span> of the{" "}
              {signed(sym, change)} is stocks paid in only one of the two periods (bought, taken
              over or sold) — money moved, not dividends grown. The same {g.sameStocks} stock
              {g.sameStocks === 1 ? "" : "s"} paid {sym}
              {fmtAmt(g.samePrior)} → {sym}
              {fmtAmt(g.sameCurrent)}.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
