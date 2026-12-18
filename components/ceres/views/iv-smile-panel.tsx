"use client";

import { useMemo, useState } from "react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { isEuropeanOptionSymbol, type useIvSmile } from "../hooks/useIvSmile";
import { smileFitMinimum } from "../lib/iv-minimum";
import {
  MONEYNESS_LABEL,
  type MoneynessZone,
  SIDE_COLOR,
  SMILE_TENOR_MONTHS,
  type SmileFitMode,
  type SmileSide,
  buildIvSmileOi,
  expiryDays,
  moneynessZ,
  moneynessZones,
  putZone,
  smilePlotRows,
  smileWingMetrics,
  zoneOfZ,
} from "../lib/iv-smile";
import { fmtPriceStd } from "../lib/number-format";
import { SD_COUNTS, SD_INSIDE, type SdCount, sdLevels } from "../lib/options-term";
import { SCROLLBAR_THIN_LIGHTER } from "../lib/style-constants";
import type { ListedStrike } from "../lib/surface-columns";
import type { ceresColors } from "../lib/theme-config";
import { SavedChainTag } from "./options/saved-chain-tag";
import { type SurfaceCellPick, SviSurfaceHeatmap } from "./options/svi-surface-heatmap";

export interface IvSmilePanelProps {
  model: ReturnType<typeof useIvSmile>;
  colors: typeof ceresColors.dark;
  compact?: boolean;
  /**
   * The underlying's live price (quote stream + poll). When given, the S line and the
   * moneyness bands follow it; the IV points stay where the chain put them (read at
   * the chain's own, older price).
   */
  liveSpot?: number | null;
  /**
   * OPT: a SMILE | SURFACE switch in the header. SURFACE = the fitted strike × expiry heatmap
   * (`options/svi-surface-heatmap.tsx`) in the same panel; a row click shows that expiry's smile.
   */
  withSurface?: boolean;
  /** The surface's re-fit interval (OPT passes it while the US session is open). */
  surfaceRefetchMs?: number | false;
  /** A surface cell clicked: OPT opens that expiry and strike in its CHAIN (the panel stays). */
  onSelectSurfaceCell?: (cell: SurfaceCellPick) => void;
  /**
   * ±1σ move to an expiry, percent of spot. OPT passes the term structure's, so the σ lines are
   * the header's ±1σ; without it (or for an expiry it lacks) the smile's own ATM IV is used.
   */
  movePctOf?: (expiry: string) => number | null;
  /** Strikes the expiries list — what the surface's columns are picked from. */
  surfaceStrikes?: ListedStrike[];
}

const LS_PANEL_VIEW = "bloomberg_opt_smile_view";

const TENOR_COLORS = [SIDE_COLOR.call, SIDE_COLOR.put, "#DC88EF", "#62D9A2", "#929BFF"];
const SELECT_CLASS =
  "px-0.5 py-0.5 focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#777]";
const SD_COLOR = TENOR_COLORS[4];
const tenorColor = (months: number[], index: number) =>
  TENOR_COLORS[
    months.length
      ? SMILE_TENOR_MONTHS.findIndex((m) => m === months[0])
      : index % TENOR_COLORS.length
  ] ?? TENOR_COLORS[0];

const WING_TITLE =
  "Observed, filtered quotes. 25Δ uses Black-76 forward delta on the model forward (IV CRR / B76) or zero-carry spot delta (IV YF), with linear interpolation between OTM strikes; no extrapolation. SKEW = C25Δ − P25Δ. CURV = (C25Δ + P25Δ)/2 − ATM IV. Values are IV percentage points; — means the required quotes are unavailable.";

const ZONES_TITLE =
  "Moneyness bands, call's view (a put reads the mirror: C ITM = P OTM). A strike is placed by z = ln(K/F) ÷ (ATM IV·√T) — how many one-standard-deviation moves to expiry it sits from the forward: |z| ≤ 0.25 ATM (call Δ ≈ 0.40–0.60), 0.25–1 ITM / OTM, beyond 1 DEEP (call Δ past ≈ 0.84 / 0.16). Scaled by the expiry's own ATM IV and days, so a weekly and a one-year smile read alike. MULTI: bands follow the first expiry.";

const SD_TITLE =
  "Expected move to expiry: S ± n × S·ATM IV·√(days/365) — the ±1σ of the header, drawn on the strikes. If the IV is right and returns are normal, about 68% of outcomes end inside ±1σ, 95% inside ±2σ, 99.7% inside ±3σ; real tails are fatter. The strike window widens when a line falls outside it. MULTI: lines follow the first expiry. A range the options price in, not a forecast.";

/** Band shading: ATM lit, DEEP darkest so the far wings read as such. */
const ZONE_FILL: Record<MoneynessZone, { fill: string; opacity: number }> = {
  deep_itm: { fill: "#ffffff", opacity: 0.05 },
  itm: { fill: "#ffffff", opacity: 0.018 },
  atm: { fill: "#FF9800", opacity: 0.08 },
  otm: { fill: "#ffffff", opacity: 0.018 },
  deep_otm: { fill: "#ffffff", opacity: 0.05 },
};

const IV_SOURCE_TITLE =
  "IV from each contract's bid/ask mid with the market's model. CRR (stocks, ETFs — American): Cox-Ross-Rubinstein tree with discrete dividends, the US short rate and a residual yield that puts call and put IV together at the money, as Cboe / OptionMetrics / ORATS quote them; contracts priced almost only by early exercise show no IV. B76 (index options — European): Black-76 on the forward read from put-call parity. Unquoted contracts are dropped; Raw SVI is weighted by each quote's bid→ask IV width. YF: Yahoo's own impliedVolatility (its price, rate and dividend choices are not published).";

