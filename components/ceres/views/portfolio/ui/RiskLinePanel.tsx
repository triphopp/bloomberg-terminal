"use client";

/**
 * PORT → RISK → สรุป: the risk line — how much risk the book carried on each
 * past day, measured with what that day knew, and what the user did with it
 * after gains (house money) and below the peak (break-even).
 *
 * Redrawn 2026-12-22 ("สเกลดูยาก", "ตีความยาก"): risk is said as the usual size
 * of one day's move instead of an annual σ; the axis doubles at each step
 * (0.5 · 1 · 2 · 4 %), so an ordinary year and one all-in week are both
 * readable; the book's own ordinary range is a grey band; growth stands above
 * on the same dates. The days whose trades added the most risk are ▲ marks and
 * a list; the per-day bars and the four-column table are gone.
 *
 * Data: /api/v2/portfolio/risk/line (backend/risk_line.py, Rust
 * bt_native.riskline). View logic: lib/risk-line-view.ts. The book's own past —
 * a mirror, never a signal.
 */

import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
  ReferenceDot,
  ReferenceLine,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiGet, errorText } from "../../../lib/api";
import {
  type RiskLevel,
  clampSwing,
  daySwing,
  habits,
  levelOf,
  stateRuns,
  swingAxis,
} from "../../../lib/risk-line-view";
import { LazyResponsiveContainer as ResponsiveContainer } from "../../../ui/LazyResponsiveContainer";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt } from "../helpers";
import { BandSwatch, Card, LedgerRow, LineSwatch, Seg } from "./Section";

type RiskLine = components["schemas"]["RiskLineOut"];
type Point = components["schemas"]["RiskLinePoint"];
type State = NonNullable<Point["state"]>;

const MONTHS = "ม.ค. ก.พ. มี.ค. เม.ย. พ.ค. มิ.ย. ก.ค. ส.ค. ก.ย. ต.ค. พ.ย. ธ.ค.".split(" ");
const dayTh = (iso: string) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;

const STATE_TH: Record<State, string> = {
  NORMAL: "วันปกติ",
  AFTER_GAIN: "หลังกำไรแรง",
  DRAWDOWN: "ตอนลงจากยอด ≥10%",
};

export const LEVEL_TH: Record<RiskLevel, string> = {
  low: "ต่ำกว่าปกติของคุณ",
  usual: "อยู่ในช่วงปกติของคุณ",
  high: "สูงกว่าปกติของคุณ",
  extreme: "สูงกว่าปกติของคุณมาก",
};
export const LEVEL_CLASS: Record<RiskLevel, string> = {
  low: "text-bb-up-soft",
  usual: "text-bb-text",
  high: "text-bb-warn",
  extreme: "text-bb-down-soft",
};

const RANGES = [
  ["3 เดือน", 63],
  ["6 เดือน", 126],
  ["ทั้งหมด", 0],
] as const;
const RANGE_KEY = "bloomberg_risk_line_range";
const VIEWS = [
  ["DAILY SWING", "swing"],
  ["EXPOSURE", "size"],
] as const;
type View = (typeof VIEWS)[number][1];

const swingTxt = (v: number | null | undefined) => (v == null ? "—" : `±${v.toFixed(2)}%`);
const times = (x: number | null | undefined, d = 2) =>
  x == null || !Number.isFinite(x) ? "—" : `${x.toFixed(d)}×`;
