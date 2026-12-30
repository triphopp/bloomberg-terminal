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
 * a row click shows that expiry's smile), and the options workbench → VOL SURFACE
 * (`OptionsTab`; OPT hides that tab — it would be the same picture twice — and the stock page,
 * which showed it, has had no options tab since 2026-12-29).
 *
 * Finding a strike (2026-12-17): columns are listed strikes, not bare percentages
 * (`lib/surface-columns.ts`); FIND K gives a typed strike its own column; SIDE says whether a
 * cell speaks for the OTM contract, the call or the put; `SurfaceStrikeBar` reads both sides.
 */
import { RefreshCw } from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { useIvMinimum, useOptionTerms } from "../../hooks/useStockData";
import { bsDelta, bsGamma, bsTheta, bsVega, daysToExpiry } from "../../lib/bs-greeks";
import {
  SVI_HEATMAP_BUCKETS,
  type SurfaceScale,
  rampColor,
  rampInk,
  surfaceShades,
  sviHeatmap,
} from "../../lib/iv-minimum";
import { SIDE_COLOR } from "../../lib/iv-smile";
import { fmtPriceStd } from "../../lib/number-format";
import { asOfDate } from "../../lib/saved-chain";
import {
  type ListedStrike,
  type SurfaceSide,
  fmtStrike,
  marginFont,
  marginsFit,
  sideAt,
  surfaceColumns,
} from "../../lib/surface-columns";
import type { ceresColors } from "../../lib/theme-config";
import { type SurfaceChain, type SurfacePick, SurfaceStrikeBar } from "./surface-strike-bar";

type SurfaceMetric = "iv" | "delta" | "gamma" | "theta" | "vega";

