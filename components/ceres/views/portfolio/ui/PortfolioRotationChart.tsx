"use client";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { memo, useEffect, useMemo, useState } from "react";
import { type Colors, fmtAmt, fmtAxis } from "../helpers";

// The book's own rotation map — four lanes on one time axis (redesigned
// 2026-12-09; the stacked area it replaced let the book's size drown the mix,
// covered the plot with cut labels and needed nine colours):
//   CAPITAL  total open cost, the static base (Thai legacy) shaded under it,
//            book-wide cuts as ▼ under the lane (numbers on hover only)
//   MIX      one row per bucket, colour = the bucket's share of the
//            ACTIVE book that week (the base left out), ◆ = options traded on it
//   FLOW     cost of lots opened ▲ / closed ▼ that week, lot by lot
//   OPTIONS  premium of contracts opened that week (they open and close inside
//            a week, so a week-end snapshot never sees them)
// Backend: /api/v2/portfolio/rotation (backend/portfolio_rotation.py).

export type RotationGroup = "theme" | "sector" | "account";
export type RotationBase = "legacy" | "none";

interface RotationSeries {
  key: string;
  values: number[];
  latest: number;
  peak: number;
  in: number[];
  out: number[];
  open_symbols: string[];
}

interface OptionLane {
  premium_paid: number[];
  premium_received: number[];
  realized: number[];
  delta_notional: number[];
  delta_known: number[];
  opens: number[];
  closes: number[];
  keys: string[][];
  underlyings: string[][];
  outside: number;
}

export interface PortfolioRotationResponse {
  weeks: string[];
  series: RotationSeries[];
  total: number[];
  base: number[];
  base_key: string | null;
  base_open_symbols?: string[];
  flows: { in: number[]; out: number[]; switch: number[] };
  markers: { date: string; kind: "cut"; pct: number; from: number; to: number; label: string }[];
  options?: OptionLane;
  excluded: number;
  /** First week of a long flat opening run that was cut from the chart. */
  flat_since?: string | null;
  base_currency: string;
  group: RotationGroup;
  base_mode: RotationBase;
  taxonomy?: Record<string, string[]>;
  /** Theme → the view it stands for (group=theme, 2026-12-09). */
  views?: Record<string, string>;
  error?: string;
}

const LEFT = 84;
const RIGHT = 128;
const CAP_H = 64;
const ROW_H = 13;
const FLOW_H = 52;
const OPT_H = 30;
const GAP = 16;
const MIX_HUE = "#42a5f5";
const BASE_FILL = "#2a3140";
const IN_C = "#4ade80";
const OUT_C = "#f87171";
// White, not amber: the rainbow MIX scale has yellow in it and ◆ sat on it unseen.
const OPT_C = "#f2f2f2";

/** Turbo colour map (Mikhailov 2019, polynomial fit), t in [0, 1] → "rgb()".
 *  MIX cells use t = 0.15 … 0.92 by share so the smallest share is a visible
 *  blue, not black on black. The user's call (2026-12-09): a rainbow reads
 *  the share faster than one hue's depth. */
export function turbo(t: number): string {
  const x = Math.min(1, Math.max(0, t));
  const ch = (v: number) => Math.round(Math.min(255, Math.max(0, v)));
  const r = 34.61 + x * (1172.33 - x * (10793.56 - x * (33300.12 - x * (38394.49 - x * 14825.05))));
  const g = 23.31 + x * (557.33 + x * (1225.33 - x * (3574.96 - x * (1073.77 + x * 707.56))));
  const b = 27.2 + x * (3211.1 - x * (15327.97 - x * (27814 - x * (22569.18 - x * 6838.66))));
  return `rgb(${ch(r)},${ch(g)},${ch(b)})`;
}
const MIX_T0 = 0.15;
const MIX_T1 = 0.92; // turbo runs to a dark red at 1, too dim on black
const mixColor = (share: number) => turbo(MIX_T0 + (MIX_T1 - MIX_T0) * share);
const RECENT = 12; // weeks summed in the right-hand column
const TINY_ACTIVE = 0.05; // active book below this share of its peak = grey MIX cells

