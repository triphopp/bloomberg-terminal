"use client";

/**
 * The fitted vol surface as a strike × expiry heatmap (2026-12-09).
 *
 * One raw SVI fit per expiry on OTM quotes (backend `analytics/svi_surface.py`,
 * `/api/options/{symbol}/iv-minimum`), drawn only inside each expiry's quoted strikes;
 * IV or a Black-Scholes Greek at the fitted IV per cell. ▼ = each expiry's lowest IV
 * (closed form), ▲ = its highest quoted IV (an end of the quotes — SVI has no top).
 * Grid logic is `lib/iv-minimum.ts` `sviHeatmap` (pure, tested).
 *
 * Used twice: OPT → the IV SMILE panel's SURFACE view (`IvSmilePanel`, SMILE | SURFACE;
 * a row click shows that expiry's smile), and the stock page's options workbench → VOL
 * SURFACE (`OptionsTab`; OPT hides that tab — it would be the same picture twice).
 */
import { RefreshCw } from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { useIvMinimum } from "../../hooks/useStockData";
import { bsDelta, bsGamma, bsTheta, bsVega, daysToExpiry } from "../../lib/bs-greeks";
import {
  SVI_HEATMAP_BUCKETS,
  type SurfaceScale,
  rampColor,
  rampInk,
  surfaceShades,
  sviHeatmap,
} from "../../lib/iv-minimum";
import { fmtPriceStd } from "../../lib/number-format";
import type { ceresColors } from "../../lib/theme-config";

type SurfaceMetric = "iv" | "call_delta" | "put_delta" | "gamma" | "theta" | "vega";

const SURFACE_METRICS: { id: SurfaceMetric; label: string; desc: string }[] = [
  { id: "iv", label: "IV", desc: "Implied Volatility — the market's expected annual move" },
  {
    id: "call_delta",
    label: "CΔ",
    desc: "Call Delta (0→1): how much call price moves per $1 in spot",
  },
  {
    id: "put_delta",
    label: "PΔ",
    desc: "Put Delta (-1→0): how much put price moves per $1 in spot",
  },
  {
    id: "gamma",
    label: "Γ",
    desc: "Gamma: rate of delta change — peaks at ATM, near zero far OTM/ITM",
  },
  {
    id: "theta",
    label: "Θ",
    desc: "Theta: daily time decay (negative = option loses value per day)",
  },
  {
    id: "vega",
    label: "ν",
    desc: "Vega: value change per +1% in IV — highest at ATM & long-dated",
  },
];

/** Compute a surface metric value given a cell's raw avg IV, strike approx from moneyness */
function computeSurfaceMetric(
  metric: SurfaceMetric,
  spot: number,
  monoPercent: number, // moneyness bucket %
  expiry: string,
  avgIV: number // IV in % (e.g. 25.0)
): number {
  if (!avgIV || avgIV <= 0) return 0;
  if (metric === "iv") return avgIV;

  const K = spot * (1 + monoPercent / 100);
  const T = Math.max(0.003, daysToExpiry(expiry) / 365); // min 1 day
  const sig = Math.max(0.005, avgIV / 100);
  const r = 0.05;

  switch (metric) {
    case "call_delta":
      return +bsDelta(spot, K, T, r, sig, "call").toFixed(4);
    case "put_delta":
      return +bsDelta(spot, K, T, r, sig, "put").toFixed(4);
    case "gamma":
      return +bsGamma(spot, K, T, r, sig).toFixed(6);
    case "theta":
      return +bsTheta(spot, K, T, r, sig, "call").toFixed(4); // daily (already /365 in fn)
    case "vega":
      return +bsVega(spot, K, T, r, sig).toFixed(4);
    default:
      return 0;
  }
}

/** Format a cell value for display (short) */
function fmtCell(v: number, metric: SurfaceMetric): string {
  if (!v) return "·";
  switch (metric) {
    case "iv":
      return `${v.toFixed(0)}`;
    case "call_delta":
      return v.toFixed(2);
    case "put_delta":
      return v.toFixed(2);
    case "gamma":
      return v < 0.001 ? v.toExponential(1) : v.toFixed(4);
    case "theta":
      return v.toFixed(3);
    case "vega":
      return v.toFixed(2);
  }
}

