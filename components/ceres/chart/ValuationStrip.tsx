"use client";

/**
 * The P/E button's readout: mode switch, current reading against its own
 * history, what moved the price over the bars on screen (earnings vs the
 * multiple), and what the ratios mean taken together.
 *
 * The line itself is a pane of the chart (indicators/valuation.ts) so it shares
 * the candles' time axis — this strip only reads the same columns.
 */

import { useMemo } from "react";
import {
  VALUATION_MODES,
  type ValuationData,
  type ValuationMode,
  type ValuationReading,
  barDate,
  decomposeMove,
  firstFinite,
  lastFinite,
  valuationColumns,
  valuationReadings,
} from "../lib/valuation";
import type { OhlcvBar } from "./types";

interface Colors {
  border: string;
  textSecondary: string;
  text: string;
  positive?: string;
  negative?: string;
}

export interface ValuationStripProps {
  data: ValuationData;
  bars: readonly OhlcvBar[];
  mode: ValuationMode;
  onMode: (m: ValuationMode) => void;
  colors: Colors;
}

function zone(pct: number): { name: string; color: string } {
  if (pct < 20) return { name: "CHEAP", color: "#00AA44" };
  if (pct < 40) return { name: "BELOW AVG", color: "#66AA22" };
  if (pct < 60) return { name: "FAIR", color: "#999900" };
  if (pct < 80) return { name: "ABOVE AVG", color: "#CC6600" };
  return { name: "EXPENSIVE", color: "#CC2200" };
}

const TONE: Record<ValuationReading["tone"], string> = {
  pos: "#00AA44",
  neg: "#CC4422",
  warn: "#CC9900",
  neutral: "#888",
};

const sign = (v: number, dp = 1) => `${v >= 0 ? "+" : ""}${v.toFixed(dp)}`;
const at = (a: Float64Array, i: number) => (i >= 0 && Number.isFinite(a[i]) ? a[i] : null);

