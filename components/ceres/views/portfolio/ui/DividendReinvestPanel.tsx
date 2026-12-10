"use client";

import type { CSSProperties } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { LazyResponsiveContainer as ResponsiveContainer } from "../../../ui/LazyResponsiveContainer";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt, fmtAxis, fmtPx, fmtQty, pnlColor } from "../helpers";
import type { DividendReinvest, ReinvestLot } from "../types";

// The body of PORT → ANALYTICS → DIVIDEND GROWTH → REINVEST (2026-12-10).
// Every figure comes from GET /api/v2/portfolio/dividends/reinvest
// (`backend/dividend_reinvest.py`); this file only lays them out, one currency
// at a time — THB is never added to USD.
//
// Left: (A) each tagged lot's return on its cost — price + the dividends the
// lot itself was paid — beside the same money in the benchmark; (C) the
// snowball — dividends per year from the original holdings vs from the
// reinvested lots, and the reinvest rate. Right: the totals.

const UP = "#22c55e";
const DOWN = "#ef4444";
const DIV_COLOR = "#60a5fa";
const BENCH_COLOR = "#71717a";
const ORIG_COLOR = "#4ade80";
const RATE_COLOR = "#f59e0b";
const TOTAL_COLOR = "#e5e5e5";

const money = (sym: string, v: number | null) => (v == null ? "—" : `${sym}${fmtAmt(v)}`);
const signed = (sym: string, v: number | null) =>
  v == null ? "—" : `${v >= 0 ? "+" : "−"}${sym}${fmtAmt(Math.abs(v))}`;
const pct = (v: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);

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

const lotLabel = (l: ReinvestLot) => `${l.symbol} ${l.date_entry.slice(2)}`;