const SURFACE_METRICS: { id: SurfaceMetric; label: string; desc: string }[] = [
  { id: "iv", label: "IV", desc: "Implied Volatility — the market's expected annual move" },
  {
    id: "delta",
    label: "Δ",
    desc: "Delta of the side chosen (call 0→1, put −1→0): price move per $1 in spot",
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

const SIDES: { id: SurfaceSide; label: string; desc: string }[] = [
  {
    id: "otm",
    label: "OTM",
    desc: "Each cell speaks for its out-of-the-money contract: puts below spot, calls above — the quotes the curve was fitted to",
  },
  { id: "call", label: "CALL", desc: "Every cell speaks for the call: its delta, theta, quotes" },
  { id: "put", label: "PUT", desc: "Every cell speaks for the put: its delta, theta, quotes" },
];
const SIDE_IV_NOTE =
  "IV is one number per strike: a call and a put of the same strike and expiry share it (put-call parity), so switching side does not change the IV grid";

/** A cell's value: the fitted IV, or a Black-Scholes Greek of `side` at that IV. */
function computeSurfaceMetric(
  metric: SurfaceMetric,
  spot: number,
  K: number,
  expiry: string,
  avgIV: number, // IV in % (e.g. 25.0)
  side: "call" | "put",
  /** The short rate, continuous (`useOptionTerms`); a Greek waits for it. */
  r: number | undefined,
  now?: Date
): number {
  if (!avgIV || avgIV <= 0) return 0;
  if (metric === "iv") return avgIV;
  if (r == null) return 0;

  const T = Math.max(0.003, daysToExpiry(expiry, now) / 365); // min 1 day
  const sig = Math.max(0.005, avgIV / 100);

  switch (metric) {
    case "delta":
      return +bsDelta(spot, K, T, r, sig, side).toFixed(4);
    case "gamma":
      return +bsGamma(spot, K, T, r, sig).toFixed(6);
    case "theta":
      return +bsTheta(spot, K, T, r, sig, side).toFixed(4); // daily (already /365 in fn)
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
    case "delta":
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
    case "delta":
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

/**
 * One line of the ▼▲ column — its head, a lowest and a highest are the same three slots
 * (mark │ strike │ IV, figures right-aligned), so the labels stand over their figures.
 * No strike = `iv` is a note across both slots.
 */
function EndsLine({
  mark,
  strike,
  iv,
  font,
  color,
}: {
  mark: string;
  strike: string | null;
  iv: string;
  font: number;
  color?: string;
}) {
  const line = { color, fontSize: font, gridTemplateColumns: "2ch minmax(0,1fr) 8ch" };
  return (
    <div className="grid text-right whitespace-nowrap tabular-nums" style={line}>
      <span className="text-left">{mark}</span>
      {strike != null && <span className="truncate">{strike}</span>}
      <span className={strike == null ? "col-span-2 truncate" : undefined}>{iv}</span>
    </div>
  );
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
  /** Which chain (lib/saved-chain.ts); default: the last saved session when there are no quotes. */
  saved?: string;
  /** Cell click: that expiry and strike (▼ / ▲ cells: their exact strike), OTM side — OPT opens
   *  it in the CHAIN below to read bid / ask. */
  onSelectCell?: (cell: SurfaceCellPick) => void;
  /** Strikes the expiries list: the columns are picked from them. */
  strikes?: readonly ListedStrike[];
  /** The chain of an expiry when the page holds it (null = loading) — both sides' quotes. */
  chainOf?: (expiry: string) => SurfaceChain | null;
  /** ±1σ to an expiry, percent of spot. */
  movePctOf?: (expiry: string) => number | null;
}

export interface SurfaceCellPick {
  expiry: string;
  /** Strike to find in the chain (the nearest listed one is shown). */
  strike: number;
  /** The side picked: SIDE's, or the OTM one at that strike. */
  side: "call" | "put";
}

const LS_SCALE = "bloomberg_opt_surface_scale";
const LS_SIDE = "bloomberg_opt_surface_side";
/** Below this width the strike line wraps: its second row is kept from the start. */
const STRIKE_BAR_PX = 1000;
/** A native scrollbar on Windows; overlay ones take nothing, which only leaves a little air. */
const SCROLLBAR_PX = 15;
const NO_STRIKES: readonly ListedStrike[] = [];

export function SviSurfaceHeatmap({
  symbol,
  spot,
  colors,
  autoLoad = false,
  selectedExpiry,
  onSelectExpiry,
  embedded = false,
  refetchMs = false,
  saved,
  onSelectCell,
  strikes = NO_STRIKES,
  chainOf,
  movePctOf,
}: SviSurfaceHeatmapProps) {
  const [picked, setPicked] = useState<SurfacePick | null>(null);
  // A strike typed in FIND K: a column of its own.
  const [pinned, setPinned] = useState<number | null>(null);
  // The cell under the mouse lights its strike and its expiry in the margins.
  const [hover, setHover] = useState<{ expiry: string; strike: number } | null>(null);
  const [side, setSideState] = useState<SurfaceSide>(() => {
    if (typeof window === "undefined") return "otm";
    try {
      const saved = localStorage.getItem(LS_SIDE);
      return SIDES.find((s) => s.id === saved)?.id ?? "otm";
    } catch {
      return "otm";
    }
  });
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
  const query = useIvMinimum(symbol, surfaceEnabled, refetchMs, selectedExpiry, saved);
  const rate = useOptionTerms(symbol, surfaceEnabled, saved).data?.rate.continuous;
  const data = query.data;
  const asOf = data?.asOf;
  const now = useMemo(() => asOfDate(asOf), [asOf]);
  // Embedded (OPT → IV SMILE panel): the grid fills the room it is given — rows share the
  // height, strike columns share the width, and the type grows with the cell.
  // Measured on the WRAPPER, whose size comes from the flex layout, never from the table, and
  // which never scrolls vertically: a vertical scrollbar that comes and goes would change the
  // width → the type → the table's height → the scrollbar, and loop (2026-12-09, dragging the
  // OPT divider down). Changes under 2 px are ignored for the same reason.
  // The BORDER box is read, not the content box: a scrollbar takes 15 px out of the content box
  // and nothing out of the border box, so no scrollbar can change what is measured here.
  const [grid, setGrid] = useState({ w: 0, h: 0 });
  const gridRef = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const box = entry.borderBoxSize[0];
      const w = Math.floor(box.inlineSize);
      const h = Math.floor(box.blockSize);
      setGrid((prev) => (Math.abs(prev.w - w) < 2 && Math.abs(prev.h - h) < 2 ? prev : { w, h }));
    });
    ro.observe(el, { box: "border-box" });
    return () => ro.disconnect();
  }, []);
  const columns = useMemo(
    () => surfaceColumns(spot, strikes, SVI_HEATMAP_BUCKETS, pinned),
    [spot, strikes, pinned]
  );
  const heat = useMemo(
    () =>
      sviHeatmap(
        data?.slices ?? [],
        spot,
        columns.map((c) => c.pct)
      ),
    [data, spot, columns]
  );

  const pickCell = (expiry: string, strike: number, as?: "call" | "put") => {
    const cell = { expiry, strike, side: as ?? sideAt(side, strike, spot) };
    setPicked(cell);
    onSelectCell?.(cell);
  };
  const setSide = (v: SurfaceSide) => {
    setSideState(v);
    try {
      localStorage.setItem(LS_SIDE, v);
    } catch {
      /* ignore */
    }
    // What is already picked follows the switch, here and in the chain below.
    if (picked) pickCell(picked.expiry, picked.strike, sideAt(v, picked.strike, spot));
  };
  // The expiry a bare strike is read in: the page's, else the last picked, else the nearest.
  const strikeExpiry = selectedExpiry ?? picked?.expiry ?? heat.rows[0]?.expiry;
  const pinStrike = (k: number | null) => {
    setPinned(k);
    if (k != null && onSelectCell && strikeExpiry) pickCell(strikeExpiry, k);
  };

  // ── Metric value of every drawn cell (IV, or a Greek priced off spot at that IV) ──
  const values = useMemo(
    () =>
      heat.rows.map((row) =>
        columns.map((c) => {
          const iv = row.cells.get(c.pct);
          return iv != null
            ? computeSurfaceMetric(
                metric,
                spot,
                c.strike,
                row.expiry,
                iv,
                sideAt(side, c.strike, spot),
                rate,
                now
              )
            : null;
        })
      ),
    [heat, metric, spot, columns, side, rate, now]
  );
  const shades = useMemo(() => surfaceShades(values, scale), [values, scale]);

  // ── Sizing (fixed table layout; side columns in ch of the row type) ──
  const GAP = 1;
  const HEAD_H = 30; // strike over % from spot
  const n = heat.rows.length;
  const SIDE_CH = { expiry: 18, ends: 19, flags: 6 };
  const sideCh = SIDE_CH.expiry + SIDE_CH.ends + SIDE_CH.flags;
  const MIN_CELL = 26;
  const cellsPx = columns.length * MIN_CELL + GAP * (columns.length + 5);
  // A box too narrow even for the smallest type scrolls sideways: leave the scrollbar its room.
  const roomH = grid.h - (marginsFit(grid.w, sideCh, cellsPx) ? 0 : SCROLLBAR_PX);
  const rowH =
    embedded && grid.h > 0 && n
      ? Math.max(18, Math.min(60, Math.floor((roomH - HEAD_H - GAP * (n + 2) - 4) / n)))
      : null;
  // Rows at their 18 px floor and still too many for the box: only then may it scroll down
  // (row height and type are fixed there, so a scrollbar cannot feed back into them).
  const overflowsAtFloor = rowH === 18 && HEAD_H + GAP * (n + 2) + 18 * n + 4 > roomH;
  const textFont = rowH ? marginFont(rowH, grid.w, sideCh, cellsPx) : 9;
  const cellPx = grid.w
    ? (grid.w - sideCh * textFont * 0.62 - GAP * (columns.length + 5)) / Math.max(1, columns.length)
    : MIN_CELL;
  // The number in a cell grows with the row and the column, whichever is tighter.
  const cellFont = rowH
    ? Math.max(8, Math.min(17, Math.round(rowH * 0.44), Math.floor(cellPx / 2.5)))
    : 9;
  // Strikes are the thing looked for: as large as the widest one lets them be.
  const strikeChars = columns.reduce((w, c) => Math.max(w, fmtStrike(c.strike).length), 3);
  const strikeFont = Math.max(8, Math.min(13, Math.floor(cellPx / (strikeChars * 0.62))));
  const endsFont = rowH ? Math.max(8, Math.min(textFont, Math.floor(rowH / 2.5))) : textFont;
  const clip = { overflow: "hidden", textOverflow: "ellipsis" } as const;
  const headRow = { height: HEAD_H };

  const currentMetricInfo = SURFACE_METRICS.find((m) => m.id === metric) ?? SURFACE_METRICS[0];
  const panel = { backgroundColor: colors.surface, borderColor: colors.border };
  const sec = { color: colors.textSecondary };
  const pct = (v: number | null | undefined) =>
    v == null || !Number.isFinite(v) ? "—" : `${v.toFixed(2)}%`;
  const vsF = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;
  const lowest = data?.lowest;
  const highest = data?.highest;
  const btn = (on: boolean) => ({ color: on ? colors.accent : colors.textSecondary });
  // Shades go by size, so the legend carries the sign: thetas are paid, put deltas are short.
  const sign = metric === "theta" || (metric === "delta" && side === "put") ? -1 : 1;
  const legendText =
    scale === "row"
      ? "low → high per expiry"
      : metric === "delta" && side === "otm"
        ? `|Δ| ${shades.lo.toFixed(2)} → ${shades.hi.toFixed(2)}`
        : `${fmtCellFull(sign * shades.lo, metric)} → ${fmtCellFull(sign * shades.hi, metric)}`;
  const pickedColumn = picked
    ? columns.reduce<(typeof columns)[number] | null>(
        (best, c) =>
          !best || Math.abs(c.strike - picked.strike) < Math.abs(best.strike - picked.strike)
            ? c
            : best,
        null
      )
    : null;
  const strikeHead = (c: (typeof columns)[number]) => {
    const lit = c.strike === hover?.strike || c.strike === pickedColumn?.strike || c.pinned;
    const ink = {
      color: lit ? colors.accent : SIDE_COLOR[sideAt(side, c.strike, spot)],
      fontSize: strikeFont,
      fontWeight: lit || c.atm ? 700 : 500,
      textDecoration: lit ? "underline" : undefined,
    };
    const under = { color: c.atm ? colors.text : colors.textSecondary, fontSize: 9 };
    const move = `${c.pct >= 0 ? "+" : ""}${c.pct.toFixed(Math.abs(c.pct) < 9.95 ? 1 : 0)}`;
    return (
      <>
        <div style={ink}>{fmtStrike(c.strike)}</div>
        <div style={under}>{c.atm ? "ATM" : move}</div>
      </>
    );
  };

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
          {SIDES.map((s) => (
            <button
              key={s.id}
              type="button"
              aria-pressed={side === s.id}
              title={metric === "iv" ? `${s.desc}. ${SIDE_IV_NOTE}` : s.desc}
              onClick={() => setSide(s.id)}
              className="font-bold hover:opacity-70"
              style={
                side === s.id && s.id !== "otm" ? { color: SIDE_COLOR[s.id] } : btn(side === s.id)
              }
            >
              {s.label}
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

      {data && n > 0 && (
        <SurfaceStrikeBar
          pick={picked}
          source={chainOf ? (picked ? chainOf(picked.expiry) : null) : undefined}
          spot={spot}
          now={now}
          movePct={picked ? (movePctOf?.(picked.expiry) ?? null) : null}
          expiryLabel={picked ? shortExpiry(picked.expiry) : ""}
          pinned={pinned}
          twoLines={embedded && grid.w > 0 && grid.w < STRIKE_BAR_PX}
          onPin={pinStrike}
          onPick={(k, as) => picked && pickCell(picked.expiry, k, as)}
          colors={colors}
        />
      )}

      {showNotes && (
        <p className="text-[9px] mb-1 shrink-0 leading-snug" style={sec}>
          <span style={{ color: colors.accent }}>{currentMetricInfo.label}</span> —{" "}
          {currentMetricInfo.desc}. Each row = a raw SVI fit of one expiry (out to ~1 year) on OTM
          quotes (puts below F, calls above), drawn only inside its quoted strikes. Columns = listed
          strikes, with % from spot under each (blue = the cell speaks for a call, orange = a put;
          SIDE switches it; IV is the same for both). FIND K gives a strike its own column. Colour =
          magnitude on one hue, dark = low, light = high; ALL = one scale over the surface (2nd–98th
          percentile, so a 2-day wing does not wash out the rest), ROW = each expiry on its own. ▼ =
          the bottom of the fitted curve, K = F·e^(m − ρσ/√(1−ρ²)); ▲ = the highest IV inside the
          quotes (SVI has no top, so it is the furthest quoted put or call). Beyond quotes = the
          bottom lies past the last quoted strike. Codes: CAL✗ = a later expiry has less total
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
                minWidth: `calc(${sideCh}ch + ${columns.length * MIN_CELL}px)`,
              }}
            >
              <thead>
                <tr className="leading-tight align-bottom" style={headRow}>
                  <th
                    className="text-right pr-1.5 font-normal whitespace-nowrap"
                    style={{ ...sec, ...clip, width: `${SIDE_CH.expiry}ch` }}
                    title="Rows = expiries · columns = strike, with % from spot under it"
                  >
                    <div>K</div>
                    <div className="text-[9px]">% vs S</div>
                  </th>
                  {columns.map((c) => (
                    <th key={c.strike} className="text-center font-normal whitespace-nowrap">
                      {onSelectCell && strikeExpiry ? (
                        <button
                          type="button"
                          className="w-full hover:opacity-70"
                          title={`K ${fmtStrike(c.strike)} · click: both sides' quotes, ${shortExpiry(strikeExpiry)}`}
                          onClick={() => pickCell(strikeExpiry, c.strike)}
                        >
                          {strikeHead(c)}
                        </button>
                      ) : (
                        strikeHead(c)
                      )}
                    </th>
                  ))}
                  <th
                    className="text-right pl-1.5 font-normal whitespace-nowrap"
                    style={{ ...sec, ...clip, width: `${SIDE_CH.ends}ch` }}
                  >
                    <EndsLine font={endsFont} mark="▼▲" strike="K" iv="IV" />
                  </th>
                  <th style={{ width: `${SIDE_CH.flags}ch` }} />
                </tr>
              </thead>
              <tbody onMouseLeave={() => setHover(null)}>
                {heat.rows.map((row, ri) => {
                  const s = row.slice;
                  const flags = [
                    s.minimum && !s.minimum.inRange ? "▼ beyond quotes" : null,
                    s.calendar && !s.calendar.ok ? `CAL ✗ vs ${s.calendar.vs}` : null,
                    s.rangePct != null && s.rangePct !== data.rangePct ? `K ±${s.rangePct}%` : null,
                  ].filter(Boolean);
                  const shortFlags = [
                    s.calendar && !s.calendar.ok ? "CAL✗" : null,
                    s.rangePct != null && s.rangePct !== data.rangePct ? `±${s.rangePct}` : null,
                  ].filter(Boolean);
                  // Below the quotes' reach the curve's bottom is an extrapolation (a year out it
                  // can land at K 1,028,615): say so, never print that strike.
                  const lowText = s.minimum
                    ? !s.minimum.inRange
                      ? "beyond quotes"
                      : `${fmtPriceStd(s.minimum.strike)} · ${pct(s.minimum.ivPct)}`
                    : "—";
                  const highText = s.maximum
                    ? `${fmtPriceStd(s.maximum.strike)} · ${pct(s.maximum.ivPct)}`
                    : "—";
                  const isSelected = selectedExpiry === row.expiry;
                  const isLit = isSelected || hover?.expiry === row.expiry;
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
                          color: isLit ? colors.accent : colors.text,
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
                        <td colSpan={columns.length + 2} className="px-1" style={sec}>
                          {s.reason ?? "unavailable"}
                        </td>
                      ) : (
                        <>
                          {columns.map((c, bi) => {
                            const b = c.pct;
                            const v = values[ri][bi];
                            const t = shades.t[ri][bi];
                            const isMin = row.minBucket === b;
                            const isMax = row.maxBucket === b;
                            if (v == null || t == null) {
                              return (
                                <td
                                  key={c.strike}
                                  title={`K ${fmtStrike(c.strike)} — outside the quoted strikes`}
                                  onMouseEnter={() =>
                                    setHover({ expiry: row.expiry, strike: c.strike })
                                  }
                                />
                              );
                            }
                            const iv = row.cells.get(b) ?? null;
                            const mark = isMin ? colors.positive : isMax ? colors.negative : null;
                            const isPicked =
                              picked?.expiry === row.expiry && pickedColumn?.strike === c.strike;
                            const cellStrike =
                              (isMin ? s.minimum?.strike : isMax ? s.maximum?.strike : null) ??
                              c.strike;
                            const cellSide = sideAt(side, cellStrike, spot);
                            const rings = [
                              isPicked ? `inset 0 0 0 2px ${colors.accent}` : null,
                              mark ? `inset 0 0 0 ${isPicked ? 4 : 2}px ${mark}` : null,
                            ].filter(Boolean);
                            const tooltip = `${shortExpiry(row.expiry)} · ${cellSide === "call" ? "CALL" : "PUT"} K ${fmtPriceStd(cellStrike)} (${vsF((cellStrike / spot - 1) * 100)}) · ${fmtCellFull(v, metric)}${metric !== "iv" && iv != null ? ` · IV ${iv.toFixed(1)}%` : ""}${isMin ? " · ▼ lowest IV of this expiry" : ""}${isMax ? " · ▲ highest quoted IV of this expiry" : ""}${onSelectCell ? " · click: both sides' quotes, and open in the chain below" : ""}`;
                            return (
                              <td
                                key={c.strike}
                                onMouseEnter={() =>
                                  setHover({ expiry: row.expiry, strike: c.strike })
                                }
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
                                    onClick={() => pickCell(row.expiry, cellStrike)}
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
                            <EndsLine
                              font={endsFont}
                              mark="▼"
                              color={colors.positive}
                              strike={s.minimum?.inRange ? fmtPriceStd(s.minimum.strike) : null}
                              iv={s.minimum?.inRange ? pct(s.minimum.ivPct) : lowText}
                            />
                            <EndsLine
                              font={endsFont}
                              mark="▲"
                              color={colors.negative}
                              strike={s.maximum ? fmtPriceStd(s.maximum.strike) : null}
                              iv={s.maximum ? pct(s.maximum.ivPct) : highText}
                            />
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