const signedPct = (x: number | null | undefined, d = 2) =>
  x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(d)}%`;

/** One request for the whole page: the headline strip reads the latest day of it. */
export function useRiskLine(accountId: string) {
  return useQuery<RiskLine>({
    queryKey: ["risk-line", accountId],
    queryFn: ({ signal }) =>
      apiGet<RiskLine>(
        `/api/v2/portfolio/risk/line?account_id=${encodeURIComponent(accountId || "all")}`,
        signal
      ),
    // Short: the backend answers from its cache unless a price or an option delta moved.
    staleTime: 60_000,
    gcTime: 60 * 60_000,
  });
}

/** σ 10 days later against the usual day, one bar per situation; the tick is 1×. */
function HabitBars({ rows }: { rows: RiskLine["behaviour"] }) {
  const shown = (rows ?? []).filter((r) => r.ratio_ahead != null);
  const max = Math.max(2, ...shown.map((r) => r.ratio_ahead ?? 0));
  return (
    <div className="flex flex-col gap-2 text-[9px] font-mono">
      {shown.map((r) => (
        <div
          key={r.state}
          title={`${r.days} วัน · การเทรด 10 วันถัดมาเพิ่มการแกว่งเฉลี่ย ${swingTxt(daySwing(r.mean_added))} ต่อวัน · เพิ่มความเสี่ยง ${((r.share_added ?? 0) * 100).toFixed(2)}% ของครั้ง`}
        >
          <div className="flex justify-between gap-2">
            <span className="text-bb-text-sec">
              {STATE_TH[r.state]} <span className="text-bb-text-dim">{r.days} วัน</span>
            </span>
            <span className="text-bb-text font-bold">{times(r.ratio_ahead)}</span>
          </div>
          <svg width="100%" height={8} className="block mt-0.5" aria-hidden="true">
            <rect
              y={2}
              width={`${((r.ratio_ahead ?? 0) / max) * 100}%`}
              height={5}
              rx={1.5}
              className={r.state === "NORMAL" ? "fill-bb-text-dim" : "fill-bb-blue"}
            />
            <line
              x1={`${100 / max}%`}
              x2={`${100 / max}%`}
              y1={0}
              y2={8}
              className="stroke-bb-text"
              strokeWidth={1}
            />
          </svg>
        </div>
      ))}
    </div>
  );
}

function Tip({ p, sym }: { p: Point; sym: string }) {
  const swing = daySwing(p.sigma);
  const traded = daySwing(p.decision) ?? 0;
  return (
    <div className="bg-bb-surface-deep border border-bb-border-mid px-2 py-1.5 text-[9px] font-mono text-bb-text leading-relaxed">
      <div className="text-bb-text-sec">
        {p.date}
        {p.state && p.state !== "NORMAL" ? ` · ${STATE_TH[p.state]}` : ""}
      </div>
      <div className="font-bold">
        แกว่งราววันละ {swingTxt(swing)}
        {swing != null && ` (${sym}${fmtAmt((swing / 100) * p.nav)})`}
      </div>
      <div className="text-bb-text-sec">
        SPY {swingTxt(daySwing(p.bench_sigma))} · ปีละ ±{((p.sigma ?? 0) * 100).toFixed(2)}%
      </div>
      <div>
        {Math.abs(traded) < 0.005
          ? "ไม่ได้เทรดจนความเสี่ยงเปลี่ยน"
          : `เทรดวันนั้น${traded > 0 ? "เพิ่ม" : "ลด"}การแกว่ง ${Math.abs(traded).toFixed(2)}%`}
      </div>
      <div>
        EXPOSURE {times(p.gross, 2)} NAV · ตัวใหญ่สุด {times(p.top1, 2)}
      </div>
      <div className="text-bb-text-sec">
        20 วันก่อนหน้า {signedPct(p.r_back)} · จากยอดสูงสุด {signedPct(p.drawdown)}
      </div>
      {p.iv_assumed && <div className="text-bb-warn">ออปชัน: ใช้ IV สมมติ 60%</div>}
    </div>
  );
}

export function RiskLinePanel({
  accountId,
  colors,
  sym,
}: {
  accountId: string;
  colors: Colors;
  sym: string;
}) {
  const [view, setView] = useState<View>("swing");
  const [range, setRange] = useState<number>(() => {
    if (typeof window === "undefined") return 0;
    try {
      const n = Number(localStorage.getItem(RANGE_KEY));
      return RANGES.some(([, r]) => r === n) ? n : 0;
    } catch {
      return 0;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(RANGE_KEY, String(range));
    } catch {
      /* ignore */
    }
  }, [range]);
  /** The day pointed at in the list, drawn as a line on the chart. */
  const [mark, setMark] = useState<string | null>(null);
  const { data, error, isLoading, isFetching, refetch } = useRiskLine(accountId);

  const m = useMemo(() => {
    const all = data?.points ?? [];
    const points = range ? all.slice(-range) : all;
    // The axis is the whole history's: a shorter range must not redraw "high".
    const axis = swingAxis(
      all.flatMap((p) => [daySwing(p.sigma) ?? Number.NaN, daySwing(p.bench_sigma) ?? Number.NaN])
    );
    const base = points[0]?.twr_index ?? 100;
    const rows = points.map((p) => ({
      ...p,
      growth: (p.twr_index / base - 1) * 100,
      swing: clampSwing(daySwing(p.sigma), axis.domain),
      bench: clampSwing(daySwing(p.bench_sigma), axis.domain),
    }));
    const at = new Map(rows.map((r) => [r.date, r]));
    const top = Math.ceil(Math.max(1, ...rows.map((r) => r.gross ?? 0)));
    const sizes = Array.from({ length: top + 1 }, (_, i) => i);
    return { rows, axis, at, sizes, runs: stateRuns(points) };
  }, [data, range]);

  const title = "แต่ละวันพอร์ตเสี่ยงแค่ไหน";
  if (!data || m.rows.length === 0)
    return (
      <Card title={title} colors={colors}>
        <div className="text-[10px] text-bb-text-sec">
          {isLoading
            ? "กำลังคำนวณย้อนหลัง…"
            : error
              ? errorText(error)
              : (data?.note ?? "ยังไม่มีประวัติ NAV พอ")}
        </div>
      </Card>
    );

  const med = daySwing(data.sigma_median);
  const last = data.latest;
  const now = daySwing(last?.sigma);
  const ratio = now != null && med ? now / med : null;
  const level = levelOf(ratio);
  const habit = habits(data.behaviour ?? []);
  const shift = (name: string) => (
    <span className="text-bb-text-sec">
      <BandSwatch color={name === "gain" ? colors.positiveAlt : colors.negativeAlt} />{" "}
      {name === "gain" ? "หลังกำไรแรง" : "ลงจากยอด ≥10%"}
    </span>
  );
  const bands = m.runs.map((r) => (
    <ReferenceArea
      key={`${r.state}-${r.from}`}
      x1={r.from}
      x2={r.to}
      fill={r.state === "DRAWDOWN" ? colors.negativeAlt : colors.positiveAlt}
      fillOpacity={0.13}
      ifOverflow="hidden"
    />
  ));
  const pointed = mark && m.at.has(mark) && (
    <ReferenceLine x={mark} stroke={colors.text} strokeWidth={1} />
  );
  const tick = { fontSize: 9, fill: colors.textSecondary };
  const marks = (data.top_days ?? []).slice(0, 5);

  return (
    <Card
      title={title}
      colors={colors}
      sub={`${data.start} → ${data.end}`}
      right={
        <div className="flex items-center gap-5">
          <Seg options={VIEWS} value={view} onChange={setView} colors={colors} />
          <Seg options={RANGES} value={range} onChange={setRange} colors={colors} />
          <button
            type="button"
            title="คำนวณใหม่"
            onClick={() => refetch()}
            className="text-[9px] font-mono text-bb-text-sec"
          >
            {isFetching ? "…" : "↻"}
          </button>
        </div>
      }
      note={
        <>
          แกว่งต่อวัน = ความผันผวนต่อปี ÷ √252 ของน้ำหนักที่ถือวันนั้น × ผลตอบแทน {data.params?.vol_window ?? 60}{" "}
          วันก่อนหน้า (บาท รวมค่าเงิน) — ราว 2 ใน 3 ของวันจะขยับไม่เกินค่านี้ · แกนตั้งเพิ่มทีละเท่าตัว
          วันที่ต่ำกว่าขอบล่างวาดไว้ที่ขอบ · ช่วงปกติ = 0.5–1.5 เท่าของค่ากลางของคุณเอง · ออปชันนับเป็น delta
          (วันล่าสุดใช้ตัวเดียวกับ POSITIONS) × หุ้นอ้างอิง · วันแย่ = ค่าเฉลี่ยของ 5% วันที่แย่สุดใน{" "}
          {data.params?.tail_window ?? 250} วัน (CVaR 95%) · หลังกำไรแรง = ผลตอบแทน 20 วันอยู่กลุ่มบนสุด 20%
          · พฤติกรรม: วันซ้อนกันและตัวอย่างน้อย อ่านเป็นภาพของตัวเอง ไม่ใช่การทดสอบสถิติ ไม่ใช่สัญญาณซื้อขาย · engine{" "}
          {data.engine}
          {data.warnings.length > 0 && ` · ⚠ ${data.warnings.join(" · ")}`}
        </>
      }
    >
      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0 flex flex-col gap-1">
          <div className="text-[9px] font-mono text-bb-text-sec">กำไรสะสมของพอร์ตในช่วงนี้</div>
          <ResponsiveContainer width="100%" height={84}>
            <ComposedChart
              data={m.rows}
              margin={{ top: 4, right: 0, left: 0, bottom: 0 }}
              syncId="riskline"
            >
              <XAxis dataKey="date" hide />
              <YAxis
                orientation="right"
                width={48}
                tick={tick}
                tickLine={false}
                axisLine={false}
                tickCount={3}
                tickFormatter={(v: number) => `${Math.round(v)}%`}
              />
              {bands}
              <ReferenceLine y={0} stroke={colors.border} />
              {pointed}
              <Tooltip content={() => null} cursor={{ stroke: colors.textDimmed }} />
              <Line
                dataKey="growth"
                stroke={colors.textSecondary}
                strokeWidth={1.5}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
            </ComposedChart>
          </ResponsiveContainer>

          <div className="mt-2 text-[9px] font-mono text-bb-text-sec">
            {view === "swing"
              ? "DAILY SWING — พอร์ตน่าจะแกว่งวันละกี่ % ของ NAV ยิ่งสูงยิ่งเสี่ยง"
              : "EXPOSURE — ของที่ถือมีขนาดกี่เท่าของ NAV"}
          </div>
          <ResponsiveContainer width="100%" height={230}>
            <ComposedChart
              data={m.rows}
              margin={{ top: 10, right: 0, left: 0, bottom: 0 }}
              syncId="riskline"
            >
              <CartesianGrid stroke={colors.border} vertical={false} />
              <XAxis
                dataKey="date"
                tick={tick}
                tickLine={false}
                axisLine={{ stroke: colors.border }}
                minTickGap={44}
                tickFormatter={dayTh}
              />
              {view === "swing" ? (
                <YAxis
                  orientation="right"
                  width={48}
                  scale="log"
                  domain={m.axis.domain}
                  ticks={m.axis.ticks}
                  allowDataOverflow
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v: number) => `±${v}%`}
                />
              ) : (
                <YAxis
                  orientation="right"
                  width={48}
                  domain={[0, m.sizes.length - 1]}
                  ticks={m.sizes}
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v: number) => `${v}×`}
                />
              )}
              {bands}
              {view === "swing" && med != null && (
                <ReferenceArea
                  y1={med * 0.5}
                  y2={med * 1.5}
                  fill={colors.textSecondary}
                  fillOpacity={0.16}
                  ifOverflow="hidden"
                />
              )}
              {view === "size" && (
                <ReferenceLine
                  y={1}
                  stroke={colors.textSecondary}
                  strokeDasharray="4 3"
                  label={{
                    value: "1× NAV",
                    fill: colors.textSecondary,
                    fontSize: 9,
                    position: "insideTopLeft",
                  }}
                />
              )}
              {pointed}
              <Tooltip
                cursor={{ stroke: colors.textDimmed }}
                content={({ active, payload }) =>
                  active && payload?.length ? (
                    <Tip p={payload[0].payload as Point} sym={sym} />
                  ) : null
                }
              />
              <Line
                dataKey={view === "swing" ? "bench" : "top1"}
                stroke={view === "swing" ? colors.textSecondary : colors.accentWarn}
                strokeDasharray="5 3"
                strokeWidth={1.2}
                dot={false}
                activeDot={false}
                isAnimationActive={false}
              />
              <Line
                dataKey={view === "swing" ? "swing" : "gross"}
                stroke={colors.accentBlue}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
              {marks.map((d) => {
                const r = m.at.get(d.date);
                const y = view === "swing" ? r?.swing : r?.gross;
                if (y == null) return null;
                return (
                  <ReferenceDot
                    key={d.date}
                    x={d.date}
                    y={y}
                    r={0}
                    shape={({ cx = 0, cy = 0 }: { cx?: number; cy?: number }) => (
                      <path
                        d={`M${cx},${cy - 10} L${cx - 4},${cy - 3} L${cx + 4},${cy - 3} Z`}
                        fill={colors.text}
                      />
                    )}
                  />
                );
              })}
            </ComposedChart>
          </ResponsiveContainer>
          <div className="flex flex-wrap gap-x-5 gap-y-1 text-[9px] font-mono text-bb-text-sec">
            <span>
              <LineSwatch color={colors.accentBlue} width={2} />
              {view === "swing" ? "พอร์ต" : "ทั้งพอร์ต"}
            </span>
            <span>
              <LineSwatch
                color={view === "swing" ? colors.textSecondary : colors.accentWarn}
                width={1.2}
                dashed
              />
              {view === "swing" ? "SPY" : "ตัวใหญ่สุด"}
            </span>
            {view === "swing" && (
              <span>
                <BandSwatch color={colors.textSecondary} /> ช่วงปกติของคุณ
              </span>
            )}
            <span>▲ วันที่เทรดเพิ่มความเสี่ยงมากสุด</span>
            {shift("gain")}
            {shift("dd")}
          </div>
        </div>

        <div className="min-w-0 grid content-start gap-x-10 gap-y-5 md:grid-cols-3 xl:grid-cols-1">
          <div>
            {level && (
              <p className="text-[11px] leading-relaxed text-bb-text mb-1.5">
                ตอนนี้เสี่ยง <b className={LEVEL_CLASS[level]}>{times(ratio)} USUAL</b>
              </p>
            )}
            <LedgerRow
              colors={colors}
              strong
              label="DAILY SWING"
              value={swingTxt(now)}
              title="ราว 2 ใน 3 ของวัน พอร์ตจะขึ้นหรือลงไม่เกินค่านี้"
            />
            <LedgerRow colors={colors} label="USUAL (ปกติของคุณ)" value={swingTxt(med)} />
            <LedgerRow
              colors={colors}
              label="SPY ตอนนี้"
              value={swingTxt(daySwing(last?.bench_sigma))}
            />
            <LedgerRow
              colors={colors}
              rule
              label="วันแย่ 1 วัน กินกำไรที่สะสมมา"
              value={
                last?.cvar_of_gain == null
                  ? "ยังไม่มีกำไรสะสม"
                  : `${(last.cvar_of_gain * 100).toFixed(2)}%`
              }
              title={
                last?.cvar_thb != null && last.gain_thb != null
                  ? `วันแย่ ${sym}${fmtAmt(last.cvar_thb)} ÷ กำไรสะสมตั้งแต่ ${data.start} ${sym}${fmtAmt(last.gain_thb)}`
                  : undefined
              }
            />
          </div>

          <div>
            <h4 className="text-[9px] font-mono text-bb-text-sec mb-1.5">
              10 วันต่อมา คุณเสี่ยงกี่เท่าของปกติ
            </h4>
            <HabitBars rows={data.behaviour ?? []} />
            {habit && (
              <p className="mt-2 text-[10px] leading-relaxed text-bb-text">
                {habit.breakEven && habit.houseMoney
                  ? "คุณเทรดเพิ่มความเสี่ยงทั้งหลังได้กำไร และตอนพอร์ตลงจากยอด"
                  : habit.breakEven
                    ? "คุณเทรดเพิ่มความเสี่ยงตอนพอร์ตลงจากยอด — เหมือนพยายามเอาคืน"
                    : habit.houseMoney
                      ? "คุณเทรดเพิ่มความเสี่ยงหลังได้กำไร — เหมือนเล่นด้วยเงินกำไร"
                      : "ยังไม่เห็นว่าคุณเพิ่มความเสี่ยงหลังกำไรหรือตอนขาดทุน"}
              </p>
            )}
          </div>

          {marks.length > 0 && (
            <div>
              <h4 className="text-[9px] font-mono text-bb-text-sec mb-1">
                ▲ วันที่เทรดเพิ่มความเสี่ยงมากสุด
              </h4>
              {marks.map((d) => (
                <div
                  key={d.date}
                  className="flex items-baseline gap-2 py-[2px] text-[10px] font-mono"
                  onMouseEnter={() => setMark(d.date)}
                  onMouseLeave={() => setMark(null)}
                >
                  <span className="text-bb-text-sec w-14 shrink-0">{dayTh(d.date)}</span>
                  <span className="text-bb-text truncate">{d.symbols.join(" ")}</span>
                  <span className="ml-auto text-bb-text" title="การแกว่งต่อวันที่เพิ่มขึ้นจากการเทรดของวันนั้น">
                    +{(daySwing(d.decision) ?? 0).toFixed(2)}%
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