const sumLast = (v: number[], n: number) => v.slice(-n).reduce((a, b) => a + b, 0);

// A callback ref, not useRef + useEffect([]): the measured div mounts only once
// the data is in (the spinner comes first), after a mount-time effect has run.
function useWidth<T extends HTMLElement>() {
  const [el, setEl] = useState<T | null>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    if (!el) return;
    // Measure now too: ResizeObserver only reports on a rendered frame, which a
    // background tab may not get for a while.
    setW(Math.floor(el.getBoundingClientRect().width));
    const ro = new ResizeObserver(([e]) => setW(Math.floor(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return [setEl, w] as const;
}

function PortfolioRotationChartView({
  accountId,
  currency,
  group,
  baseMode,
  colors,
}: {
  accountId: string;
  currency: "THB" | "USD";
  group: RotationGroup;
  baseMode: RotationBase;
  colors: Colors;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const sym = currency === "THB" ? "฿" : "$";
  const money = (v: number) => `${v < 0 ? "−" : ""}${sym}${fmtAmt(Math.abs(v))}`;

  const { data, isLoading, isError } = useQuery<PortfolioRotationResponse>({
    queryKey: ["portfolio-rotation", accountId, currency, group, baseMode],
    queryFn: async () => {
      const qs = new URLSearchParams({ base_currency: currency, group, base: baseMode });
      if (accountId !== "all") qs.set("account_id", accountId);
      const r = await fetch(`/api/v2/portfolio/rotation?${qs}`);
      if (!r.ok) throw new Error("fetch failed");
      return r.json();
    },
    staleTime: 5 * 60 * 1000,
  });

  const model = useMemo(() => {
    if (!data?.weeks?.length) return null;
    const n = data.weeks.length;
    const rows = data.series.filter((s) => s.peak > 0);
    const active = data.weeks.map((_, i) => rows.reduce((a, s) => a + s.values[i], 0));
    const base = data.base.length ? data.base : new Array(n).fill(0);
    const capMax = Math.max(...data.total, 1);
    const flowMax = Math.max(...data.flows.in, ...data.flows.out, 1);
    const opt = data.options;
    const optPrem = opt ? opt.premium_paid.map((p, i) => p + opt.premium_received[i]) : [];
    const optMax = Math.max(...optPrem, 1);
    // Rows: largest now first, then by peak — the eye lands on today's book.
    const ordered = [...rows].sort((a, b) => b.latest - a.latest || b.peak - a.peak);
    const activeMax = Math.max(...active, 1);
    return { n, rows: ordered, active, activeMax, base, capMax, flowMax, opt, optPrem, optMax };
  }, [data]);

  if (isLoading)
    return (
      <div className="flex items-center justify-center" style={{ height: 240 }}>
        <Loader2 className="w-4 h-4 animate-spin" style={{ color: colors.accent }} />
      </div>
    );
  if (isError || !data || data.error || !model)
    return (
      <div
        className="flex items-center justify-center text-[9px] font-mono"
        style={{ height: 240, color: colors.textSecondary }}
      >
        {data?.error ?? "ยังไม่มีล็อตพอจะสร้าง rotation map"}
      </div>
    );

  const { n, rows, active, activeMax, base, capMax, flowMax, opt, optPrem, optMax } = model;
  const plotW = Math.max(width - LEFT - RIGHT, 120);
  const cw = plotW / n;
  const x = (i: number) => LEFT + i * cw;
  const cx = (i: number) => x(i) + cw / 2;
  const bar = Math.max(cw - 1, 1);

  const yCap = 6;
  const yMix = yCap + CAP_H + GAP + 6;
  const mixH = rows.length * ROW_H;
  const yFlow = yMix + mixH + GAP;
  const yOpt = yFlow + FLOW_H + GAP;
  const yAxis = yOpt + (opt ? OPT_H + 12 : -GAP + 12);
  const H = yAxis + 4;

  const capY = (v: number) => yCap + CAP_H - (v / capMax) * CAP_H;
  const linePath = (vals: number[]) =>
    vals.map((v, i) => `${i ? "L" : "M"}${cx(i)},${capY(v)}`).join("");
  const areaPath = (vals: number[]) =>
    `${linePath(vals)}L${cx(n - 1)},${yCap + CAP_H}L${cx(0)},${yCap + CAP_H}Z`;
  const flowMid = yFlow + FLOW_H / 2;
  const fh = (v: number) => (v / flowMax) * (FLOW_H / 2);

  const months: number[] = [];
  data.weeks.forEach((w, i) => {
    if (i === 0 || w.slice(0, 7) !== data.weeks[i - 1].slice(0, 7)) months.push(i);
  });
  const monthStep = Math.max(1, Math.ceil((months.length * 34) / plotW));
  const axisTicks = months.filter((_, k) => k % monthStep === 0);

  const last = n - 1;
  const nowActive = active[last];
  const hasBase = data.base_key != null && base.some((v) => v > 0);
  const swRecent = sumLast(data.flows.switch, RECENT);
  const actRecent = sumLast(active, RECENT) / Math.min(RECENT, n) || 1;
  const t = { fill: colors.textSecondary, fontSize: 9 } as const;
  const tDim = { fill: colors.textDimmed, fontSize: 9 } as const;
  const tNow = { fill: colors.text, fontSize: 9 } as const;

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.floor((e.clientX - r.left - LEFT) / cw);
    setHover(i >= 0 && i < n ? i : null);
  };

  const tip = hover != null ? renderTip(data, hover) : null;
  function renderTip(d: PortfolioRotationResponse, i: number) {
    const mix = rows
      .map((s) => ({ s, v: s.values[i] }))
      .filter((r) => r.v > 0)
      .sort((a, b) => b.v - a.v);
    const moved = rows
      .flatMap((s) => [
        s.in[i] > 0 ? `+${s.key} ${money(s.in[i])}` : null,
        s.out[i] > 0 ? `−${s.key} ${money(s.out[i])}` : null,
      ])
      .filter(Boolean);
    const cut = d.markers.find((m) => m.date === d.weeks[i]);
    const left = cx(i) > width / 2;
    return (
      <div
        className="absolute font-mono pointer-events-none z-10"
        style={{
          top: 0,
          [left ? "right" : "left"]: left ? width - x(i) + 6 : x(i) + cw + 6,
          background: colors.surface,
          border: `1px solid ${colors.borderMid}`,
          padding: 6,
          fontSize: 9,
          color: colors.text,
          minWidth: 190,
          lineHeight: 1.5,
        }}
      >
        <div style={{ color: colors.textSecondary }}>week to {d.weeks[i]}</div>
        <div className="flex justify-between gap-3">
          <span>open cost</span>
          <span>{money(d.total[i])}</span>
        </div>
        {hasBase && (
          <div className="flex justify-between gap-3" style={{ color: colors.textSecondary }}>
            <span>{d.base_key} (base)</span>
            <span>{money(base[i])}</span>
          </div>
        )}
        {cut && (
          <div style={{ color: OUT_C }}>
            ▼ cut −{cut.pct}% ({money(cut.from)} → {money(cut.to)})
          </div>
        )}
        {mix.length > 0 && (
          <div className="mt-1 pt-1" style={{ borderTop: `1px solid ${colors.border}` }}>
            {mix.map(({ s, v }) => (
              <div key={s.key} className="flex justify-between gap-3">
                <span>{s.key}</span>
                <span>
                  {money(v)}
                  <span style={{ color: colors.textSecondary }}>
                    {" "}
                    {active[i] > 0 ? `${((v / active[i]) * 100).toFixed(0)}%` : ""}
                  </span>
                </span>
              </div>
            ))}
          </div>
        )}
        {(d.flows.in[i] > 0 || d.flows.out[i] > 0) && (
          <div className="mt-1 pt-1" style={{ borderTop: `1px solid ${colors.border}` }}>
            <div className="flex justify-between gap-3">
              <span style={{ color: IN_C }}>▲ in {money(d.flows.in[i])}</span>
              <span style={{ color: OUT_C }}>▼ out {money(d.flows.out[i])}</span>
            </div>
            <div style={{ color: colors.textSecondary }}>
              switched between buckets {money(d.flows.switch[i])}
            </div>
            {moved.slice(0, 6).map((m) => (
              <div key={m as string} style={{ color: colors.textSecondary }}>
                {m}
              </div>
            ))}
          </div>
        )}
        {opt && (opt.opens[i] > 0 || opt.closes[i] > 0) && (
          <div className="mt-1 pt-1" style={{ borderTop: `1px solid ${colors.border}` }}>
            <div style={{ color: OPT_C }}>
              options · {opt.underlyings[i].join(" ")} · {opt.opens[i]} open / {opt.closes[i]} close
            </div>
            {opt.premium_paid[i] > 0 && (
              <div className="flex justify-between gap-3">
                <span>premium paid</span>
                <span>{money(opt.premium_paid[i])}</span>
              </div>
            )}
            {opt.premium_received[i] > 0 && (
              <div className="flex justify-between gap-3">
                <span>premium received</span>
                <span>{money(opt.premium_received[i])}</span>
              </div>
            )}
            {opt.delta_known[i] > 0 && (
              <div className="flex justify-between gap-3">
                <span>
                  Δ notional at open ({opt.delta_known[i]}/{opt.opens[i]})
                </span>
                <span>{money(opt.delta_notional[i])}</span>
              </div>
            )}
            {opt.closes[i] > 0 && (
              <div className="flex justify-between gap-3">
                <span>realized</span>
                <span style={{ color: opt.realized[i] >= 0 ? IN_C : OUT_C }}>
                  {money(opt.realized[i])}
                </span>
              </div>
            )}
          </div>
        )}
      </div>
    );
  }

  return (
    <div ref={ref} className="relative w-full min-w-0 font-mono">
      {width > 0 && (
        <svg
          role="img"
          aria-label="Portfolio rotation: capital, mix by bucket, weekly flow and option premium"
          width={width}
          height={H}
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
          style={{ display: "block" }}
        >
          {/* ── CAPITAL ─────────────────────────────────────────────── */}
          <text x={0} y={yCap + 9} {...t}>
            CAPITAL
          </text>
          <text x={0} y={yCap + 21} {...tDim}>
            open cost
          </text>
          <text x={LEFT - 4} y={yCap + 8} textAnchor="end" {...tDim}>
            {fmtAxis(capMax)}
          </text>
          <line
            x1={LEFT}
            x2={LEFT + plotW}
            y1={yCap + CAP_H}
            y2={yCap + CAP_H}
            stroke={colors.border}
          />
          {hasBase && <path d={areaPath(base)} fill={BASE_FILL} />}
          <path d={linePath(data.total)} fill="none" stroke={MIX_HUE} strokeWidth={1.4} />
          {data.markers.map((m) => {
            const i = data.weeks.indexOf(m.date);
            if (i < 0) return null;
            return (
              <path key={m.date} d={`M${cx(i) - 3},${yCap + CAP_H + 3}l3,5l3,-5z`} fill={OUT_C} />
            );
          })}
          <text x={LEFT + plotW + 8} y={yCap + 9} {...tNow}>
            {money(data.total[last])}
          </text>
          {hasBase && (
            <>
              <rect x={LEFT + plotW + 8} y={yCap + 16} width={7} height={7} fill={BASE_FILL} />
              <text x={LEFT + plotW + 19} y={yCap + 23} {...t}>
                {data.base_key} {((base[last] / (data.total[last] || 1)) * 100).toFixed(0)}%
              </text>
              <text x={LEFT + plotW + 8} y={yCap + 35} {...tDim}>
                active {money(nowActive)}
              </text>
            </>
          )}

          {/* ── MIX ─────────────────────────────────────────────────── */}
          <text x={LEFT} y={yMix - 4} {...tDim}>
            MIX · share of {hasBase ? "active (non-base)" : "open"} cost · ◆ options
          </text>
          {[0, 0.25, 0.5, 0.75, 1].map((v, k) => (
            <rect
              key={v}
              x={LEFT + plotW + 8 + k * 14}
              y={yMix - 11}
              width={14}
              height={6}
              fill={mixColor(v)}
            />
          ))}
          <text x={LEFT + plotW + 8} y={yMix - 13} {...tDim}>
            0%
          </text>
          <text x={LEFT + plotW + 78} y={yMix - 13} textAnchor="end" {...tDim}>
            100%
          </text>
          {rows.map((s, r) => {
            const y = yMix + r * ROW_H;
            const now = nowActive > 0 ? s.latest / nowActive : 0;
            return (
              <g key={s.key}>
                <text x={0} y={y + 9} {...(s.latest > 0 ? tNow : t)}>
                  <title>
                    {[s.key, data.views?.[s.key], data.taxonomy?.[s.key]?.join(" ")]
                      .filter(Boolean)
                      .join(" — ")}
                  </title>
                  {s.key.length > 13 ? `${s.key.slice(0, 12)}…` : s.key}
                </text>
                <rect
                  x={LEFT}
                  y={y + 1}
                  width={plotW}
                  height={ROW_H - 2}
                  fill={colors.borderFaint}
                />
                {s.values.map((v, i) => {
                  if (v <= 0 || active[i] <= 0) return null;
                  const share = v / active[i];
                  // A share of a tiny active book (฿5k of crypto in 2024 = 100%)
                  // is not a position worth the eye: drawn grey, not on the scale.
                  const tiny = active[i] < TINY_ACTIVE * activeMax;
                  return (
                    <rect
                      key={data.weeks[i]}
                      x={x(i)}
                      y={y + 1}
                      width={Math.max(cw - 0.5, 0.8)}
                      height={ROW_H - 2}
                      fill={tiny ? "#3a3a3a" : mixColor(share)}
                    />
                  );
                })}
                {opt?.keys.map((ks, i) =>
                  ks.includes(s.key) ? (
                    <path
                      key={`o${data.weeks[i]}`}
                      d={`M${cx(i)},${y + 1}l3.5,${(ROW_H - 2) / 2}l-3.5,${(ROW_H - 2) / 2}l-3.5,-${(ROW_H - 2) / 2}z`}
                      fill={OPT_C}
                      stroke={colors.bg}
                      strokeWidth={0.8}
                    />
                  ) : null
                )}
                <text x={LEFT + plotW + 8} y={y + 9} {...(now > 0 ? tNow : tDim)}>
                  {now > 0 ? `${(now * 100).toFixed(0)}%` : "—"}
                </text>
                {now > 0 && (
                  <text x={LEFT + plotW + 40} y={y + 9} {...t}>
                    {money(s.latest)}
                  </text>
                )}
              </g>
            );
          })}

          {/* ── FLOW ────────────────────────────────────────────────── */}
          <text x={0} y={yFlow + 9} {...t}>
            FLOW
          </text>
          <text x={0} y={yFlow + 21} {...tDim}>
            in ▲ out ▼
          </text>
          <line x1={LEFT} x2={LEFT + plotW} y1={flowMid} y2={flowMid} stroke={colors.border} />
          {data.flows.in.map((v, i) =>
            v > 0 ? (
              <rect
                key={`i${data.weeks[i]}`}
                x={x(i)}
                y={flowMid - fh(v)}
                width={bar}
                height={fh(v)}
                fill={IN_C}
                fillOpacity={0.8}
              />
            ) : null
          )}
          {data.flows.out.map((v, i) =>
            v > 0 ? (
              <rect
                key={`o${data.weeks[i]}`}
                x={x(i)}
                y={flowMid}
                width={bar}
                height={fh(v)}
                fill={OUT_C}
                fillOpacity={0.8}
              />
            ) : null
          )}
          <text x={LEFT + plotW + 8} y={yFlow + 9} {...t}>
            switch {RECENT}W
          </text>
          <text x={LEFT + plotW + 8} y={yFlow + 21} {...tNow}>
            {money(swRecent)}
          </text>
          <text x={LEFT + plotW + 8} y={yFlow + 33} {...tDim}>
            {(swRecent / actRecent).toFixed(1)}× avg active book
          </text>

          {/* ── OPTIONS ─────────────────────────────────────────────── */}
          {opt && (
            <>
              <text x={0} y={yOpt + 9} {...t}>
                OPTIONS
              </text>
              <text x={0} y={yOpt + 21} {...tDim}>
                premium
              </text>
              <line
                x1={LEFT}
                x2={LEFT + plotW}
                y1={yOpt + OPT_H}
                y2={yOpt + OPT_H}
                stroke={colors.border}
              />
              {optPrem.map((v, i) =>
                v > 0 ? (
                  <rect
                    key={`p${data.weeks[i]}`}
                    x={x(i)}
                    y={yOpt + OPT_H - (v / optMax) * OPT_H}
                    width={Math.max(bar, 1.5)}
                    height={(v / optMax) * OPT_H}
                    fill={OPT_C}
                  />
                ) : null
              )}
              {opt.opens.every((c) => c === 0) && (
                <text x={LEFT + 4} y={yOpt + OPT_H - 4} {...tDim}>
                  no option trades in this window
                </text>
              )}
              <text x={LEFT + plotW + 8} y={yOpt + 9} {...t}>
                {RECENT}W paid {money(sumLast(opt.premium_paid, RECENT))}
              </text>
              <text x={LEFT + plotW + 8} y={yOpt + 21} {...t}>
                realized{" "}
                <tspan fill={sumLast(opt.realized, RECENT) >= 0 ? IN_C : OUT_C}>
                  {money(sumLast(opt.realized, RECENT))}
                </tspan>
              </text>
            </>
          )}

          {/* ── axis + crosshair ────────────────────────────────────── */}
          {axisTicks.map((i) => (
            <text key={i} x={x(i)} y={yAxis} {...tDim}>
              {`${data.weeks[i].slice(5, 7)}/${data.weeks[i].slice(2, 4)}`}
            </text>
          ))}
          {hover != null && (
            <line
              x1={cx(hover)}
              x2={cx(hover)}
              y1={yCap}
              y2={yAxis - 9}
              stroke={colors.textSecondary}
              strokeOpacity={0.5}
              strokeDasharray="2 2"
            />
          )}
        </svg>
      )}
      {tip}
      {(data.flat_since || data.excluded > 0 || (opt?.outside ?? 0) > 0) && (
        <div className="mt-1 text-[8px]" style={{ color: colors.textDimmed }}>
          {data.flat_since && (
            <>
              flat {data.flat_since} → {data.weeks[0]} hidden (placeholder entry dates) ·{" "}
            </>
          )}
          {data.excluded > 0 && (
            <>{data.excluded} lots excluded (closed without exit date / no cost) · </>
          )}
          {(opt?.outside ?? 0) > 0 && <>{opt?.outside} option trades before the window</>}
        </div>
      )}
    </div>
  );
}

// Memoised: its parent re-renders on every data load (AnalyticsTab mounts in ~7
// passes) with the same props; without memo each pass re-laid-out this chart.
export const PortfolioRotationChart = memo(PortfolioRotationChartView);
