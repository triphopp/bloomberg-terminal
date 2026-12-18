"use client";

/**
 * OPT → GEX → PHASE: the dealer-gamma state read with the Ising analogy,
 * measured — never simulated.
 *   DEALER MAP  dealers' net GEX per (expiry, strike) — `/api/options/gex?cells=1`
 *               (the "spins": colour = side, depth = size; SIGN CONV / FLOW applies)
 *   M           dealers' net gamma ÷ gross per day: convention, flow-signed, posterior
 *   χ           how far price answers flow: λ USUAL first — mean λ/σ of the earlier days ×
 *               this day's σ — because one day's own λ is mostly noise (2026-12-17: < 1 % of the
 *               next hour's price response explained, USUAL ~7 %). The day's own λ is secondary,
 *               with its QUOTE / OPEN / REST readings; beside them the variance ratio
 *   zero Γ      distance of spot from the zero-gamma level (feedback changes sign — not critical)
 *   D           1 + λ·γ, the linear model's distance to its singularity (λ_eff = λ / D):
 *               γ = hedging that reaches this tape (posterior), band = λ ± 1.96 se × γ 5–95 %
 * Series from `/api/tape/{symbol}/phase` (`backend/analytics/gex_phase.py`).
 * Context for how moves may behave — never a direction or a trade.
 */

import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useAtomValue } from "jotai";
import { useEffect, useMemo, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { tapeSourceAtom } from "../../atoms";
import { dSide, notMeasured, readDistance } from "../../lib/gex-phase-read";
import { fmtPriceStd } from "../../lib/number-format";
import { SCROLLBAR_THIN_LIGHTER } from "../../lib/style-constants";
import type { ceresColors } from "../../lib/theme-config";
import type { GexPayload, GexSign } from "./gex-panel";

type Colors = typeof ceresColors.dark;

const POS = "#26A69A";
const NEG = "#EF5350";
const ACCENT = "#FF9800";
const FLOWC = "#42A5F5";
const POSTC = "#E0E0E0";

/** Legend / value tints in the module colours — one object each, not a style literal per span. */
const TINT = {
  pos: { color: POS },
  accent: { color: ACCENT },
  flow: { color: FLOWC },
  post: { color: POSTC },
} as const;

/** D is coloured only when its whole band sits on one side of 1. */
const D_TINT = { damp: TINT.pos, amplify: { color: NEG }, unclear: TINT.post } as const;

interface Cells {
  expiries: string[];
  days: number[];
  strikes: number[];
  net: number[][];
  gross: number[][];
}

type Phase = components["schemas"]["GexPhaseOut"];
/** λ with its error: one slice of a day's bars, or the stock's usual one. */
type LambdaPart = { lambda: number; se: number } | null;

function useGexCells(symbol: string, maxDte: number, sign: GexSign, saved: string) {
  return useQuery<GexPayload & { cells?: Cells }, Error>({
    queryKey: ["options", "gex-cells", symbol, maxDte, sign, saved],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({
        symbol,
        maxDte: String(maxDte),
        sign,
        cells: "1",
        saved,
      });
      const res = await fetch(`/api/options/gex?${qs}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `GEX map failed (${res.status})`);
      return body;
    },
    staleTime: 2 * 60_000,
    refetchInterval: (q) => (q.state.data?.live ? 5 * 60_000 : false),
    retry: false,
  });
}

function usePhase(symbol: string) {
  const source = useAtomValue(tapeSourceAtom);
  return useQuery<Phase | null, Error>({
    queryKey: ["tape", "phase", symbol, source],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({ symbol, source });
      const res = await fetch(`/api/tape/phase?${qs}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `Phase failed (${res.status})`);
      return body.empty ? null : (body as Phase);
    },
    // While the session runs the tape grows every minute: follow it (the backend's cache is 60 s
    // then). Shut, the stored days do not change — half an hour.
    staleTime: (q) => (q.state.data?.live ? 60_000 : 30 * 60_000),
    refetchInterval: (q) => (q.state.data?.live ? 60_000 : false),
    retry: false,
  });
}

const lam = (p: LambdaPart | undefined) =>
  p == null ? "—" : `${p.lambda.toFixed(1)}±${p.se.toFixed(1)}`;

