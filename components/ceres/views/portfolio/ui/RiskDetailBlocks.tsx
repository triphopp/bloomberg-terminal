"use client";

/**
 * PORT → RISK, foot of the page: two sections, each ONE sentence the
 * screen writes itself plus ONE picture that shows why (2026-10-07; redrawn
 * without boxes 2026-12-22).
 *
 *   WhoCarriesRiskBlock  share of the risk per holding (bar) against its share
 *                        of the book's size (tick)
 *   ModelTrustBlock      each past day against the bad-day line of the days before
 *
 * Every number comes from GET /api/v2/portfolio/risk/metrics — nothing is
 * computed here but the sentences and the size shares: `weight_pct` there is
 * against NAV and passes 100% in total when options carry exposure, so it is
 * shown as a share of all exposure instead (both columns then sum to 100%).
 */

import { useState } from "react";

import type { Colors } from "../helpers";
import { Card, LineSwatch } from "./Section";

/** "-0%" reads as a bug: a value that rounds to zero is written as zero. */
const pct = (v: number, d = 2) => {
  const t = v.toFixed(d);
  return `${Number(t) === 0 ? t.replace("-", "") : t}%`;
};
const signed = (v: number, d = 2) => {
  const t = Math.abs(v).toFixed(d);
  return `${Number(t) === 0 ? "" : v >= 0 ? "+" : "−"}${t}`;
};

// ── 1. Who carries the risk ──────────────────────────────────────────────────

export interface RiskAsset {
  symbol: string;
  weight_pct: number;
  risk_contribution_pct: number;
}

const CARRIER_ROWS = 7;

export function WhoCarriesRiskBlock({ assets, colors }: { assets: RiskAsset[]; colors: Colors }) {
  const [all, setAll] = useState(false);
  if (!assets.length) return null;

  const total = assets.reduce((s, r) => s + Math.abs(r.weight_pct), 0) || 1;
  const rows = assets
    .map((r) => ({
      symbol: r.symbol,
      risk: r.risk_contribution_pct,
      size: (Math.abs(r.weight_pct) / total) * 100,
    }))
    .sort((a, b) => b.risk - a.risk);
  const max = Math.max(...rows.flatMap((r) => [r.risk, r.size]));
  const x = (v: number) => `${(Math.max(0, v) / max) * 100}%`;
  const top = rows[0];
  const spreaders = rows.filter((r) => r.size >= 5 && r.risk <= r.size * 0.5);
  const shown = all ? rows : rows.slice(0, CARRIER_ROWS);

  return (
    <Card
      title="WHAT MOVES THE BOOK"
      colors={colors}
      note="Bar = the share of the book's volatility that comes from the holding, moving together included · Tick = its share of everything held, an option counted as the shares it moves like (delta) · A bar past its tick = more risk than its size"
    >
      <p className="text-[11px] leading-relaxed text-bb-text mb-3">
        <b>{top.symbol}</b> alone is <b>{pct(top.risk)}</b> of the book's swing
        {spreaders.length > 0 && (
          <span className="text-bb-text-sec">
            {" "}
            · {spreaders.map((r) => r.symbol).join(", ")} steady the book
          </span>
        )}
      </p>
      <div className="flex flex-col gap-1 font-mono text-[10px]">
        {shown.map((r) => (
          <div
            key={r.symbol}
            className="grid grid-cols-[112px_minmax(0,1fr)_52px_80px] items-center gap-3 h-5"
            title={`${r.symbol}\nShare of risk ${pct(r.risk)}\nShare of size ${pct(r.size)}`}
          >
            <span className="truncate text-bb-text">{r.symbol}</span>
            <svg width="100%" height={12} aria-hidden="true">
              <rect y={3} width={x(r.risk)} height={6} rx={1.5} className="fill-bb-blue" />
              <line
                x1={x(r.size)}
                x2={x(r.size)}
                y1={0}
                y2={12}
                className="stroke-bb-text"
                strokeWidth={1.5}
              />
            </svg>
            <b className="text-right text-bb-text">{pct(r.risk)}</b>
            <span className="text-right text-[9px] text-bb-text-sec">size {pct(r.size)}</span>
          </div>
        ))}
      </div>
      <div className="flex items-baseline gap-5 pt-2 text-[9px] font-mono text-bb-text-sec">
        <span>
          <svg width={14} height={6} className="inline-block align-middle mr-1" aria-hidden="true">
            <rect width={14} height={6} rx={1.5} className="fill-bb-blue" />
          </svg>
          Share of risk
        </span>
        <span>│ Share of size</span>
        {rows.length > CARRIER_ROWS && (
          <button
            aria-pressed={all}
            type="button"
            className="ml-auto text-bb-accent"
            onClick={() => setAll((v) => !v)}
          >
            {all ? "▾ less" : `▸ ${rows.length - CARRIER_ROWS} more`}
          </button>
        )}
      </div>
    </Card>
  );
}

// ── 3. Can the model be trusted ──────────────────────────────────────────────

export interface BacktestDay {
  d: string;
  /** that day's return, % */
  r: number;
  /** the VaR line that day, % (negative) */
  v: number;
  /** crossed */
  x: boolean;
}