export function DividendReinvestPanel({
  data,
  currency,
  colors,
  tooltipContentStyle,
}: {
  data: DividendReinvest;
  currency: string;
  colors: Colors;
  tooltipContentStyle: Record<string, unknown>;
}) {
  const sym = currency === "USD" ? "$" : "฿";
  const lots = data.lots.filter((l) => l.currency === currency);
  const t = data.totals.find((x) => x.currency === currency) ?? null;
  const years = data.years.filter((y) => y.currency === currency);
  const lastYear = years.length ? years[years.length - 1] : null;

  // (A) one row per lot, in % of its cost so lots of any size read alike.
  const lotRows = lots.map((l) => {
    const pricePct = l.price_gain == null || l.cost <= 0 ? null : (l.price_gain / l.cost) * 100;
    const divPct = l.cost > 0 ? (l.dividends / l.cost) * 100 : 0;
    return {
      key: l.id,
      label: lotLabel(l),
      price: pricePct,
      div: pricePct == null ? null : divPct,
      total: l.total_return_pct,
      bench: l.benchmark_return_pct,
      lot: l,
    };
  });

  const bench = t?.benchmark_name ?? t?.benchmark ?? "benchmark";

  return (
    <div className="flex flex-col gap-4 font-mono">
      {data.pending.length > 0 && (
        <div className="text-[8px]" style={{ color: "#f59e0b" }}>
          ⧗ กำลังดึงราคาปิดของ {data.pending.join(", ")} — ตัวเลขที่ขึ้น “—” จะเติมเองเมื่อได้ราคา
        </div>
      )}

      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0 flex flex-col gap-5">
          {/* (A) per lot: price + dividends vs the benchmark */}
          <div>
            <div
              className="flex flex-wrap items-center gap-x-3 text-[8px] mb-1"
              style={{ color: colors.textSecondary }}
            >
              <span className="font-bold" style={{ color: colors.accent }}>
                EACH LOT · % OF COST
              </span>
              <span style={{ color: UP }}>■ PRICE</span>
              <span style={{ color: DIV_COLOR }}>■ DIVIDENDS FROM THE LOT</span>
              <span style={{ color: TOTAL_COLOR }}>■ TOTAL</span>
              <span style={{ color: BENCH_COLOR }}>■ SAME MONEY IN {bench}</span>
            </div>
            <ResponsiveContainer width="100%" height={Math.max(110, lotRows.length * 44 + 36)}>
              <BarChart
                data={lotRows}
                layout="vertical"
                // A loss draws left of 0 and the dividends right of it, never on top of each other.
                stackOffset="sign"
                margin={{ top: 4, right: 12, left: 0, bottom: 0 }}
                barCategoryGap={6}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#222" horizontal={false} />
                <XAxis
                  type="number"
                  tick={{ fill: "#666", fontSize: 7 }}
                  tickLine={false}
                  tickFormatter={(v: number) => `${v.toFixed(0)}%`}
                />
                <YAxis
                  type="category"
                  dataKey="label"
                  width={86}
                  tick={{ fill: "#aaa", fontSize: 8 }}
                  tickLine={false}
                  axisLine={false}
                />
                <ReferenceLine x={0} stroke="#444" />
                <Tooltip
                  cursor={{ fill: "rgba(255,255,255,0.04)" }}
                  // biome-ignore lint/suspicious/noExplicitAny: recharts tooltip props
                  content={({ active, payload }: any) => {
                    if (!active || !payload?.length) return null;
                    const l = (payload[0].payload as (typeof lotRows)[number]).lot;
                    return (
                      <div style={{ ...tooltipContentStyle, padding: "4px 6px" } as CSSProperties}>
                        <div>
                          {l.symbol} · {l.account_id} · {l.date_entry}
                          {l.date_exit ? ` → ${l.date_exit}` : ""}
                        </div>
                        <div style={{ color: "#aaa" }}>
                          {fmtQty(l.volume)} @ {fmtPx(l.buy_price)} = {money(sym, l.cost)}
                        </div>
                        <div style={{ color: pnlColor(l.price_gain) }}>
                          PRICE {signed(sym, l.price_gain)}
                          {l.price != null && l.price_date
                            ? ` (${fmtPx(l.price)} · ${l.price_date})`
                            : ""}
                        </div>
                        <div style={{ color: DIV_COLOR }}>DIVIDENDS +{money(sym, l.dividends)}</div>
                        {l.paid.map((p) => (
                          <div key={p.ex_date} style={{ color: "#888", paddingLeft: 8 }}>
                            XD {p.ex_date} · {(p.share * 100).toFixed(1)}% of the payout ·{" "}
                            {money(sym, p.amount)}
                          </div>
                        ))}
                        <div style={{ color: pnlColor(l.total_gain) }}>
                          TOTAL {signed(sym, l.total_gain)} · {pct(l.total_return_pct)}
                        </div>
                        <div style={{ color: BENCH_COLOR }}>
                          {l.benchmark ?? "BENCH"} {pct(l.benchmark_return_pct)}
                          {l.benchmark_from ? ` (${l.benchmark_from} → ${l.benchmark_to})` : ""}
                        </div>
                      </div>
                    );
                  }}
                />
                <Bar dataKey="price" stackId="lot" maxBarSize={12} isAnimationActive={false}>
                  {lotRows.map((r) => (
                    <Cell key={r.key} fill={(r.price ?? 0) >= 0 ? UP : DOWN} fillOpacity={0.7} />
                  ))}
                </Bar>
                <Bar
                  dataKey="div"
                  stackId="lot"
                  fill={DIV_COLOR}
                  fillOpacity={0.8}
                  maxBarSize={12}
                  isAnimationActive={false}
                />
                <Bar dataKey="total" maxBarSize={5} isAnimationActive={false}>
                  {lotRows.map((r) => (
                    <Cell key={r.key} fill={TOTAL_COLOR} fillOpacity={0.85} />
                  ))}
                </Bar>
                <Bar
                  dataKey="bench"
                  fill={BENCH_COLOR}
                  fillOpacity={0.6}
                  maxBarSize={5}
                  isAnimationActive={false}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>

          {/* (C) the snowball: where each year's dividends came from */}
          {years.length > 0 && (
            <div>
              <div
                className="flex flex-wrap items-center gap-x-3 text-[8px] mb-1"
                style={{ color: colors.textSecondary }}
              >
                <span className="font-bold" style={{ color: colors.accent }}>
                  SNOWBALL · DIVIDENDS PER YEAR
                </span>
                <span style={{ color: ORIG_COLOR }}>■ FROM THE REST OF THE BOOK</span>
                <span style={{ color: DIV_COLOR }}>■ FROM REINVESTED LOTS</span>
                <span style={{ color: RATE_COLOR }}>● REINVEST RATE</span>
              </div>
              <ResponsiveContainer width="100%" height={170}>
                <ComposedChart data={years} margin={{ top: 4, right: 0, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#222" vertical={false} />
                  <XAxis dataKey="year" tick={{ fill: "#666", fontSize: 7 }} tickLine={false} />
                  <YAxis
                    yAxisId="amt"
                    tick={{ fill: "#666", fontSize: 7 }}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(v: number) => fmtAxis(v)}
                  />
                  <YAxis
                    yAxisId="rate"
                    orientation="right"
                    tick={{ fill: "#666", fontSize: 7 }}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(v: number) => `${v.toFixed(0)}%`}
                  />
                  <Tooltip
                    cursor={{ fill: "rgba(255,255,255,0.04)" }}
                    // biome-ignore lint/suspicious/noExplicitAny: recharts tooltip props
                    content={({ active, payload, label }: any) => {
                      if (!active || !payload?.length) return null;
                      const y = payload[0].payload as (typeof years)[number];
                      return (
                        <div
                          style={{ ...tooltipContentStyle, padding: "4px 6px" } as CSSProperties}
                        >
                          <div>{label}</div>
                          <div>RECEIVED {money(sym, y.received)}</div>
                          <div style={{ color: ORIG_COLOR, paddingLeft: 8 }}>
                            REST OF BOOK {money(sym, y.from_original)}
                          </div>
                          <div style={{ color: DIV_COLOR, paddingLeft: 8 }}>
                            REINVESTED LOTS {money(sym, y.from_reinvested)} ·{" "}
                            {pct(y.from_reinvested_pct)}
                          </div>
                          <div style={{ color: RATE_COLOR }}>
                            REINVESTED {money(sym, y.reinvested)} · RATE{" "}
                            {y.reinvest_rate_pct == null
                              ? "—"
                              : `${y.reinvest_rate_pct.toFixed(1)}%`}
                          </div>
                        </div>
                      );
                    }}
                  />
                  <Bar
                    yAxisId="amt"
                    dataKey="from_original"
                    stackId="d"
                    fill={ORIG_COLOR}
                    fillOpacity={0.45}
                    maxBarSize={28}
                    isAnimationActive={false}
                  />
                  <Bar
                    yAxisId="amt"
                    dataKey="from_reinvested"
                    stackId="d"
                    fill={DIV_COLOR}
                    fillOpacity={0.85}
                    maxBarSize={28}
                    isAnimationActive={false}
                  />
                  <Line
                    yAxisId="rate"
                    dataKey="reinvest_rate_pct"
                    stroke={RATE_COLOR}
                    strokeWidth={1.4}
                    dot={{ r: 2.5, fill: RATE_COLOR }}
                    connectNulls
                    isAnimationActive={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        {/* Totals of this currency */}
        <div className="flex flex-col gap-3 content-start">
          {t ? (
            <>
              <div className="grid grid-cols-2 gap-x-4 gap-y-3">
                <Kpi
                  colors={colors}
                  label="REINVESTED"
                  value={money(sym, t.cost)}
                  sub={`${t.lots} lot${t.lots > 1 ? "s" : ""} · ${t.open_lots} still held`}
                  title="ทุนของ lot ที่ติด REINVEST ใน ENTRY ทั้ง lot — ราคาซื้อจริง (lot price) × จำนวน + ค่าธรรมเนียมซื้อ"
                />
                <Kpi
                  colors={colors}
                  label="VALUE NOW"
                  value={money(sym, t.value)}
                  sub={
                    t.unpriced ? `${t.unpriced} lot(s) not priced yet` : "last close · exit if sold"
                  }
                />
                <Kpi
                  colors={colors}
                  label="PRICE GAIN"
                  value={signed(sym, t.price_gain)}
                  color={pnlColor(t.price_gain)}
                />
                <Kpi
                  colors={colors}
                  label="DIVIDENDS FROM LOTS"
                  value={money(sym, t.dividends)}
                  color={DIV_COLOR}
                  sub="each lot's share of the units on the XD date"
                  title="ปันผลที่ lot เหล่านี้ได้รับเองหลังซื้อ: ปันผลของหุ้นตัวเดียวกันในบัญชีเดียวกัน × (จำนวนหุ้นของ lot ÷ หุ้นที่ถืออยู่วัน XD)"
                />
                <Kpi
                  colors={colors}
                  label="TOTAL GAIN · vs CASH"
                  value={signed(sym, t.total_gain)}
                  color={pnlColor(t.total_gain)}
                  sub={pct(t.total_return_pct)}
                  title="มูลค่าตอนนี้ − ทุน + ปันผลจาก lot. เทียบกับถือเป็นเงินสดดอกเบี้ย 0% = ตัวเลขนี้เอง"
                />
                <Kpi
                  colors={colors}
                  label="YIELD ON COST · 12M"
                  value={pct(t.yield_on_cost_ttm_pct).replace("+", "")}
                  color={DIV_COLOR}
                  sub={`${money(sym, t.dividends_ttm)} on lots still held`}
                  title="ปันผล 12 เดือนล่าสุดของ lot ที่ยังถือ ÷ ทุนของ lot เหล่านั้น"
                />
                <Kpi
                  colors={colors}
                  label={`vs ${t.benchmark ?? "BENCHMARK"}`}
                  value={signed(sym, t.excess_cost > 0 ? t.excess : null)}
                  color={t.excess_cost > 0 ? pnlColor(t.excess) : colors.text}
                  sub={
                    t.excess_cost > 0
                      ? `${pct(t.total_return_pct)} vs ${pct(t.benchmark_return_pct)} index`
                      : "index closes not stored yet"
                  }
                  title={`เงินก้อนเดียวกัน วันเดียวกัน ซื้อ ${bench} แทน (ขายวันเดียวกับที่ขาย lot) — ดัชนีราคา ไม่รวมปันผลของดัชนี จึงเอียงเข้าข้าง lot เล็กน้อย`}
                />
                <Kpi
                  colors={colors}
                  label={`INCOME FROM REINVEST · ${lastYear?.year ?? "—"}`}
                  value={pct(lastYear?.from_reinvested_pct ?? null).replace("+", "")}
                  color={DIV_COLOR}
                  sub={
                    lastYear
                      ? `rate ${lastYear.reinvest_rate_pct?.toFixed(1) ?? "—"}% of received`
                      : undefined
                  }
                  title="ส่วนของปันผลปีนี้ที่มาจาก lot ที่ซื้อด้วยปันผล · reinvest rate = ทุนที่ reinvest ปีนั้น ÷ ปันผลที่ได้ปีนั้น (เกิน 100% ได้ เพราะนับทั้ง lot)"
                />
              </div>
            </>
          ) : (
            <div className="text-[9px] leading-relaxed" style={{ color: colors.textSecondary }}>
              ยังไม่มี lot ที่ติด REINVEST ใน {currency}. ติดได้ตอนบันทึกการซื้อใน PORTFOLIO → ENTRY (ช่อง
              REINVEST?) หรือแก้ trade เดิม — ทั้ง lot จะนับเป็นเงินที่นำปันผลกลับไปลงทุน.
            </div>
          )}
        </div>
      </div>

      {/* Lots, full width */}
      {lots.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-[9px]">
            <thead>
              <tr style={{ color: colors.textSecondary }}>
                {[
                  "LOT",
                  "ACCOUNT",
                  "BOUGHT",
                  "SOLD",
                  "VOLUME",
                  "BUY",
                  "COST",
                  "PRICE",
                  "VALUE",
                  "DIVIDENDS",
                  "TOTAL",
                  "%",
                  "INDEX %",
                  "vs INDEX",
                ].map((h, i) => (
                  <th key={h} className={`py-1 font-normal ${i < 4 ? "text-left" : "text-right"}`}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {lots.map((l) => (
                <tr key={l.id} style={{ borderTop: "1px solid #1a1a1a" }}>
                  <td className="py-1" style={{ color: colors.text }}>
                    {l.symbol}
                  </td>
                  <td style={{ color: colors.textSecondary }}>{l.account_id}</td>
                  <td>{l.date_entry}</td>
                  <td style={{ color: colors.textSecondary }}>{l.date_exit ?? "held"}</td>
                  <td className="text-right">{fmtQty(l.volume)}</td>
                  <td className="text-right">{fmtPx(l.buy_price)}</td>
                  <td className="text-right">{fmtAmt(l.cost)}</td>
                  <td className="text-right">{l.price == null ? "—" : fmtPx(l.price)}</td>
                  <td className="text-right">{l.value == null ? "—" : fmtAmt(l.value)}</td>
                  <td className="text-right" style={{ color: DIV_COLOR }}>
                    {fmtAmt(l.dividends)}
                  </td>
                  <td className="text-right" style={{ color: pnlColor(l.total_gain) }}>
                    {signed("", l.total_gain)}
                  </td>
                  <td className="text-right" style={{ color: pnlColor(l.total_return_pct) }}>
                    {pct(l.total_return_pct)}
                  </td>
                  <td className="text-right" style={{ color: BENCH_COLOR }}>
                    {pct(l.benchmark_return_pct)}
                  </td>
                  <td className="text-right" style={{ color: pnlColor(l.excess_vs_benchmark) }}>
                    {signed("", l.excess_vs_benchmark)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