export function ValuationStrip({ data, bars, mode, onMode, colors }: ValuationStripProps) {
  const view = useMemo(() => {
    const times = bars.map((b) => b.time);
    const closes = Float64Array.from(bars, (b) => b.close);
    const cols = valuationColumns(times, closes, data);
    const last = bars.length - 1;
    // The latest bar is what "now" is; a metric that is a gap there stays null.
    const snap = {
      pe: at(cols.pe, last),
      peg: at(cols.peg, last),
      growth: at(cols.growth, last),
      ey: at(cols.ey, last),
      y10: at(cols.y10, lastFinite(cols.y10)),
      erp: at(cols.erp, last),
      fcfYield: at(cols.fcfYield, last),
    };
    const bands = data.bands ?? {};
    const pePct = data.bands?.pe?.currentPct ?? data.stats?.currentPct ?? null;
    const readings = valuationReadings({
      ...snap,
      pePct: snap.pe == null ? null : pePct,
      erpMedian: bands.erp?.median ?? null,
    });

    // Price move over the bars on screen, split into earnings and multiple.
    const fi = firstFinite(cols.pe);
    const li = lastFinite(cols.pe);
    const move =
      fi >= 0 && li > fi ? decomposeMove(closes[fi], cols.eps[fi], closes[li], cols.eps[li]) : null;
    const span = fi >= 0 && li > fi ? `${barDate(times[fi])} → ${barDate(times[li])}` : null;
    return { snap, pePct, readings, move, span };
  }, [bars, data]);

  const { snap, pePct, readings, move, span } = view;
  const pos = colors.positive ?? "#00AA44";
  const neg = colors.negative ?? "#CC2200";
  const tone = (v: number) => (v >= 0 ? pos : neg);
  const mono = { fontFamily: "monospace" } as const;

  const head = (() => {
    if (mode === "pe") {
      if (snap.pe == null)
        return <span style={{ color: colors.textSecondary }}>P/E n/a (EPS ≤ 0)</span>;
      const z = pePct != null ? zone(pePct) : null;
      const b = data.bands?.pe ?? data.stats;
      return (
        <>
          <span style={{ color: z?.color ?? colors.text, fontWeight: 700 }}>
            {snap.pe.toFixed(1)}x
          </span>
          {z && pePct != null && (
            <span style={{ color: z.color }}>
              {z.name} · {pePct.toFixed(0)}th pct
            </span>
          )}
          {b && (
            <span style={{ color: colors.textSecondary }}>
              p10 {b.p10.toFixed(0)} · med {b.median.toFixed(0)} · p90 {b.p90.toFixed(0)}
            </span>
          )}
        </>
      );
    }
    if (mode === "peg") {
      return (
        <>
          <span style={{ color: "#ba68c8", fontWeight: 700 }}>
            {snap.peg != null ? snap.peg.toFixed(2) : "n/a"}
          </span>
          <span style={{ color: colors.textSecondary }}>
            = P/E {snap.pe != null ? snap.pe.toFixed(1) : "–"} ÷ EPS growth{" "}
            {snap.growth != null ? `${sign(snap.growth, 0)}%` : "–"} YoY
          </span>
          <span style={{ color: colors.textSecondary }}>guides 1.0 / 2.0</span>
        </>
      );
    }
    if (mode === "erp") {
      return (
        <>
          <span style={{ color: snap.erp != null ? tone(snap.erp) : colors.text, fontWeight: 700 }}>
            {snap.erp != null ? `${sign(snap.erp, 2)} pp` : "n/a"}
          </span>
          <span style={{ color: colors.textSecondary }}>
            = EY {snap.ey != null ? `${snap.ey.toFixed(2)}%` : "–"} − {data.rateLabel ?? "10Y"}{" "}
            {snap.y10 != null ? `${snap.y10.toFixed(2)}%` : "–"}
          </span>
          {data.bands?.erp && (
            <span style={{ color: colors.textSecondary }}>
              med {sign(data.bands.erp.median, 2)}
            </span>
          )}
        </>
      );
    }
    return (
      <>
        <span style={{ color: "#26c6da", fontWeight: 700 }}>
          FCF {snap.fcfYield != null ? `${snap.fcfYield.toFixed(2)}%` : "n/a"}
        </span>
        <span style={{ color: colors.textSecondary }}>
          EY {snap.ey != null ? `${snap.ey.toFixed(2)}%` : "–"} ·{" "}
          <span style={{ color: "#ff9800" }}>
            {data.rateLabel ?? "10Y"} {snap.y10 != null ? `${snap.y10.toFixed(2)}%` : "–"}
          </span>
        </span>
        {snap.fcfYield != null && snap.ey != null && snap.ey > 0 && (
          <span style={{ color: colors.textSecondary }}>
            cash/profit {((snap.fcfYield / snap.ey) * 100).toFixed(0)}%
          </span>
        )}
      </>
    );
  })();

  return (
    <div
      className="select-none px-1 py-0.5 text-[9px] leading-tight"
      style={{ ...mono, borderTop: `1px solid ${colors.border}` }}
    >
      <div className="flex items-center gap-2 flex-wrap">
        <span style={{ color: colors.textSecondary, letterSpacing: "0.05em" }}>VALUATION</span>
        {VALUATION_MODES.map((m) => (
          <button
            key={m.id}
            type="button"
            title={m.title}
            aria-pressed={mode === m.id}
            onClick={() => onMode(m.id)}
            className="text-[9px] font-bold"
            style={{ color: mode === m.id ? "#ba68c8" : colors.textSecondary }}
          >
            {m.label}
          </button>
        ))}
        <span style={{ color: colors.border }}>│</span>
        {head}
      </div>

      {move && span && (
        <div
          className="flex items-center gap-2 flex-wrap"
          title="Price = EPS × P/E, so the two parts multiply to the price move"
        >
          <span style={{ color: colors.textSecondary }}>{span}</span>
          <span>
            <span style={{ color: colors.textSecondary }}>ราคา </span>
            <span style={{ color: tone(move.price) }}>{sign(move.price)}%</span>
            <span style={{ color: colors.textSecondary }}> = กำไร </span>
            <span style={{ color: tone(move.eps) }}>{sign(move.eps)}%</span>
            <span style={{ color: colors.textSecondary }}> × P/E </span>
            <span style={{ color: tone(move.multiple) }}>{sign(move.multiple)}%</span>
          </span>
          {move.multipleShare != null && (
            <span style={{ color: colors.textSecondary }}>
              {move.multipleShare < 0
                ? move.multiple < 0
                  ? "→ กำไรโตแต่ตลาดให้ P/E ต่ำลง (de-rate)"
                  : "→ กำไรหดแต่ตลาดให้ P/E สูงขึ้น (re-rate)"
                : move.multipleShare > 0.6
                  ? move.multiple >= 0
                    ? "→ ขึ้นเพราะ P/E ขยาย (re-rate) มากกว่ากำไร"
                    : "→ ลงเพราะ P/E หด (de-rate) มากกว่ากำไร"
                  : move.multipleShare < 0.4
                    ? "→ ราคาขับโดยกำไรเป็นหลัก"
                    : "→ กำไรและ P/E ขับพอ ๆ กัน"}
            </span>
          )}
        </div>
      )}

      {readings.length > 0 && (
        <div className="flex flex-col">
          {readings.map((r) => (
            <span key={r.text} style={{ color: TONE[r.tone] }}>
              · {r.text}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