const asOfEt = (iso: string | undefined) => {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleTimeString("en-US", {
    timeZone: "America/New_York",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
};

const sgn = (v: number | null | undefined, dp = 2) =>
  v == null || !Number.isFinite(v) ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(dp)}`;
const pct = (v: number | null | undefined, dp = 1) =>
  v == null || !Number.isFinite(v) ? "—" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(dp)}%`;

function DealerMap({
  cells,
  spot,
  colors,
}: {
  cells: Cells;
  spot?: number;
  colors: Colors;
}) {
  const { strikes, net, days } = cells;
  const nK = strikes.length;
  const nE = net.length;
  const max = useMemo(() => {
    let m = 0;
    for (const row of net) for (const v of row) m = Math.max(m, Math.abs(v));
    return m;
  }, [net]);
  if (!nK || !nE || max <= 0) {
    return <div style={{ color: colors.textSecondary }}>No contract inside the strike band.</div>;
  }
  // spot as a fractional column between the strikes around it
  let spotCol: number | null = null;
  if (spot != null && spot >= strikes[0] && spot <= strikes[nK - 1]) {
    const i = strikes.findIndex((k) => k >= spot);
    const lo = strikes[Math.max(i - 1, 0)];
    const hi = strikes[i];
    spotCol = i === 0 || hi === lo ? i + 0.5 : i - 1 + (spot - lo) / (hi - lo) + 0.5;
  }
  const sec = { color: colors.textSecondary };
  return (
    <div className="flex gap-1">
      <div className="flex flex-col text-[9px] tabular-nums" style={{ ...sec, width: 34 }}>
        {days.map((d, i) => (
          <div
            key={cells.expiries[i]}
            className="flex-1 flex items-center justify-end leading-none"
          >
            {d < 1 ? "0D" : `${Math.round(d)}D`}
          </div>
        ))}
      </div>
      <div className="flex-1 min-w-0">
        <svg
          viewBox={`0 0 ${nK} ${nE}`}
          preserveAspectRatio="none"
          width="100%"
          height={Math.max(60, Math.min(14 * nE, 180))}
          role="img"
          aria-label="Dealers' net gamma exposure by expiry and strike"
          style={{ display: "block", background: "#0a0a0a" }}
        >
          {net.map((row, e) =>
            row.map((v, k) =>
              v === 0 ? null : (
                <rect
                  key={`${cells.expiries[e]}-${strikes[k]}`}
                  x={k}
                  y={e}
                  width={1}
                  height={1}
                  fill={v > 0 ? POS : NEG}
                  fillOpacity={0.15 + 0.85 * Math.sqrt(Math.abs(v) / max)}
                >
                  <title>
                    {`${cells.expiries[e]} · strike ${fmtPriceStd(strikes[k])} · dealers ${v > 0 ? "LONG" : "SHORT"} Γ ${(v / 1e6).toFixed(2)} $M / 1%`}
                  </title>
                </rect>
              )
            )
          )}
          {spotCol != null && (
            <line
              x1={spotCol}
              x2={spotCol}
              y1={0}
              y2={nE}
              stroke="#fff"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
              strokeDasharray="2 2"
            />
          )}
        </svg>
        <div className="flex justify-between text-[9px] tabular-nums" style={sec}>
          <span>{fmtPriceStd(strikes[0])}</span>
          {spot != null && <span>spot {fmtPriceStd(spot)} (dashed)</span>}
          <span>{fmtPriceStd(strikes[nK - 1])}</span>
        </div>
      </div>
    </div>
  );
}

const HELP_KEY = "bloomberg_opt_phase_help";

/** How to read the page — short, plain Thai. Context, never a direction. */
const GUIDE: [string, string][] = [
  [
    "ภาพรวม",
    "dealer hedge ได้ 2 แบบ: โช้ค (long Γ — ราคาขึ้นเขาขาย ลงเขาซื้อ ราคานิ่งลง) หรือคันเร่ง (short Γ — ซื้อตามขาย ขายตามลง ราคาวิ่งแรงขึ้น) หน้านี้วัดว่าวันนั้นเป็นแบบไหน แรงแค่ไหน",
  ],
  [
    "M",
    "−1 คันเร่งล้วน · 0 หักล้างกัน · +1 โช้คล้วน — CONV = กฎหยาบ call/put, flow = จากการซื้อขายออปชันจริง, post = หลังดูเทปหุ้น (เชื่อตัวนี้ที่สุด)",
  ],
  [
    "λ USUAL",
    "ดูตัวนี้ก่อน — ปกติหุ้นตัวนี้ขยับกี่ bp ถ้า 1 แท่งมีแต่คนซื้อ: เฉลี่ยจากวันก่อน ๆ แล้วปรับตามความผันผวนของวันนี้ · ใช้กะว่าคำสั่งใหญ่จะดันราคาแค่ไหน ไม่ใช่ทิศทาง · ค่าขึ้นกับขนาดแท่ง เทียบได้เฉพาะแท่งเดียวกัน",
  ],
  [
    "this day alone",
    "λ ที่วัดจากวันเดียว ส่วนใหญ่เป็น noise — ทดสอบ 2026-12-17 (7 หุ้น 7 วัน): อธิบายการขยับของชั่วโมงถัดไปได้ไม่ถึง 1% ส่วน λ USUAL ได้ราว 7% · ยังไม่พบว่าบอกความผันผวนล่วงหน้าได้ แต่ข้อมูลยังน้อย · QUOTE = เฉพาะ print ที่ Webull บอกฝั่ง (ไม่ต้องเดา) · OPEN / REST = ชั่วโมงแรก / ที่เหลือ หลังเปิดราคากระแทกแรงกว่า 2–4 เท่า",
  ],
  [
    "VR",
    "> 1 ราคาวิ่งต่อ (แบบคันเร่ง) · < 1 เด้งกลับ (แบบโช้ค) · = 1 สุ่ม — แท่ง 1 นาทีอาจต่ำกว่า 1 จาก bid-ask เด้งไปมา",
  ],
  ["T", "order สุ่มที่ไม่มีรูปแบบ — ยิ่งสูง แรงของ dealer ยิ่งจมในเสียงรบกวน"],
  ["TO ZERO Γ", "ระยะถึงเส้นที่ dealer สลับจากโช้คเป็นคันเร่ง (ลบ = อยู่ฝั่งคันเร่ง) — แค่เส้นสลับฝั่ง ไม่ใช่จุดอันตราย"],
  [
    "D",
    "ตัวคูณ: ราคาตอบสนองต่อแรงซื้อขาย × 1/D · 1 = dealer ไม่มีผล · > 1 โช้ค · < 1 คันเร่ง (0.5 = แรงสองเท่า, → 0 แบบจำลองระเบิด) · คิดจาก λ ของวันนั้นวันเดียว จึงแกว่งตาม · ช่วง [ ] คร่อม 1 = ยังบอกไม่ได้ · ยังวัดไม่ได้ = เทปไม่ถึง 5 วัน หรือช่วงกว้างจนแยกไม่ออก จึงไม่โชว์ตัวเลข",
  ],
  [
    "CONV",
    "D ถ้าเชื่อกฎ call/put 100% และ hedge ลงเทปนี้ทั้งหมด — ห่างจาก D มาก = กฎหยาบใช้กับหุ้นนี้ไม่ได้ (เช่น SPY hedge ใน futures)",
  ],
  [
    "χ AGAINST M",
    "ทฤษฎี: M ยิ่งติดลบ ราคายิ่งตอบสนองแรง → เส้นเอียงลง (slope ลบ) แรงสุดตอน D ใกล้ 0 ไม่ใช่ตอน M = 0 (M = 0 แค่ไม่มีแรงป้อนกลับ) · เป็นหลักฐานอ่อน เพราะ λ นับ hedge ที่ลงเทปนี้เป็นแรงซื้อขายไปแล้ว · ดู λ/σ เป็นหลัก · ต้องมี ≥ 20 วันถึงจะเริ่มเชื่อได้",
  ],
  [
    "ข้อจำกัด",
    "เห็นเฉพาะ hedge ที่ลงเทปหุ้นนี้ · ใช้ OI ตอนเปิดตลาด (ไม่รวม 0DTE ระหว่างวัน) · ไม่ใช่ทิศทาง ไม่ใช่สัญญาณซื้อขาย ไม่ได้พยากรณ์ว่าจะเกิด squeeze",
  ],
];

function ReadingBox({ phase, colors }: { phase: Phase; colors: Colors }) {
  const [open, setOpen] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      const v = localStorage.getItem(HELP_KEY);
      if (v != null) return v === "1";
    } catch {
      /* ignore */
    }
    return true;
  });
  useEffect(() => {
    try {
      localStorage.setItem(HELP_KEY, open ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [open]);
  const last = phase.days[0];
  const lines = readDistance(last?.distance ?? null, phase.daysUsed);
  const sec = { color: colors.textSecondary };
  return (
    <div
      className="px-2 py-1 text-[10px] border-b space-y-0.5"
      style={{ borderColor: colors.border }}
    >
      <div className="flex items-baseline gap-2">
        <span style={TINT.accent}>อ่านวันล่าสุด</span>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-pressed={open}
          style={{ ...sec, marginLeft: "auto" }}
          title="แสดง / ซ่อนคำอธิบายแต่ละตัวแปร"
        >
          {open ? "▾ วิธีอ่าน" : "▸ วิธีอ่าน"}
        </button>
      </div>
      {lines.map((l) => (
        <div key={l} style={{ color: colors.text }}>
          · {l}
        </div>
      ))}
      {open && (
        <dl className="pt-1 grid gap-x-2 gap-y-0.5" style={{ gridTemplateColumns: "auto 1fr" }}>
          {GUIDE.map(([k, v]) => (
            <div key={k} className="contents">
              <dt style={{ color: ACCENT, whiteSpace: "nowrap" }}>{k}</dt>
              <dd style={sec}>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function Tip({ colors, lines }: { colors: Colors; lines: string[] }) {
  return (
    <div
      className="px-2 py-1 text-[10px] tabular-nums font-mono"
      style={{
        background: "#0a0a0a",
        border: `1px solid ${colors.border}`,
        color: colors.text,
      }}
    >
      {lines.map((l) => (
        <div key={l}>{l}</div>
      ))}
    </div>
  );
}

export function GexPhase({
  symbol,
  maxDte,
  sign,
  saved,
  colors,
}: {
  symbol: string;
  maxDte: number;
  sign: GexSign;
  /** The day of the dealer map; the recorded days beside it are the tape's. */
  saved: string;
  colors: Colors;
}) {
  const map = useGexCells(symbol, maxDte, sign, saved);
  const ph = usePhase(symbol);
  const sec = { color: colors.textSecondary };
  const series = useMemo(
    () =>
      [...(ph.data?.days ?? [])].reverse().map((d) => ({
        date: d.date,
        x: d.x,
        xFlow: d.xFlow,
        post: d.posterior?.mean ?? null,
        lambda: d.lambda,
        usual: d.lambdaUsual?.lambda ?? null,
        lambdaQuote: d.lambdaQuote?.lambda ?? null,
        lambdaOpen: d.lambdaOpen?.lambda ?? null,
        lambdaRest: d.lambdaRest?.lambda ?? null,
        vr: d.vr,
        toZero: d.toZero,
        // a D that is not a measurement is left off the chart, its reason in the tooltip
        d: d.distance?.measured ? d.distance.mean : null,
        dBand: d.distance?.measured ? ([d.distance.lo, d.distance.hi] as [number, number]) : null,
        dConv: d.distance?.convention ?? null,
        dGap: d.distance ? notMeasured(d.distance) : null,
      })),
    [ph.data]
  );
  const scatter = useMemo(
    () =>
      (ph.data?.days ?? [])
        .filter((d) => d.lambda != null && (d.posterior || d.x != null))
        .map((d) => ({
          m: d.posterior?.mean ?? d.x,
          lambda: d.lambda,
          lambdaNorm: d.lambdaNorm ?? null,
          date: d.date,
        })),
    [ph.data]
  );
  const last = ph.data?.days[0];
  const asOf = asOfEt(ph.data?.asOf);
  const hasD = series.some((p) => p.d != null);
  const axis = { fill: colors.textSecondary, fontSize: 9 };

  return (
    <div className="flex-1 min-h-0 overflow-y-auto" style={SCROLLBAR_THIN_LIGHTER}>
      {/* the spins */}
      <div className="px-2 py-1.5 space-y-1 border-b" style={{ borderColor: colors.border }}>
        <div style={sec}>
          <span style={TINT.accent}>DEALER MAP </span>
          expiry × strike · green = dealers long Γ, red = short · depth = size · SIGN{" "}
          {sign === "flow" ? "FLOW" : "CONV"}
          {sign === "convention" &&
            " (the convention paints calls green, puts red — switch to FLOW for the estimate)"}
        </div>
        {map.isPending ? (
          <div style={sec}>Loading…</div>
        ) : map.error ? (
          <div style={sec}>Map unavailable. {map.error.message}</div>
        ) : !map.data?.available || !map.data.cells ? (
          <div style={sec}>{map.data?.reason ?? "No GEX snapshot yet."}</div>
        ) : (
          <DealerMap cells={map.data.cells} spot={map.data.spot} colors={colors} />
        )}
      </div>

      {ph.isPending ? (
        <div className="px-2 py-2" style={sec}>
          Reading the recorded days…
        </div>
      ) : ph.error ? (
        <div className="px-2 py-2" style={sec}>
          Phase unavailable. {ph.error.message}
        </div>
      ) : !ph.data ? (
        <div className="px-2 py-2" style={sec}>
          No tape recorded for {symbol} yet — M, χ and the flip distance come from the recorded
          days.
        </div>
      ) : (
        <>
          {/* the latest day in one line */}
          {last && (
            <div
              className="flex flex-wrap gap-x-4 gap-y-0.5 px-2 py-1 text-[10px] tabular-nums border-b"
              style={{ borderColor: colors.border }}
            >
              <span style={sec}>
                {last.date}
                {asOf && ` · as of ${asOf} ET`}
              </span>
              {ph.data.live && (
                <span
                  style={TINT.pos}
                  title="Today's session is open: the tape grows every minute and this page re-reads it every minute"
                >
                  ● LIVE 1M
                </span>
              )}
              <span title={ph.data.legend.M}>
                <span style={sec}>M </span>
                <span style={{ color: (last.x ?? 0) >= 0 ? POS : NEG }}>{sgn(last.x)}</span>
                <span style={sec}> flow </span>
                {sgn(last.xFlow)}
                <span style={sec}> post </span>
                {sgn(last.posterior?.mean)}
              </span>
              <span title={ph.data.legend.usual}>
                <span style={sec}>λ USUAL </span>
                {last.lambdaUsual ? (
                  <>
                    <span style={TINT.accent}>{lam(last.lambdaUsual)}</span>
                    <span style={sec}> bp · {last.lambdaUsual.days} days</span>
                  </>
                ) : (
                  <span style={sec}>needs 3 earlier days</span>
                )}
              </span>
              <span title={ph.data.legend.chi}>
                <span style={sec}>VR </span>
                {last.vr == null ? "—" : last.vr.toFixed(2)}
              </span>
              <span title={ph.data.legend.T}>
                <span style={sec}>T </span>
                {last.noise == null ? "—" : last.noise.toFixed(3)}
              </span>
              <span title={ph.data.legend.critical}>
                <span style={sec}>TO ZERO Γ </span>
                <span style={TINT.accent}>{pct(last.toZero)}</span>
              </span>
              <span title={ph.data.legend.D}>
                <span style={sec}>D </span>
                {last.distance && !last.distance.measured ? (
                  <span style={sec}>{notMeasured(last.distance)}</span>
                ) : last.distance ? (
                  <>
                    <span style={D_TINT[dSide(last.distance)]}>
                      {last.distance.mean.toFixed(3)}
                    </span>
                    <span style={sec}>
                      {" "}
                      [{last.distance.lo.toFixed(2)} – {last.distance.hi.toFixed(2)}] · CONV{" "}
                    </span>
                    {last.distance.convention.toFixed(2)}
                  </>
                ) : (
                  "—"
                )}
              </span>
              <span className="basis-full" style={sec} title={ph.data.legend.chi}>
                this day alone (mostly noise) · λ{" "}
                {last.lambda == null || last.lambdaSe == null
                  ? "—"
                  : lam({ lambda: last.lambda, se: last.lambdaSe })}{" "}
                · λ/σ {last.lambdaNorm == null ? "—" : last.lambdaNorm.toFixed(2)} · QUOTE{" "}
                {lam(last.lambdaQuote)} · OPEN {ph.data.openMinutes}M {lam(last.lambdaOpen)} · REST{" "}
                {lam(last.lambdaRest)}
              </span>
            </div>
          )}

          <ReadingBox phase={ph.data} colors={colors} />

          {/* M over time */}
          <div className="px-2 pt-1" style={sec}>
            M · dealers&apos; net Γ ÷ gross · <span style={TINT.accent}>CONV</span> ·{" "}
            <span style={TINT.flow}>FLOW</span> · <span style={TINT.post}>POSTERIOR</span>
          </div>
          <div style={{ height: 110 }} role="img" aria-label="Dealers' net gamma share by day">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={series} margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="#1a1a1a" vertical={false} />
                <XAxis dataKey="date" tick={axis} stroke="#333" />
                <YAxis domain={[-1, 1]} ticks={[-1, 0, 1]} width={28} tick={axis} stroke="#333" />
                <ReferenceLine y={0} stroke="#444" />
                <Tooltip
                  isAnimationActive={false}
                  content={({ active, payload }) => {
                    const p = active ? payload?.[0]?.payload : null;
                    return p ? (
                      <Tip
                        colors={colors}
                        lines={[
                          p.date,
                          `CONV ${sgn(p.x)}`,
                          `FLOW ${sgn(p.xFlow)}`,
                          `POST ${sgn(p.post)}`,
                        ]}
                      />
                    ) : null;
                  }}
                />
                <Line dataKey="x" stroke={ACCENT} dot isAnimationActive={false} connectNulls />
                <Line dataKey="xFlow" stroke={FLOWC} dot isAnimationActive={false} connectNulls />
                <Line dataKey="post" stroke={POSTC} dot isAnimationActive={false} connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </div>

          {/* χ over time */}
          <div className="px-2 pt-1" style={sec}>
            χ · <span style={TINT.accent}>λ USUAL</span> bp per unit of flow, from the days before ·
            grey dots = each day&apos;s own λ (mostly noise) · <span style={TINT.flow}>VR</span>{" "}
            5-bar variance ratio (1 = neither runs nor reverses)
          </div>
          <div style={{ height: 110 }} role="img" aria-label="Price susceptibility by day">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={series} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="#1a1a1a" vertical={false} />
                <XAxis dataKey="date" tick={axis} stroke="#333" />
                <YAxis yAxisId="l" width={36} tick={axis} stroke="#333" />
                <YAxis yAxisId="v" orientation="right" width={30} tick={axis} stroke="#333" />
                <ReferenceLine yAxisId="v" y={1} stroke="#444" strokeDasharray="2 2" />
                <Tooltip
                  isAnimationActive={false}
                  content={({ active, payload }) => {
                    const p = active ? payload?.[0]?.payload : null;
                    return p ? (
                      <Tip
                        colors={colors}
                        lines={[
                          p.date,
                          `λ USUAL ${p.usual == null ? "—" : p.usual.toFixed(2)} bp`,
                          `this day's λ ${p.lambda == null ? "—" : p.lambda.toFixed(2)}`,
                          `λ QUOTE ${p.lambdaQuote == null ? "—" : p.lambdaQuote.toFixed(2)}`,
                          `λ OPEN ${p.lambdaOpen == null ? "—" : p.lambdaOpen.toFixed(2)} · REST ${p.lambdaRest == null ? "—" : p.lambdaRest.toFixed(2)}`,
                          `VR ${p.vr == null ? "—" : p.vr.toFixed(2)}`,
                          `to zero Γ ${pct(p.toZero)}`,
                        ]}
                      />
                    ) : null;
                  }}
                />
                <Line
                  yAxisId="l"
                  dataKey="lambda"
                  stroke="none"
                  dot={{ r: 2, fill: colors.textSecondary, stroke: "none" }}
                  isAnimationActive={false}
                />
                <Line
                  yAxisId="l"
                  dataKey="usual"
                  stroke={ACCENT}
                  strokeWidth={2}
                  dot
                  isAnimationActive={false}
                  connectNulls
                />
                <Line
                  yAxisId="v"
                  dataKey="vr"
                  stroke={FLOWC}
                  dot
                  isAnimationActive={false}
                  connectNulls
                />
              </LineChart>
            </ResponsiveContainer>
          </div>

          {/* D: distance to the linear model's singularity */}
          <div className="px-2 pt-1" style={sec}>
            D = 1 + λ·γ · distance to the singularity of λ_eff = λ / D ·{" "}
            <span style={TINT.post}>posterior</span>
            {" with its band · "}&gt; 1 hedging damps, &lt; 1 amplifies, 0 = the model blows up ·
            CONV (all the convention&apos;s gamma on this tape) in the tooltip
          </div>
          {hasD ? (
            <div
              style={{ height: 110 }}
              role="img"
              aria-label="Distance to the feedback singularity by day"
            >
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={series} margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
                  <CartesianGrid stroke="#1a1a1a" vertical={false} />
                  <XAxis dataKey="date" tick={axis} stroke="#333" />
                  <YAxis
                    width={36}
                    tick={axis}
                    stroke="#333"
                    domain={[(lo: number) => Math.min(lo, 0.8), (hi: number) => Math.max(hi, 1.2)]}
                    tickFormatter={(v: number) => v.toFixed(2)}
                  />
                  <ReferenceLine y={1} stroke="#444" strokeDasharray="2 2" />
                  <ReferenceLine y={0} stroke={NEG} strokeDasharray="4 2" ifOverflow="hidden" />
                  <Tooltip
                    isAnimationActive={false}
                    content={({ active, payload }) => {
                      const p = active ? payload?.[0]?.payload : null;
                      return p ? (
                        <Tip
                          colors={colors}
                          lines={[
                            p.date,
                            `D ${p.d == null ? (p.dGap ?? "—") : p.d.toFixed(4)}`,
                            `band ${p.dBand ? `${p.dBand[0].toFixed(3)} – ${p.dBand[1].toFixed(3)}` : "—"}`,
                            `CONV ${p.dConv == null ? "—" : p.dConv.toFixed(2)}`,
                          ]}
                        />
                      ) : null;
                    }}
                  />
                  <Area
                    dataKey="dBand"
                    stroke="none"
                    fill={POSTC}
                    fillOpacity={0.15}
                    isAnimationActive={false}
                    connectNulls
                  />
                  <Line dataKey="d" stroke={POSTC} dot isAnimationActive={false} connectNulls />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="px-2 pb-1" style={sec}>
              {last?.distance
                ? `D ${notMeasured(last.distance)}`
                : "No D yet — needs a calibrated posterior and λ on the same day."}
            </div>
          )}

          {/* χ against M */}
          <div className="px-2 pt-1" style={sec}>
            χ AGAINST M · one dot a day · theory: χ rises as M turns negative, highest where D nears
            0 (M = 0 is only no feedback)
            {ph.data.relation
              ? ` · λ slope ${ph.data.relation.slope.toFixed(2)} (corr ${ph.data.relation.corr.toFixed(2)}, ${ph.data.relation.days} days)`
              : ""}
            {ph.data.relationNorm
              ? ` · λ/σ slope ${ph.data.relationNorm.slope.toFixed(2)} (corr ${ph.data.relationNorm.corr.toFixed(2)})`
              : ""}
          </div>
          <div
            style={{ height: 130 }}
            role="img"
            aria-label="Price susceptibility against dealers' net gamma"
          >
            <ResponsiveContainer width="100%" height="100%">
              <ScatterChart margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="#1a1a1a" />
                <XAxis
                  dataKey="m"
                  type="number"
                  domain={[-1, 1]}
                  ticks={[-1, -0.5, 0, 0.5, 1]}
                  tick={axis}
                  stroke="#333"
                  name="M"
                />
                <YAxis
                  dataKey="lambda"
                  type="number"
                  width={36}
                  tick={axis}
                  stroke="#333"
                  name="λ"
                />
                <ReferenceLine x={0} stroke={ACCENT} strokeDasharray="4 2" />
                <Tooltip
                  isAnimationActive={false}
                  content={({ active, payload }) => {
                    const p = active ? payload?.[0]?.payload : null;
                    return p ? (
                      <Tip
                        colors={colors}
                        lines={[
                          p.date,
                          `M ${sgn(p.m)}`,
                          `λ ${p.lambda.toFixed(2)} bp`,
                          `λ/σ ${p.lambdaNorm == null ? "—" : p.lambdaNorm.toFixed(2)}`,
                        ]}
                      />
                    ) : null;
                  }}
                />
                <Scatter data={scatter} fill={POSTC} isAnimationActive={false} />
              </ScatterChart>
            </ResponsiveContainer>
          </div>

          <div className="px-2 py-2 space-y-1 text-[10px]" style={sec}>
            {ph.data.notes.map((n) => (
              <div key={n} style={TINT.accent}>
                {n}
              </div>
            ))}
            {ph.data.daysUsed < 5 && (
              <div style={TINT.accent}>
                {ph.data.daysUsed} day(s) recorded — each series gains a point per session.
              </div>
            )}
            <div>{ph.data.reading}</div>
            <div>
              M = {ph.data.legend.M}. χ = {ph.data.legend.chi}. T = {ph.data.legend.T}. Zero Γ ={" "}
              {ph.data.legend.critical}. D = {ph.data.legend.D}. H = {ph.data.legend.H}.
            </div>
          </div>
        </>
      )}
    </div>
  );
}