/** Full tooltip label */
function fmtCellFull(v: number, metric: SurfaceMetric): string {
  switch (metric) {
    case "iv":
      return `${v.toFixed(2)}%`;
    case "call_delta":
      return `Δ = ${v.toFixed(4)}`;
    case "put_delta":
      return `Δ = ${v.toFixed(4)}`;
    case "gamma":
      return `Γ = ${v.toFixed(6)}`;
    case "theta":
      return `Θ = ${v.toFixed(4)} $/day`;
    case "vega":
      return `ν = ${v.toFixed(4)} $/1%IV`;
  }
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** 2027-05-28 → "May 28 '27": a year of expiries needs the year, not the ISO width. */
function shortExpiry(iso: string): string {
  const [y, m, d] = iso.split("-");
  const month = MONTHS[Number(m) - 1];
  return month && d && y ? `${month} ${d} '${y.slice(2)}` : iso;
}

// ── Surface sub-view ───────────────────────────────────────────────────────────

export interface SviSurfaceHeatmapProps {
  symbol: string;
  /** Columns are % from this price (the chain's spot, or the live quote on OPT). */
  spot: number;
  colors: typeof ceresColors.dark;
  /** Fit at once (OPT's SURFACE view, opened on purpose) instead of waiting for LOAD. */
  autoLoad?: boolean;
  /** The expiry the rest of the page shows — its row is marked ▶. */
  selectedExpiry?: string | null;
  /** Row click: show that expiry (OPT: switches the panel back to its smile). */
  onSelectExpiry?: (expiry: string) => void;
  /** Inside the smile panel: no card frame, the grid fills the panel. */
  embedded?: boolean;
  /** Re-fit on this interval (OPT while the US session is open). */
  refetchMs?: number | false;
  /** Cell click: that expiry and strike (▼ / ▲ cells: their exact strike), OTM side — OPT opens
   *  it in the CHAIN below to read bid / ask. */
  onSelectCell?: (cell: SurfaceCellPick) => void;
}

export interface SurfaceCellPick {
  expiry: string;
  /** Strike to find in the chain (the nearest listed one is shown). */
  strike: number;
  /** The OTM side at that strike — the quote the fit used. */
  side: "call" | "put";
}

const LS_SCALE = "bloomberg_opt_surface_scale";

export function SviSurfaceHeatmap({
  symbol,
  spot,
  colors,
  autoLoad = false,
  selectedExpiry,
  onSelectExpiry,
  embedded = false,
  refetchMs = false,
  onSelectCell,
}: SviSurfaceHeatmapProps) {
  const [picked, setPicked] = useState<string | null>(null);
  const [loadClicked, setSurfaceEnabled] = useState(false);
  const surfaceEnabled = autoLoad || loadClicked;
  const [metric, setMetric] = useState<SurfaceMetric>("iv");
  const [showNotes, setShowNotes] = useState(false);
  const [scale, setScaleState] = useState<SurfaceScale>(() => {
    if (typeof window === "undefined") return "all";
    try {
      return localStorage.getItem(LS_SCALE) === "row" ? "row" : "all";
    } catch {
      return "all";
    }
  });
  const setScale = (v: SurfaceScale) => {
    setScaleState(v);
    try {
      localStorage.setItem(LS_SCALE, v);
    } catch {
      /* ignore */
    }
  };
  // One raw SVI fit per expiry on OTM quotes (backend analytics/svi_surface.py, out to ~1 year):
  // the heatmap is that fitted surface, drawn only inside each expiry's quoted strikes.
  const query = useIvMinimum(symbol, surfaceEnabled, refetchMs, selectedExpiry);
  const data = query.data;
  // Embedded (OPT → IV SMILE panel): the grid fills the room it is given — rows share the
  // height, strike columns share the width, and the type grows with the cell.
  // Measured on the WRAPPER, whose size comes from the flex layout, never from the table, and
  // which never scrolls vertically: a vertical scrollbar that comes and goes would change the
  // width → the type → the table's height → the scrollbar, and loop (2026-12-09, dragging the
  // OPT divider down). Changes under 2 px are ignored for the same reason.
  const [grid, setGrid] = useState({ w: 0, h: 0 });
  const gridRef = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const w = Math.floor(entry.contentRect.width);
      const h = Math.floor(entry.contentRect.height);
      setGrid((prev) => (Math.abs(prev.w - w) < 2 && Math.abs(prev.h - h) < 2 ? prev : { w, h }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const heat = useMemo(
    () => sviHeatmap(data?.slices ?? [], spot, SVI_HEATMAP_BUCKETS),
    [data, spot]
  );

  // ── Metric value of every drawn cell (IV, or a Greek priced off spot at that IV) ──
  const values = useMemo(
    () =>
      heat.rows.map((row) =>
        SVI_HEATMAP_BUCKETS.map((b) => {
          const iv = row.cells.get(b);
          return iv != null ? computeSurfaceMetric(metric, spot, b, row.expiry, iv) : null;
        })
      ),
    [heat, metric, spot]
  );
  const shades = useMemo(() => surfaceShades(values, scale), [values, scale]);

  // ── Sizing (fixed table layout; side columns in ch of the row type) ──
  const GAP = 1;
  const HEAD_H = 18;
  const n = heat.rows.length;
  const rowH =
    embedded && grid.h > 0 && n
      ? Math.max(18, Math.min(60, Math.floor((grid.h - HEAD_H - GAP * (n + 2) - 4) / n)))
      : null;
  // Rows at their 18 px floor and still too many for the box: only then may it scroll down
  // (row height and type are fixed there, so a scrollbar cannot feed back into them).
  const overflowsAtFloor = rowH === 18 && HEAD_H + GAP * (n + 2) + 18 * n + 4 > grid.h;
  const textFont = rowH ? Math.max(9, Math.min(12, Math.round(rowH * 0.32))) : 9;
  const SIDE_CH = { expiry: 13, ends: 19, flags: 7 };
  const sideCh = SIDE_CH.expiry + SIDE_CH.ends + SIDE_CH.flags;
  const MIN_CELL = 26;
  const cellPx = grid.w
    ? (grid.w - sideCh * textFont * 0.62 - GAP * 26) / SVI_HEATMAP_BUCKETS.length
    : MIN_CELL;
  // The number in a cell grows with the row and the column, whichever is tighter.
  const cellFont = rowH
    ? Math.max(8, Math.min(17, Math.round(rowH * 0.44), Math.floor(cellPx / 2.5)))
    : 9;
  const endsFont = rowH ? Math.max(8, Math.min(textFont, Math.floor(rowH / 2.5))) : textFont;
  const clip = { overflow: "hidden", textOverflow: "ellipsis" } as const;

  const currentMetricInfo = SURFACE_METRICS.find((m) => m.id === metric) ?? SURFACE_METRICS[0];
  const panel = { backgroundColor: colors.surface, borderColor: colors.border };
  const sec = { color: colors.textSecondary };
  const pct = (v: number | null | undefined) =>
    v == null || !Number.isFinite(v) ? "—" : `${v.toFixed(2)}%`;
  const vsF = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;
  const lowest = data?.lowest;
  const highest = data?.highest;
  const btn = (on: boolean) => ({ color: on ? colors.accent : colors.textSecondary });
  const legendText =
    scale === "row"
      ? "low → high per expiry"
      : `${fmtCellFull(metric === "theta" || metric === "put_delta" ? -shades.lo : shades.lo, metric)} → ${fmtCellFull(metric === "theta" || metric === "put_delta" ? -shades.hi : shades.hi, metric)}`;

  return (
    <div
      className={
        embedded ? "px-2 py-1 flex-1 min-h-0 flex flex-col font-mono" : "p-3 border font-mono"
      }
      style={embedded ? { fontSize: 10 } : { ...panel, fontSize: 10 }}
    >
      {/* One toolbar: metric · scale · legend · ⓘ · ↻ */}
      <div className="flex items-center gap-x-3 gap-y-1 flex-wrap shrink-0 mb-1">
        <div className="flex items-center gap-2">
          {SURFACE_METRICS.map((m) => (
            <button
              aria-pressed={metric === m.id}
              key={m.id}
              type="button"
              title={m.desc}
              onClick={() => setMetric(m.id)}
              className="font-bold hover:opacity-70"
              style={btn(metric === m.id)}
            >
              {m.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2" style={sec}>
          {(["all", "row"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={scale === v}
              title={
                v === "all"
                  ? "One colour scale over the whole surface (2nd–98th percentile)"
                  : "Each expiry on its own scale: the shape of its smile and its valley"
              }
              onClick={() => setScale(v)}
              className="font-bold hover:opacity-70"
              style={btn(scale === v)}
            >
              {v.toUpperCase()}
            </button>
          ))}
        </div>
        {data && (
          <div className="flex items-center gap-1.5" style={sec}>
            <div
              className="h-2 rounded-sm"
              style={{
                width: 72,
                background: `linear-gradient(to right, ${rampColor(0)}, ${rampColor(0.5)}, ${rampColor(1)})`,
              }}
            />
            <span>{legendText}</span>
          </div>
        )}
        <div className="ml-auto flex items-center gap-2" style={sec}>
          {data && (
            <span title="Expiries fitted · OTM quotes · log(K/F) · IV model">
              {data.fitted}/{data.slices.length} · {data.ivModel === "black76" ? "B76" : "CRR"}
            </span>
          )}
          <button
            type="button"
            aria-pressed={showNotes}
            title="How to read the surface"
            aria-label="Show how to read the surface"
            className="font-bold hover:opacity-70"
            style={btn(showNotes)}
            onClick={() => setShowNotes((v) => !v)}
          >
            ⓘ
          </button>
          {!surfaceEnabled ? (
            <button
              type="button"
              onClick={() => setSurfaceEnabled(true)}
              className="font-bold hover:opacity-70"
              style={{ color: colors.positive }}
            >
              LOAD
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
              title="Fit the surface again"
              aria-label="Refresh vol surface"
              className="hover:opacity-70"
            >
              <RefreshCw
                className={`h-3 w-3 ${query.isFetching ? "animate-spin" : ""}`}
                style={sec}
              />
            </button>
          )}
        </div>
      </div>

      {data && (
        <div className="flex flex-wrap gap-x-5 shrink-0 mb-1">
          <span title="Lowest fitted IV among expiries whose valley lies inside the quoted strikes">
            <span style={{ color: colors.positive }}>▼ {pct(lowest?.ivPct)}</span>{" "}
            {lowest ? (
              <span style={sec}>
                {shortExpiry(lowest.expiry)} · K {fmtPriceStd(lowest.strike)} (
                {vsF(lowest.distancePct)}) · ATM {pct(lowest.atmIvPct)}
              </span>
            ) : (
              <span style={sec}>no valley inside the quotes</span>
            )}
          </span>
          <span title="Highest fitted IV inside the quoted strikes — always an end of an expiry's quotes (SVI keeps rising beyond them)">
            <span style={{ color: colors.negative }}>▲ {pct(highest?.ivPct)}</span>{" "}
            {highest && (
              <span style={sec}>
                {shortExpiry(highest.expiry)} · K {fmtPriceStd(highest.strike)} (
                {vsF(highest.distancePct)}, {highest.wing})
              </span>
            )}
          </span>
        </div>
      )}

      {showNotes && (
        <p className="text-[9px] mb-1 shrink-0 leading-snug" style={sec}>
          <span style={{ color: colors.accent }}>{currentMetricInfo.label}</span> —{" "}
          {currentMetricInfo.desc}. Each row = a raw SVI fit of one expiry (out to ~1 year) on OTM
          quotes (puts below F, calls above), drawn only inside its quoted strikes; columns = strike
          vs spot. Colour = magnitude on one hue, dark = low, light = high; ALL = one scale over the
          surface (2nd–98th percentile, so a 2-day wing does not wash out the rest), ROW = each
          expiry on its own. ▼ = the bottom of the fitted curve, K = F·e^(m − ρσ/√(1−ρ²)); ▲ = the
          highest IV inside the quotes (SVI has no top, so it is the furthest quoted put or call).
          Codes: ▼↔ = the bottom lies beyond the quotes · CAL✗ = a later expiry has less total
          variance than the one before by more than both fits&apos; RMSE explain · ±N = strike
          window widened to ±N%. Greeks: Black-Scholes at the fitted IV (r=5%). Where vol is set
          lowest / highest — not a cheap or dear option, not a trade.
        </p>
      )}

      {surfaceEnabled && query.isPending && (
        <p className="flex items-center justify-center gap-1 py-6" style={sec}>
          <RefreshCw className="h-3 w-3 animate-spin" /> Fitting one SVI slice per expiry…
        </p>
      )}
      {surfaceEnabled && query.isError && (
        <p className="py-6 text-center" style={{ color: colors.negative }}>
          {query.error.message}
        </p>
      )}

      {data && n > 0 && (
        <div
          ref={embedded ? gridRef : undefined}
          className={
            embedded
              ? `flex-1 min-h-0 overflow-x-auto ${overflowsAtFloor ? "overflow-y-auto" : "overflow-y-hidden"}`
              : "overflow-x-auto"
          }
        >
          <div>
            <table
              className="w-full"
              style={{
                fontSize: textFont,
                tableLayout: "fixed",
                borderCollapse: "separate",
                borderSpacing: GAP,
                minWidth: `calc(${sideCh}ch + ${SVI_HEATMAP_BUCKETS.length * MIN_CELL}px)`,
              }}
            >
              <thead>
                <tr style={{ height: HEAD_H, lineHeight: `${HEAD_H - 2}px` }}>
                  <th
                    className="text-right pr-1.5 font-normal whitespace-nowrap"
                    style={{ ...sec, ...clip, width: `${SIDE_CH.expiry}ch` }}
                    title="Rows = expiries · columns = strike, % from spot"
                  >
                    K/S %
                  </th>
                  {SVI_HEATMAP_BUCKETS.map((b) => (
                    <th
                      key={b}
                      className="text-center font-normal"
                      style={{
                        color: b === 0 ? colors.accent : colors.textSecondary,
                        fontWeight: b === 0 ? 700 : 400,
                      }}
                    >
                      {b > 0 ? `+${b}` : b}
                    </th>
                  ))}
                  <th
                    className="text-right pl-1.5 font-normal whitespace-nowrap"
                    style={{ ...sec, ...clip, width: `${SIDE_CH.ends}ch` }}
                  >
                    ▼▲ K · IV
                  </th>
                  <th style={{ width: `${SIDE_CH.flags}ch` }} />
                </tr>
              </thead>
              <tbody>
                {heat.rows.map((row, ri) => {
                  const s = row.slice;
                  const flags = [
                    s.minimum && !s.minimum.inRange ? "▼ beyond quotes" : null,
                    s.calendar && !s.calendar.ok ? `CAL ✗ vs ${s.calendar.vs}` : null,
                    s.rangePct != null && s.rangePct !== data.rangePct ? `K ±${s.rangePct}%` : null,
                  ].filter(Boolean);
                  const shortFlags = [
                    s.minimum && !s.minimum.inRange ? "▼↔" : null,
                    s.calendar && !s.calendar.ok ? "CAL✗" : null,
                    s.rangePct != null && s.rangePct !== data.rangePct ? `±${s.rangePct}` : null,
                  ].filter(Boolean);
                  const lowText = s.minimum
                    ? `${fmtPriceStd(s.minimum.strike)} · ${pct(s.minimum.ivPct)}`
                    : "—";
                  const highText = s.maximum
                    ? `${fmtPriceStd(s.maximum.strike)} · ${pct(s.maximum.ivPct)}`
                    : "—";
                  const isSelected = selectedExpiry === row.expiry;
                  const label = (
                    <>
                      {isSelected ? "▶ " : ""}
                      {shortExpiry(row.expiry)}{" "}
                      <span style={{ color: isSelected ? colors.accent : colors.textSecondary }}>
                        {row.days}D
                      </span>
                    </>
                  );
                  return (
                    <tr key={row.expiry} style={rowH ? { height: rowH } : undefined}>
                      <td
                        className="text-right pr-1.5 whitespace-nowrap"
                        style={{
                          ...clip,
                          color: isSelected ? colors.accent : colors.text,
                          fontWeight: isSelected ? 700 : 400,
                        }}
                        title={
                          [
                            row.expiry,
                            onSelectExpiry ? "click: show this expiry's smile" : null,
                            s.notes.join(" · ") || null,
                          ]
                            .filter(Boolean)
                            .join(" · ") || undefined
                        }
                      >
                        {onSelectExpiry ? (
                          <button
                            type="button"
                            aria-pressed={isSelected}
                            className="hover:opacity-70"
                            style={{ color: "inherit", fontWeight: "inherit" }}
                            onClick={() => onSelectExpiry(row.expiry)}
                          >
                            {label}
                          </button>
                        ) : (
                          label
                        )}
                      </td>
                      {s.status !== "ok" ? (
                        <td colSpan={SVI_HEATMAP_BUCKETS.length + 2} className="px-1" style={sec}>
                          {s.reason ?? "unavailable"}
                        </td>
                      ) : (
                        <>
                          {SVI_HEATMAP_BUCKETS.map((b, bi) => {
                            const v = values[ri][bi];
                            const t = shades.t[ri][bi];
                            const isMin = row.minBucket === b;
                            const isMax = row.maxBucket === b;
                            if (v == null || t == null) {
                              return (
                                <td
                                  key={b}
                                  title="outside the quoted strikes"
                                  style={{
                                    borderTop: b === 0 ? `1px dotted ${colors.border}` : undefined,
                                  }}
                                />
                              );
                            }
                            const iv = row.cells.get(b) ?? null;
                            const mark = isMin ? colors.positive : isMax ? colors.negative : null;
                            const pickKey = `${row.expiry}|${b}`;
                            const isPicked = picked === pickKey;
                            const cellStrike =
                              (isMin ? s.minimum?.strike : isMax ? s.maximum?.strike : null) ??
                              spot * (1 + b / 100);
                            const rings = [
                              isPicked ? `inset 0 0 0 2px ${colors.accent}` : null,
                              mark ? `inset 0 0 0 ${isPicked ? 4 : 2}px ${mark}` : null,
                            ].filter(Boolean);
                            const tooltip = `${shortExpiry(row.expiry)} · K ${fmtPriceStd(cellStrike)} (${vsF((cellStrike / spot - 1) * 100)}) · ${fmtCellFull(v, metric)}${metric !== "iv" && iv != null ? ` · IV ${iv.toFixed(1)}%` : ""}${isMin ? " · ▼ lowest IV of this expiry" : ""}${isMax ? " · ▲ highest quoted IV of this expiry" : ""}${onSelectCell ? " · click: open in the chain below" : ""}`;
                            return (
                              <td
                                key={b}
                                className={`text-center ${onSelectCell ? "" : "cursor-default"}`}
                                title={tooltip}
                                style={{
                                  position: "relative",
                                  backgroundColor: rampColor(t),
                                  color: rampInk(t),
                                  fontSize: cellFont,
                                  fontWeight: mark || isPicked ? 700 : 500,
                                  fontVariantNumeric: "tabular-nums",
                                  borderRadius: 2,
                                  boxShadow: rings.length ? rings.join(", ") : undefined,
                                  lineHeight: 1,
                                  ...clip,
                                }}
                              >
                                {onSelectCell ? (
                                  <button
                                    type="button"
                                    aria-pressed={isPicked}
                                    aria-label={tooltip}
                                    className="absolute inset-0 w-full h-full cursor-pointer hover:underline"
                                    style={{ color: "inherit", font: "inherit" }}
                                    onClick={() => {
                                      setPicked(pickKey);
                                      onSelectCell({
                                        expiry: row.expiry,
                                        strike: cellStrike,
                                        side: cellStrike < spot ? "put" : "call",
                                      });
                                    }}
                                  >
                                    {fmtCell(v, metric)}
                                  </button>
                                ) : (
                                  fmtCell(v, metric)
                                )}
                              </td>
                            );
                          })}
                          <td
                            className="text-right pl-1.5 whitespace-nowrap"
                            style={{ ...clip, fontSize: endsFont, lineHeight: 1.2 }}
                            title={`▼ lowest ${lowText} · ▲ highest quoted ${highText}`}
                          >
                            <div style={{ ...clip, color: colors.positive }}>▼ {lowText}</div>
                            <div style={{ ...clip, color: colors.negative }}>▲ {highText}</div>
                          </td>
                          <td
                            className="text-left pl-1 whitespace-nowrap"
                            style={{
                              ...clip,
                              fontSize: endsFont,
                              color: colors.negative,
                            }}
                            title={[
                              ...flags,
                              `fit RMSE ${s.fit?.rmseIvPct?.toFixed(2) ?? "—"}pp · ${s.fit?.usedPoints ?? 0} strikes`,
                            ].join(" · ")}
                          >
                            {shortFlags.join(" ")}
                          </td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {!surfaceEnabled && (
        <p className="py-8 text-center" style={sec}>
          One SVI curve per expiry out to ~1 year (~10 chains + CRR IV). <strong>LOAD</strong> to
          fit.
        </p>
      )}
    </div>
  );
}