export function IvSmilePanel({
  model,
  colors,
  compact = false,
  liveSpot,
  withSurface = false,
  surfaceRefetchMs = false,
  onSelectSurfaceCell,
  movePctOf,
  surfaceStrikes,
}: IvSmilePanelProps) {
  // SMILE | SURFACE, remembered per browser (OPT only — the compact MKT panel has no room).
  const [panelView, setPanelViewState] = useState<"smile" | "surface">(() => {
    if (typeof window === "undefined") return "smile";
    try {
      return localStorage.getItem(LS_PANEL_VIEW) === "surface" ? "surface" : "smile";
    } catch {
      return "smile";
    }
  });
  const setPanelView = (v: "smile" | "surface") => {
    setPanelViewState(v);
    try {
      localStorage.setItem(LS_PANEL_VIEW, v);
    } catch {
      /* ignore */
    }
  };
  const showSurface = withSurface && panelView === "surface";
  const {
    symbol,
    expiry,
    loading,
    error,
    noOptions,
    rangePercent,
    quotedOnly,
    ivSource,
    fitMode,
    compare,
    side,
  } = model;
  const fitted = fitMode === "raw_svi";
  const oiSlice = model.slices.find((slice) => slice.expiry === model.oiExpiry);
  const oi =
    model.showOi && oiSlice?.data ? buildIvSmileOi(oiSlice.data, oiSlice.rangePercent) : null;
  const oiVisible = model.showOi && !!oi?.available;
  const contracts = (value: number | null | undefined) =>
    value == null
      ? "—"
      : new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(
          value
        );
  const curves = model.slices.flatMap((slice, index) =>
    slice.samples.map((sample) => ({
      ...sample,
      id: `e${index}_${sample.name}`,
      label: `${compare ? `${slice.expiry} ` : ""}${sample.name.toUpperCase()}`,
      color: compare
        ? tenorColor(slice.months, index)
        : sample.name === "put"
          ? TENOR_COLORS[1]
          : TENOR_COLORS[0],
      fit: slice.fit?.series[sample.name],
    }))
  );
  const plotRows = useMemo(
    () => smilePlotRows(curves, fitted, oi?.points),
    [curves, fitted, oi?.points]
  );
  // Tight IV domain from the series actually drawn: "auto" pads to round ticks, which
  // flattens a 2–3pp smile into a straight line in a short panel.
  const ivDomain = useMemo(() => {
    const keys = curves.flatMap((curve) => {
      const fitOk = fitted && curve.fit?.status === "ok";
      return [
        ...(fitOk ? [`${curve.id}_fit`] : []),
        ...(!fitted || model.showPoints || !fitOk ? [`${curve.id}_observed`] : []),
      ];
    });
    let lo = Number.POSITIVE_INFINITY;
    let hi = Number.NEGATIVE_INFINITY;
    for (const row of plotRows)
      for (const key of keys) {
        const v = row[key];
        if (v != null && Number.isFinite(v)) {
          lo = Math.min(lo, v);
          hi = Math.max(hi, v);
        }
      }
    if (!Number.isFinite(lo)) return ["auto", "auto"] as const;
    const pad = Math.max(0.5, (hi - lo) * 0.08);
    return [Math.floor((lo - pad) * 2) / 2, Math.ceil((hi + pad) * 2) / 2] as const;
  }, [curves, plotRows, fitted, model.showPoints]);
  const wingMetrics = model.slices.map((slice) => ({
    expiry: slice.expiry,
    months: slice.months,
    values: smileWingMetrics(slice.prepared?.points ?? [], slice.reference, slice.timeYears),
  }));
  const formatPp = (value: number | null) =>
    value == null ? "—" : `${value >= 0 ? "+" : ""}${value.toFixed(2)}pp`;
  const distinctStrikes = new Set(curves.flatMap((c) => c.points.map((p) => p.strike))).size;
  const fontSize = compact ? 8 : 11;
  const muted = { color: "#a0a0a0" };
  const bright = { color: colors.text };
  const sdInk = { color: SD_COLOR, fontWeight: 700 };
  const control = { background: "transparent", color: "#f1f1f1", borderColor: "transparent" };
  const selectControl = { ...control, appearance: "none" as const, cursor: "pointer" as const };
  const expirations = model.expirations.filter((value) => expiryDays(value, model.today) >= 0);
  const firstData = model.slices.find((s) => s.data)?.data;
  const message = !symbol
    ? "Select a symbol on the MKT chart."
    : loading
      ? `Loading ${symbol} options…`
      : noOptions
        ? `Yahoo Finance has no options chain for ${symbol}.`
        : error && !firstData
          ? `Could not load ${symbol} IV. ${error.message}`
          : distinctStrikes < 3 && !oiVisible
            ? model.slices.some((s) => s.loading)
              ? "Loading selected expiries…"
              : "Insufficient IV points. Try another expiry, side or strike range."
            : null;
  const spot =
    firstData && Number.isFinite(firstData.spot) && firstData.spot > 0 ? firstData.spot : null;
  const firstSlice = model.slices.find((s) => s.data);
  const firstParity = firstSlice?.parity ?? null;
  const firstTree = firstSlice?.american ?? null;
  const treeError = model.slices.find((s) => s.americanError)?.americanError ?? null;
  const firstRate =
    firstParity?.source === "parity" && firstSlice && firstSlice.timeYears > 0
      ? -Math.log(firstParity.discount) / firstSlice.timeYears
      : null;
  // S line: the live price when the page has one, else the chain's.
  const lineSpot = liveSpot != null && Number.isFinite(liveSpot) && liveSpot > 0 ? liveSpot : spot;
  const spotIsLive = lineSpot != null && lineSpot !== spot;
  const spotVisible =
    lineSpot != null &&
    lineSpot >= (plotRows[0]?.strike ?? Number.POSITIVE_INFINITY) &&
    lineSpot <= (plotRows.at(-1)?.strike ?? Number.NEGATIVE_INFINITY);
  // Moneyness bands (ITM / ATM / OTM / DEEP), placed by the first expiry's forward,
  // ATM IV and time — z = ln(K/F)/(σ√T), see `moneynessZones`.
  const zoneIndex = model.slices.findIndex((s) => s.data);
  const zoneSlice = zoneIndex >= 0 ? model.slices[zoneIndex] : null;
  const zoneAtm = zoneIndex >= 0 ? (wingMetrics[zoneIndex]?.values.atm ?? null) : null;
  // The forward moves with the price: carry the chain's F to the live price (same rate,
  // dividends and time), so the ATM band stays centred where S now is.
  const zoneForward =
    (zoneSlice?.reference ?? 0) *
    (spotIsLive && lineSpot != null && spot != null && spot > 0 ? lineSpot / spot : 1);
  const zoneT = zoneSlice?.timeYears ?? 0;
  const zones =
    model.showZones && plotRows.length > 1
      ? moneynessZones(
          zoneForward,
          zoneAtm,
          zoneT,
          plotRows[0]?.strike ?? 0,
          plotRows.at(-1)?.strike ?? 0
        )
      : [];
  // ±1…±n σ to expiry on the strike axis (first expiry in MULTI, as the bands).
  const sdRow = sdLevels(
    lineSpot,
    (zoneSlice?.expiry ? movePctOf?.(zoneSlice.expiry) : null) ?? zoneSlice?.movePct,
    model.sdCount
  );
  const sdLines = sdRow.flatMap((l) => [
    ...(l.low != null ? [{ n: l.n, sign: "−", at: l.low }] : []),
    { n: l.n, sign: "+", at: l.high },
  ]);
  // Every chosen line stays on the axis, with room for its label, even past the last strike.
  const sdEdge = (side: "min" | "max", strike: number) => {
    const span = (plotRows.at(-1)?.strike ?? 0) - (plotRows[0]?.strike ?? 0);
    const pad = span * 0.03;
    return sdLines.reduce(
      (edge, l) => (side === "min" ? Math.min(edge, l.at - pad) : Math.max(edge, l.at + pad)),
      strike
    );
  };
  const drawnRange = zoneSlice?.rangePercent ?? rangePercent;
  // Which side(s) the band labels speak for: a call's ITM is a put's OTM.
  const zoneSides: ("call" | "put")[] =
    side === "call" ? ["call"] : side === "put" ? ["put"] : ["call", "put"];
  const zoneText = (callZone: MoneynessZone, short: boolean) =>
    zoneSides.map((s) => {
      const z = s === "put" ? putZone(callZone) : callZone;
      const label = short ? MONEYNESS_LABEL[z].replace("DEEP ", "D·") : MONEYNESS_LABEL[z];
      return {
        side: s,
        text: zoneSides.length > 1 ? `${s === "call" ? "C" : "P"} ${label}` : label,
      };
    });
  const zoneHint = (strike: number) => {
    const z = moneynessZ(strike, zoneForward, zoneAtm, zoneT);
    if (z == null) return "";
    const callZone = zones.length ? zoneOfZ(z) : null;
    if (!callZone) return "";
    return ` · ${zoneText(callZone, false)
      .map((t) => t.text)
      .join(" / ")} (${z >= 0 ? "+" : ""}${z.toFixed(2)}σ)`;
  };
  return (
    <div
      className="h-full flex flex-col overflow-y-auto overflow-x-hidden font-mono"
      style={{ fontSize, background: "#000", ...SCROLLBAR_THIN_LIGHTER }}
    >
      <div
        className="flex flex-wrap items-center gap-x-1.5 gap-y-1 px-2 py-1 shrink-0 border-b"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold" style={{ color: "#FF9800" }}>
          {symbol ?? "IV SMILE"}
        </span>
        {withSurface &&
          (["smile", "surface"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={panelView === v}
              title={
                v === "smile"
                  ? "IV smile of one expiry (or several, MULTI)"
                  : "Fitted vol surface: every expiry × strike, ▼ lowest and ▲ highest IV per expiry"
              }
              className="px-1 py-0.5 font-bold"
              style={{ ...control, color: panelView === v ? "#FF9800" : colors.textSecondary }}
              onClick={() => setPanelView(v)}
            >
              {v.toUpperCase()}
            </button>
          ))}
        {!showSurface && (
          <button
            type="button"
            aria-label="Compare IV smile expiries"
            aria-pressed={compare}
            title="Compare actual expiries nearest the selected calendar months"
            className="px-1.5 py-0.5 font-bold"
            style={control}
            onClick={() => model.setCompare(!compare)}
          >
            {compare ? "MULTI" : "1 EXP"}
          </button>
        )}
        {!showSurface && !compare && (
          <label className="flex items-center gap-1" style={muted}>
            EXP
            <select
              aria-label="IV smile expiry"
              className="min-w-0 px-0.5 py-0.5 focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#777]"
              style={selectControl}
              value={expiry ?? ""}
              disabled={!expirations.length}
              onChange={(e) => model.selectExpiry(e.target.value)}
            >
              {!expirations.length && <option value="">—</option>}
              {expirations.map((value) => (
                <option key={value} value={value}>
                  {value} · {expiryDays(value, model.today)}D
                </option>
              ))}
            </select>
          </label>
        )}
        <SavedChainTag origin={model.origin} />
        {!showSurface && (
          <button
            type="button"
            aria-label="Refresh IV smile"
            className="ml-auto hover:opacity-70 disabled:opacity-40"
            style={muted}
            disabled={!symbol || model.fetching}
            onClick={() => model.refresh()}
          >
            ↻
          </button>
        )}
      </div>
      {showSurface && symbol ? (
        <SviSurfaceHeatmap
          key={symbol}
          symbol={symbol}
          strikes={surfaceStrikes}
          movePctOf={(value) =>
            movePctOf?.(value) ?? model.slices.find((s) => s.expiry === value)?.movePct ?? null
          }
          chainOf={(value) => {
            const slice = model.slices.find((s) => s.expiry === value);
            return slice?.data
              ? { chain: slice.data, contracts: slice.american?.contracts ?? null }
              : null;
          }}
          spot={lineSpot ?? 0}
          colors={colors}
          autoLoad
          embedded
          refetchMs={surfaceRefetchMs}
          saved={model.savedMode}
          onSelectCell={onSelectSurfaceCell}
          selectedExpiry={compare ? null : expiry}
          onSelectExpiry={(value) => {
            model.selectExpiry(value);
            model.setCompare(false);
            setPanelView("smile");
          }}
        />
      ) : (
        <>
          {compare && (
            <div className="flex flex-wrap items-center gap-1 px-2 py-1 shrink-0" style={muted}>
              <span>NEAR</span>
              {SMILE_TENOR_MONTHS.map((month, index) => (
                <button
                  type="button"
                  key={month}
                  aria-label={`IV tenor ${month} months`}
                  aria-pressed={model.months.includes(month)}
                  className="px-1.5 py-0.5"
                  onClick={() => model.toggleMonth(month)}
                  style={{
                    ...control,
                    color: model.months.includes(month)
                      ? TENOR_COLORS[index]
                      : colors.textSecondary,
                  }}
                >
                  {month}M
                </button>
              ))}
            </div>
          )}
          <div
            className="flex flex-wrap items-center gap-x-1.5 gap-y-1 px-2 py-1 shrink-0"
            style={muted}
          >
            <label className="flex items-center gap-1">
              FIT
              <select
                aria-label="IV smile fit model"
                value={fitMode}
                onChange={(e) => model.setFitMode(e.target.value as SmileFitMode)}
                className={SELECT_CLASS}
                style={selectControl}
              >
                <option value="observed">OBSERVED</option>
                <option value="raw_svi">Raw SVI</option>
              </select>
            </label>
            <select
              aria-label="IV smile side"
              value={side}
              onChange={(e) => model.setSide(e.target.value as SmileSide)}
              title="OTM uses puts below spot and calls at/above spot; no ITM substitution."
              className={SELECT_CLASS}
              style={selectControl}
            >
              <option value="both">CALL + PUT</option>
              <option value="otm">OTM smile</option>
              <option value="call">Call</option>
              <option value="put">Put</option>
            </select>
            {fitted && (
              <button
                type="button"
                aria-label="Show observed IV points"
                aria-pressed={model.showPoints}
                className="px-1 py-0.5"
                style={control}
                onClick={() => model.setShowPoints(!model.showPoints)}
              >
                {model.showPoints ? "● POINTS" : "POINTS OFF"}
              </button>
            )}
            <select
              aria-label="IV smile strike range"
              value={rangePercent}
              onChange={(e) => model.setRangePercent(Number(e.target.value))}
              className={SELECT_CLASS}
              style={selectControl}
            >
              <option value={25}>K ±25%</option>
              <option value={50}>K ±50%</option>
              <option value={0}>ALL K</option>
            </select>
            {!compare && drawnRange !== rangePercent && (
              <span title="Widened so the strikes reach the last σ line">
                → {drawnRange === 0 ? "ALL" : `±${drawnRange}%`}
              </span>
            )}
            <select
              aria-label="Standard deviations drawn on the smile"
              value={model.sdCount}
              onChange={(e) => model.setSdCount(Number(e.target.value) as SdCount)}
              title={SD_TITLE}
              className={SELECT_CLASS}
              style={selectControl}
            >
              {SD_COUNTS.map((n) => (
                <option key={n} value={n}>
                  {n === 0 ? "SD OFF" : `±${n} SD`}
                </option>
              ))}
            </select>
            <button
              type="button"
              aria-label="IV source: own mid IV"
              aria-pressed={ivSource === "mid"}
              title={IV_SOURCE_TITLE}
              className="px-1 py-0.5"
              style={control}
              onClick={() => model.setIvSource(ivSource === "mid" ? "yahoo" : "mid")}
            >
              {ivSource === "yahoo"
                ? "IV YF"
                : isEuropeanOptionSymbol(symbol)
                  ? "IV B76"
                  : "IV CRR"}
            </button>
            {ivSource === "yahoo" && (
              <button
                type="button"
                aria-pressed={quotedOnly}
                title="Quoted: finite IV, positive bid and ask ≥ bid. All IV includes unquoted contracts."
                className="px-1 py-0.5"
                style={control}
                onClick={() => model.setQuotedOnly(!quotedOnly)}
              >
                {quotedOnly ? "QUOTED" : "ALL IV"}
              </button>
            )}
            <button
              type="button"
              aria-label="Show open interest"
              aria-pressed={model.showOi}
              title="Latest reported Call/Put open interest by strike. Independent of IV and quote filters."
              className="px-1 py-0.5"
              style={{ ...control, color: model.showOi ? "#FFB347" : colors.textSecondary }}
              onClick={() => model.setShowOi(!model.showOi)}
            >
              OI {model.showOi ? "ON" : "OFF"}
            </button>
            <button
              type="button"
              aria-label="Show moneyness bands"
              aria-pressed={model.showZones}
              title={ZONES_TITLE}
              className="px-1 py-0.5"
              style={{ ...control, color: model.showZones ? colors.text : colors.textSecondary }}
              onClick={() => model.setShowZones(!model.showZones)}
            >
              {model.showZones ? "ITM/OTM" : "ITM/OTM OFF"}
            </button>
          </div>
          {model.sdCount > 0 && zoneSlice && (
            <div
              className="px-2 pb-1 shrink-0 flex flex-wrap items-center gap-x-4 gap-y-0.5 tabular-nums"
              style={muted}
              title={SD_TITLE}
            >
              {compare && <span>{zoneSlice.expiry}</span>}
              {!sdRow.length && <span>±SD — no ATM IV or no time left for this expiry</span>}
              {sdRow.map((l) => (
                <span key={l.n} className="whitespace-nowrap">
                  <span style={sdInk}>±{l.n}σ</span> {fmtPriceStd(l.move)} ({l.movePct.toFixed(1)}%){" "}
                  <span style={bright}>
                    {l.low != null ? fmtPriceStd(l.low) : "0"} – {fmtPriceStd(l.high)}
                  </span>
                  {!compact && ` ~${SD_INSIDE[l.n]}`}
                </span>
              ))}
            </div>
          )}
          {model.showOi && (
            <div
              className="px-2 pb-1 shrink-0 flex flex-wrap items-center gap-x-2 gap-y-1"
              style={muted}
            >
              <span title="Stacked bars: contracts on the right axis; one expiry. OI does not imply buying/selling direction.">
                OI · {compare ? "" : (model.oiExpiry ?? "—")}
              </span>
              {compare && (
                <select
                  aria-label="Open interest expiry"
                  className={SELECT_CLASS}
                  style={selectControl}
                  value={model.oiExpiry ?? ""}
                  disabled={!model.slices.some((s) => s.expiry)}
                  onChange={(e) => model.selectOiExpiry(e.target.value)}
                >
                  {!model.slices.some((s) => s.expiry) && <option value="">—</option>}
                  {model.slices
                    .filter((s) => s.expiry)
                    .map((s) => (
                      <option key={s.expiry} value={s.expiry ?? ""}>
                        {s.expiry} · {s.months.join("/")}M ≈
                      </option>
                    ))}
                </select>
              )}
              {oiSlice?.loading || loading ? (
                <span>LOADING OI…</span>
              ) : oiSlice?.error ? (
                <span title={oiSlice.error.message}>OI LOAD ERROR</span>
              ) : !oi?.available ? (
                <span>OI UNAVAILABLE</span>
              ) : (
                <span
                  title={`Reported OI in selected K range only; includes contracts without usable IV/bid/ask. Call ${oi.callTotal?.toLocaleString() ?? "unavailable"}; Put ${oi.putTotal?.toLocaleString() ?? "unavailable"}.${oi.missing ? ` ${oi.missing} contracts have unknown OI; sums are partial.` : ""}`}
                >
                  <span style={{ color: TENOR_COLORS[0] }}>C {contracts(oi.callTotal)}</span>
                  {" · "}
                  <span style={{ color: TENOR_COLORS[1] }}>P {contracts(oi.putTotal)}</span>
                  {" · "}P/C {oi.putCallRatio?.toFixed(2) ?? "—"}
                  {oi.missing ? " · PARTIAL" : ""}
                  {" · K range"}
                </span>
              )}
              {oiVisible && distinctStrikes < 3 && <span>Insufficient IV · OI available</span>}
            </div>
          )}
          <div
            className="flex-1 px-1"
            style={{ minHeight: compact ? 150 : 280 }}
            role="img"
            aria-label={`IV smile for ${symbol ?? "selected symbol"}; ${compare ? "multiple expiries" : (expiry ?? "unavailable")}; ${fitted ? "Raw SVI fit" : "observed"}; K strike versus IV percent${oiVisible ? `; open interest contracts for ${model.oiExpiry} on right axis` : ""}`}
          >
            {message ? (
              <output
                className="h-full flex items-center justify-center text-center px-4"
                style={muted}
              >
                {message}
              </output>
            ) : (
              <ResponsiveContainer width="100%" height="100%" minHeight={50}>
                <ComposedChart
                  data={plotRows}
                  barSize={compact ? 3 : 5}
                  margin={{ top: 20, right: 15, bottom: 18, left: 0 }}
                >
                  <CartesianGrid stroke="#20252a" strokeDasharray="2 3" vertical={false} />
                  <XAxis
                    dataKey="strike"
                    type="number"
                    domain={
                      plotRows.length === 1 && plotRows[0].strike != null
                        ? [plotRows[0].strike - 1, plotRows[0].strike + 1]
                        : [(min: number) => sdEdge("min", min), (max: number) => sdEdge("max", max)]
                    }
                    tickCount={compact ? 4 : 7}
                    tick={{ fontSize, fill: colors.textSecondary }}
                    tickLine={false}
                    axisLine={{ stroke: colors.border }}
                    tickFormatter={(value: number) => Number(value.toFixed(2)).toLocaleString()}
                    label={{
                      value: "K (strike)",
                      position: "bottom",
                      offset: 0,
                      fill: colors.textSecondary,
                      fontSize,
                    }}
                  />
                  <YAxis
                    yAxisId="iv"
                    width={compact ? 36 : 48}
                    tick={{ fontSize, fill: colors.textSecondary }}
                    tickLine={false}
                    axisLine={false}
                    domain={[ivDomain[0], ivDomain[1]]}
                    tickCount={compact ? 4 : 6}
                    tickFormatter={(value: number) => `${Number(value.toFixed(1))}`}
                    label={{
                      value: "IV (%)",
                      position: "insideTopLeft",
                      dy: -19,
                      fill: colors.textSecondary,
                      fontSize,
                    }}
                  />
                  {oiVisible && (
                    <YAxis
                      yAxisId="oi"
                      orientation="right"
                      width={compact ? 36 : 52}
                      domain={[0, "auto"]}
                      allowDecimals={false}
                      tickCount={4}
                      tick={{ fontSize, fill: colors.textSecondary }}
                      tickLine={false}
                      axisLine={false}
                      tickFormatter={contracts}
                      label={{
                        value: "OI (ct)",
                        position: "insideTopRight",
                        dy: -19,
                        fill: colors.textSecondary,
                        fontSize,
                      }}
                    />
                  )}
                  {zones.map(({ zone, x1, x2 }) => (
                    <ReferenceArea
                      key={zone}
                      yAxisId="iv"
                      x1={x1}
                      x2={x2}
                      ifOverflow="hidden"
                      fill={ZONE_FILL[zone].fill}
                      fillOpacity={ZONE_FILL[zone].opacity}
                      stroke="none"
                      label={(props: {
                        viewBox?: { x: number; y: number; width: number; height: number };
                      }) => {
                        const vb = props.viewBox;
                        if (!vb || !(vb.width > 0)) return <g />;
                        const lineH = fontSize + 2;
                        const charW = fontSize * 0.62;
                        const longest = (t: { text: string }[]) =>
                          Math.max(...t.map((x) => x.text.length));
                        // ATM is ATM for both sides: one line.
                        const one = (t: ReturnType<typeof zoneText>) =>
                          zone === "atm" ? [{ side: "call" as const, text: "ATM" }] : t;
                        const full = one(zoneText(zone, false));
                        const short = one(zoneText(zone, true));
                        const bottom = vb.y + vb.height - 4;
                        const fill = (side: "call" | "put", n: number) =>
                          zone === "atm"
                            ? "#FF9800"
                            : n > 1
                              ? side === "call"
                                ? TENOR_COLORS[0]
                                : TENOR_COLORS[1]
                              : colors.textSecondary;
                        const flat =
                          longest(full) * charW + 4 <= vb.width
                            ? full
                            : longest(short) * charW + 2 <= vb.width
                              ? short
                              : null;
                        if (flat)
                          return (
                            <g pointerEvents="none">
                              {flat.map((l, i) => (
                                <text
                                  key={l.side}
                                  x={vb.x + vb.width / 2}
                                  y={bottom - (flat.length - 1 - i) * lineH}
                                  textAnchor="middle"
                                  fontSize={fontSize}
                                  fill={fill(l.side, flat.length)}
                                  fillOpacity={0.85}
                                >
                                  {l.text}
                                </text>
                              ))}
                            </g>
                          );
                        // A narrow band (a short expiry, a wide strike range): read bottom-up.
                        const tall = [full, short].find(
                          (t) => t.length * lineH <= vb.width && longest(t) * charW + 8 <= vb.height
                        );
                        if (!tall) return <g />;
                        return (
                          <g pointerEvents="none">
                            {tall.map((l, i) => {
                              const x = vb.x + vb.width / 2 + (i - (tall.length - 1) / 2) * lineH;
                              return (
                                <text
                                  key={l.side}
                                  x={x}
                                  y={bottom}
                                  transform={`rotate(-90 ${x} ${bottom})`}
                                  textAnchor="start"
                                  dominantBaseline="central"
                                  fontSize={fontSize}
                                  fill={fill(l.side, tall.length)}
                                  fillOpacity={0.85}
                                >
                                  {l.text}
                                </text>
                              );
                            })}
                          </g>
                        );
                      }}
                    />
                  ))}
                  {zones.slice(1).map(({ zone, x1 }) => (
                    <ReferenceLine
                      key={`edge_${zone}`}
                      yAxisId="iv"
                      x={x1}
                      stroke="#3a4048"
                      strokeDasharray="1 3"
                      ifOverflow="hidden"
                    />
                  ))}
                  {sdLines.map(({ n, sign, at }) => (
                    <ReferenceLine
                      key={`sd_${sign}${n}`}
                      yAxisId="iv"
                      x={at}
                      stroke={SD_COLOR}
                      strokeOpacity={1 - (n - 1) * 0.25}
                      strokeWidth={n === 1 ? 1.4 : 1}
                      strokeDasharray={n === 1 ? undefined : n === 2 ? "6 3" : "2 3"}
                      ifOverflow="hidden"
                      label={(props: { viewBox?: { x: number; y: number } }) =>
                        props.viewBox ? (
                          <text
                            x={props.viewBox.x}
                            y={props.viewBox.y - 5}
                            textAnchor="middle"
                            fontSize={fontSize}
                            fill={SD_COLOR}
                            pointerEvents="none"
                          >
                            {sign}
                            {n}σ{compact ? "" : ` ${fmtPriceStd(at)}`}
                          </text>
                        ) : (
                          <g />
                        )
                      }
                    />
                  ))}
                  {spotVisible && (
                    <ReferenceLine
                      yAxisId="iv"
                      x={lineSpot ?? undefined}
                      stroke={spotIsLive ? "#E0E0E0" : "#9BA8B3"}
                      strokeDasharray="3 3"
                      label={{
                        value: spotIsLive ? `S ${fmtPriceStd(lineSpot ?? 0)}` : "S",
                        position: "insideTopRight",
                        fill: colors.textSecondary,
                        fontSize,
                      }}
                    />
                  )}
                  <Tooltip
                    contentStyle={{
                      background: "#10151a",
                      borderColor: colors.border,
                      fontSize: 10,
                    }}
                    labelFormatter={(value) =>
                      `K = ${Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 })}${zoneHint(Number(value))}`
                    }
                    formatter={(value: number, name: string, item) => [
                      item.dataKey === "callOI" || item.dataKey === "putOI"
                        ? `${value.toLocaleString()} contracts`
                        : `${value.toFixed(2)}%`,
                      name,
                    ]}
                  />
                  {oiVisible &&
                    ["callOI", "putOI"].map((key, index) => (
                      <Bar
                        key={key}
                        yAxisId="oi"
                        dataKey={key}
                        name={`${index === 0 ? "Call" : "Put"} OI · ${model.oiExpiry}`}
                        stackId="oi"
                        fill={TENOR_COLORS[index]}
                        fillOpacity={0.35}
                        shape={(props: unknown) => {
                          const { x, y, width, height } = props as {
                            x: number;
                            y: number;
                            width: number;
                            height: number;
                          };
                          if (![x, y, width, height].every(Number.isFinite) || height <= 0)
                            return <g />;
                          // Dense SVI sample spacing must not shrink real OI bars below a pixel.
                          const visibleWidth = compact ? 3 : 5;
                          return (
                            <rect
                              x={x + width / 2 - visibleWidth / 2}
                              y={y}
                              width={visibleWidth}
                              height={height}
                              fill={TENOR_COLORS[index]}
                              fillOpacity={0.4}
                            />
                          );
                        }}
                        isAnimationActive={false}
                      />
                    ))}
                  {curves.map((curve) =>
                    fitted && curve.fit?.status === "ok" ? (
                      <Line
                        yAxisId="iv"
                        key={`${curve.id}_fit`}
                        name={`${curve.label} SVI`}
                        type="linear"
                        dataKey={`${curve.id}_fit`}
                        stroke={curve.color}
                        strokeWidth={1.8}
                        strokeDasharray={curve.name === "put" ? "4 3" : undefined}
                        dot={false}
                        activeDot={{ r: 3 }}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    ) : null
                  )}
                  {fitted &&
                    curves.map((curve) => {
                      // Bottom of each fitted smile (closed form, lib/iv-minimum.ts); only inside
                      // the quoted strikes — the curve is not drawn beyond them either.
                      const low = smileFitMinimum(curve.fit);
                      return low ? (
                        <ReferenceDot
                          key={`${curve.id}_min`}
                          yAxisId="iv"
                          x={low.strike}
                          y={low.ivPct}
                          r={compact ? 2.5 : 3.5}
                          fill={curve.color}
                          stroke="#000"
                          strokeWidth={1}
                          ifOverflow="hidden"
                          label={{
                            value: compact ? "▼" : `▼ ${low.ivPct.toFixed(1)}%`,
                            position: "bottom",
                            fill: curve.color,
                            fontSize,
                          }}
                        />
                      ) : null;
                    })}
                  {curves.map((curve) =>
                    !fitted || model.showPoints || curve.fit?.status !== "ok" ? (
                      <Line
                        yAxisId="iv"
                        key={`${curve.id}_observed`}
                        name={`${curve.label} observed`}
                        type="linear"
                        dataKey={`${curve.id}_observed`}
                        stroke={curve.color}
                        strokeOpacity={fitted ? 0 : 1}
                        strokeWidth={1}
                        strokeDasharray={curve.name === "put" ? "4 3" : undefined}
                        dot={{
                          r: compact ? 1.3 : 2,
                          fill: curve.color,
                          stroke: curve.color,
                          opacity: fitted ? 0.5 : 1,
                        }}
                        activeDot={{ r: 3, fill: curve.color }}
                        connectNulls
                        isAnimationActive={false}
                      />
                    ) : null
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            )}
          </div>
          <div
            className="shrink-0 max-h-28 overflow-y-auto border-t px-2 py-1 leading-4"
            style={{ ...muted, borderColor: colors.border }}
          >
            <div
              className="grid gap-x-2"
              style={{ gridTemplateColumns: "minmax(0,1fr) auto auto auto" }}
            >
              <span title={compare ? "Color = expiry; solid = Call, dashed = Put" : undefined}>
                {side === "both" ? "— CALL · ┄ PUT" : side.toUpperCase()}
              </span>
              <span
                className="text-right"
                title={
                  fitted
                    ? "Root mean square IV error in percentage points; fit minimizes robust total-variance residuals."
                    : "Observed points per side"
                }
              >
                {fitted ? "RMSE (pp)" : "N"}
              </span>
              <span className="text-right" title={WING_TITLE}>
                SKEW 25Δ
              </span>
              <span className="text-right" title={WING_TITLE}>
                CURV 25Δ
              </span>
              {model.slices.map((slice, index) => {
                const details = slice.samples
                  .map((s) => {
                    const fit = slice.fit?.series[s.name];
                    return fit?.status === "ok"
                      ? `${s.name.toUpperCase()} ${fit.rmseIvPct?.toFixed(2)}`
                      : `${s.name.toUpperCase()} N/A`;
                  })
                  .join(" · ");
                const status = !slice.expiry
                  ? "No expiry within ±45D"
                  : slice.loading
                    ? "LOADING…"
                    : slice.error
                      ? "CHAIN ERROR"
                      : fitted && slice.timeYears <= 0
                        ? "0DTE · OBSERVED ONLY"
                        : fitted && slice.data && !(slice.data.spot > 0)
                          ? "NO SPOT · OBSERVED ONLY"
                          : fitted && slice.fitLoading
                            ? "FITTING…"
                            : slice.fitError
                              ? "FIT ERROR"
                              : fitted && slice.fit
                                ? details
                                : slice.samples
                                    .map(
                                      (s) =>
                                        `${s.points.length}${s.name === "otm" ? " OTM" : s.name[0].toUpperCase()}`
                                    )
                                    .join(" / ");
                const explanation =
                  slice.error?.message ??
                  slice.fitError?.message ??
                  slice.samples
                    .map((s) => {
                      const fit = slice.fit?.series[s.name];
                      return `${s.name}: ${fit?.reason ?? `${fit?.usedPoints ?? s.points.length} points`}`;
                    })
                    .join("; ");
                const wing = wingMetrics[index]?.values;
                return (
                  <div key={slice.expiry ?? slice.months.join("-")} className="contents">
                    <span className="truncate" title={explanation}>
                      {compare && (
                        <span style={{ color: tenorColor(slice.months, index) }}>● </span>
                      )}
                      {slice.expiry ?? "—"}
                      {slice.days != null ? ` · ${slice.days}D` : ""}
                      {compare ? ` · ${slice.months.join("/")}M` : ""}
                    </span>
                    <span className="text-right" title={explanation}>
                      {loading ? "LOADING…" : status}
                    </span>
                    <strong className="text-right" style={{ color: colors.text }}>
                      {formatPp(wing?.skew ?? null)}
                    </strong>
                    <strong className="text-right" style={{ color: colors.text }}>
                      {formatPp(wing?.curvature ?? null)}
                    </strong>
                  </div>
                );
              })}
            </div>
          </div>
          {fitted && (
            <details
              className="shrink-0 px-2 py-1 border-t"
              style={{ ...muted, borderColor: colors.border }}
            >
              <summary className="cursor-pointer">SVI DETAILS · independent expiry fits</summary>
              <div className="max-h-24 overflow-y-auto leading-4">
                <div>
                  Robust total variance fit · k=ln(K/
                  {model.slices.some((s) => s.parity || s.american) ? "F" : "S"}) · ACT/365 days ·
                  no wing extrapolation
                  {curves.some((c) => c.fit?.weighted) ? " · residuals in bid/ask IV widths" : ""}.
                </div>
                <div>Positive variance constrained; not an arbitrage-free surface.</div>
                {curves.map((curve) => (
                  <div key={curve.id} style={{ color: curve.color }}>
                    {curve.label}:{" "}
                    {curve.fit?.parameters
                      ? Object.entries(curve.fit.parameters)
                          .map(([k, v]) => `${k}=${v.toPrecision(4)}`)
                          .join(" ")
                      : (curve.fit?.reason ?? "Fit pending/unavailable; observed points shown.")}
                    {(() => {
                      const low = smileFitMinimum(curve.fit);
                      return low
                        ? ` · ▼ LOWEST IV ${low.ivPct.toFixed(2)}% at K ${fmtPriceStd(low.strike)}`
                        : curve.fit?.status === "ok"
                          ? " · lowest IV outside the quoted strikes"
                          : "";
                    })()}
                  </div>
                ))}
                <div>
                  ▼ = bottom of the fitted curve, K = F·e^(m − ρσ/√(1−ρ²)) — where vol is set lowest
                  along this expiry, not a cheap option. All expiries: SURFACE (header).
                </div>
              </div>
            </details>
          )}
          <div
            className="px-2 py-1 shrink-0 border-t flex flex-wrap gap-x-2"
            style={{ ...muted, borderColor: colors.border }}
          >
            <span
              title={
                firstData?.freshness?.fetched_at
                  ? `Fetched ${firstData.freshness.fetched_at}; provider quote delay is approximate.`
                  : undefined
              }
            >
              YF ·{" "}
              {firstData?.freshness?.is_realtime
                ? "REALTIME"
                : firstData?.freshness?.delay_minutes
                  ? `~${firstData.freshness.delay_minutes}m DELAY`
                  : "DELAYED"}
            </span>
            {spot != null && (
              <span>S {spot.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span>
            )}
            {firstTree && (
              <span
                title={[
                  `CRR American, ${firstTree.steps} steps, control variate; ${firstTree.priced} contracts priced in ${firstTree.elapsedMs} ms.`,
                  `Rate ${(firstTree.rate.continuous * 100).toFixed(2)}% cont. (${firstTree.rate.source ?? "—"}${firstTree.rate.asOf ? `, ${firstTree.rate.asOf}` : ""}).`,
                  `Residual yield ${(firstTree.residualYield * 100).toFixed(2)}% from ${firstTree.residualPairs} near-ATM call/put pairs (borrow cost, dividend error, spot timing).`,
                  firstTree.dividends.length
                    ? `Dividends before expiry: ${firstTree.dividends.map((d) => `${d.date} ${d.amount}${d.estimated ? " est." : ""}`).join(", ")}.`
                    : "No dividend before expiry.",
                  `T ${(firstTree.timeYears * 365).toFixed(2)} days to 16:00 New York.`,
                  ...firstTree.notes,
                ].join(" ")}
              >
                CRR · F {fmtPriceStd(firstTree.forward)} · q{" "}
                {(firstTree.residualYield * 100).toFixed(2)}%
                {firstTree.dividends.length ? ` · DIV ${firstTree.dividends.length}` : ""}
              </span>
            )}
            {treeError && !firstTree && <span title={treeError.message}>CRR FAILED → B76</span>}
            {firstParity && (
              <span
                title={`${firstParity.source === "parity" ? `Put-call parity over ${firstParity.pairs} near-ATM call/put pairs: C − P = DF·(F − K). DF ${firstParity.discount.toFixed(4)} (implied rate ${firstRate == null ? "—" : `${(firstRate * 100).toFixed(2)}%`}).` : "Spot used as forward."}${firstParity.note ? ` ${firstParity.note}` : ""}`}
              >
                {firstParity.source === "parity"
                  ? `F ${fmtPriceStd(firstParity.forward)} · PARITY ${firstParity.pairs}`
                  : "F = S"}
              </span>
            )}
            {model.showOi && (
              <span title="Latest reported chain OI, generally updated after clearing. The fetch timestamp is not the OI observation date; no daily OI history is stored.">
                OI · latest reported
              </span>
            )}
          </div>
        </>
      )}
    </div>
  );
}