export function ModelTrustBlock({
  series,
  rolling,
  confidence,
  colors,
  children,
}: {
  series: BacktestDay[] | undefined;
  rolling: {
    exceptions: number;
    obs: number | undefined;
    rate: number;
    signal: string;
    kupiec: number;
  };
  confidence: number;
  colors: Colors;
  /** The live forecast log (VarValidationCard) — the test of the real book. */
  children?: React.ReactNode;
}) {
  const P = {
    day: colors.accentBlue,
    line: colors.textSecondary,
    breach: colors.negativeAlt,
  };
  const obs = rolling.obs ?? series?.length ?? 0;
  const expected = obs * (1 - confidence);
  const insufficient = rolling.signal === "INSUFFICIENT_DATA" || !series?.length;
  const recent = series ? series.slice(-20).filter((d) => d.x).length : 0;

  const verdict =
    rolling.signal === "GREEN"
      ? "holds as written"
      : rolling.signal === "YELLOW"
        ? "slightly low — allow for more"
        : "too low — bad days come more often than it says";

  let chart: React.ReactNode = null;
  if (series?.length) {
    const W = 600;
    const H = 120;
    const top = Math.max(...series.map((d) => d.r), 0) * 1.08 || 1;
    const bot = Math.min(...series.map((d) => Math.min(d.r, d.v)), 0) * 1.08 || -1;
    const y = (v: number) => ((top - v) / (top - bot)) * H;
    const step = W / series.length;
    const bar = Math.max(1, step - (step > 4 ? 2 : 0.5));
    const line = series
      .map(
        (d, i) =>
          `${i === 0 ? "M" : "L"}${(i * step).toFixed(1)},${y(d.v).toFixed(1)} H${((i + 1) * step).toFixed(1)}`
      )
      .join(" ");
    chart = (
      <div>
        <div className="flex items-stretch gap-1">
          <div
            className="flex flex-col justify-between tabular-nums text-right"
            style={{ color: colors.textSecondary, fontSize: 9, width: 38 }}
          >
            <span>+{top.toFixed(2)}%</span>
            <span>{bot.toFixed(2)}%</span>
          </div>
          <svg
            viewBox={`0 0 ${W} ${H}`}
            preserveAspectRatio="none"
            className="flex-1"
            style={{ height: H, display: "block" }}
            role="img"
            aria-label={`Daily returns of ${series.length} days against the VaR line; ${rolling.exceptions} days past it`}
          >
            <line
              x1={0}
              x2={W}
              y1={y(0)}
              y2={y(0)}
              stroke={colors.textSecondary}
              strokeWidth={1}
              opacity={0.5}
              vectorEffect="non-scaling-stroke"
            />
            {series.map((d, i) => (
              <rect
                key={d.d}
                x={i * step + (step - bar) / 2}
                width={bar}
                y={Math.min(y(d.r), y(0))}
                height={Math.max(0.6, Math.abs(y(d.r) - y(0)))}
                fill={d.x ? P.breach : P.day}
                opacity={d.x ? 1 : 0.5}
              >
                <title>{`${d.d}\nBook ${signed(d.r, 2)}%\nVaR line ${d.v.toFixed(2)}%${d.x ? "\nPast the line" : ""}`}</title>
              </rect>
            ))}
            <path
              d={line}
              fill="none"
              stroke={P.line}
              strokeWidth={2}
              vectorEffect="non-scaling-stroke"
            />
          </svg>
        </div>
        <div
          className="flex justify-between tabular-nums"
          style={{ color: colors.textSecondary, fontSize: 8.5, marginLeft: 38 }}
        >
          <span>{series[0].d}</span>
          <span>{series[series.length - 1].d}</span>
        </div>
      </div>
    );
  }

  return (
    <Card
      title="CAN THE BAD-DAY FIGURE BE TRUSTED"
      colors={colors}
      note={`Line = the loss expected to be passed on only ${((1 - confidence) * 100).toFixed(0)}% of days (VaR ${(confidence * 100).toFixed(0)}%), from earlier days alone · It is today's book taken back in time, not the one held on those days — the real record is under the chart · ${rolling.kupiec >= 0.05 ? "The statistics do not reject the model" : "The statistics reject the model"} (Kupiec p ${rolling.kupiec.toFixed(3)})`}
    >
      {insufficient ? (
        <p className="text-[11px] text-bb-text">The price history is still too short to test</p>
      ) : (
        <div className="flex flex-col gap-3 font-mono">
          <p className="text-[11px] leading-relaxed text-bb-text">
            Fell past the line on <b>{rolling.exceptions} days</b> of {obs}, about{" "}
            {expected.toFixed(2)} expected →{" "}
            <b className={rolling.signal === "GREEN" ? "text-bb-up-soft" : "text-bb-warn"}>
              {verdict}
            </b>
          </p>
          {chart}
          <div className="flex flex-wrap gap-x-5 text-[9px] text-bb-text-sec">
            <span>
              <LineSwatch color={P.day} width={5} />
              Each day's move
            </span>
            <span>
              <LineSwatch color={P.breach} width={5} />
              Days past the line
            </span>
            <span>
              <LineSwatch color={P.line} width={2} />
              Expected line
            </span>
            {recent >= 3 && (
              <span className="text-bb-text">{recent} of them in the last 20 days</span>
            )}
          </div>
        </div>
      )}
      {children}
    </Card>
  );
}
