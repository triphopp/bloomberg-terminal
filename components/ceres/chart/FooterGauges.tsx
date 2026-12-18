"use client";

/**
 * FooterGauges — Fear & Greed · VIX · MOVE: label, value, then ▲/▼ and the %
 * change from the previous close. Lives in the app header on MKT (`inline`,
 * 2026-12-08) — in the chart footer it was squeezed out of sight once the chart
 * area split into several charts.
 *
 * Colour follows what the move means for risk, not its sign: a rising VIX or
 * MOVE is stress (red), a rising Fear & Greed is appetite (green). The arrow
 * always gives the direction.
 *
 * VIX / MOVE read the ["volatility"] query the MARKET MONITOR board already owns
 * (same key, so no extra request and the live stream's patches land here too).
 */

import { useQuery } from "@tanstack/react-query";
import { useSetAtom } from "jotai";
import { memo } from "react";
import { currentViewAtom, marketSearchSymbolAtom, stockSearchSymbolAtom } from "../atoms";
import { apiGet } from "../lib/api";
import type { MarketItem } from "../types";

interface GaugeColors {
  text: string;
  textSecondary: string;
  positive: string;
  negative: string;
}

interface FearGreedNow {
  value?: number;
  label?: string;
  previous_close?: number | null;
  source?: string;
}

/** Same bands as backend/routers/fear_greed.py `_zone_from_value`. */
function zoneLabel(v: number): string {
  if (v < 25) return "EXTREME FEAR";
  if (v < 45) return "FEAR";
  if (v < 55) return "NEUTRAL";
  if (v < 75) return "GREED";
  return "EXTREME GREED";
}

function pctChange(now: number, prev: number | null | undefined): number | null {
  if (prev == null || !Number.isFinite(prev) || prev === 0) return null;
  return ((now - prev) / Math.abs(prev)) * 100;
}

function Gauge({
  label,
  value,
  pct,
  riskUp,
  title,
  colors,
  onOpen,
}: {
  label: string;
  value: number | null;
  pct: number | null;
  /** True when a rise is bad news (VIX, MOVE) — flips the colour, not the arrow. */
  riskUp: boolean;
  title?: string;
  colors: GaugeColors;
  /** Click opens this gauge's own chart. */
  onOpen?: () => void;
}) {
  const up = pct != null && pct >= 0;
  const good = riskUp ? !up : up;
  const body =
    value == null || !Number.isFinite(value) ? (
      <>
        {label}:<span style={{ color: colors.text }}>—</span>
      </>
    ) : (
      <>
        {label}:<span style={{ color: colors.text }}>{value.toFixed(2)}</span>
        {pct != null && (
          <span style={{ color: good ? colors.positive : colors.negative }}>
            {" "}
            {up ? "▲" : "▼"}
            {Math.abs(pct).toFixed(2)}%
          </span>
        )}
      </>
    );
  if (!onOpen) return <span title={title}>{body}</span>;
  return (
    <button
      type="button"
      onClick={onOpen}
      className="cursor-pointer hover:underline"
      style={{ color: "inherit", font: "inherit" }}
      title={title ? `${title} · click to open its chart` : "Click to open its chart"}
    >
      {body}
    </button>
  );
}

function FooterGaugesImpl({ colors, inline = false }: { colors: GaugeColors; inline?: boolean }) {
  const { data: vol } = useQuery<{ items?: MarketItem[] }>({
    queryKey: ["volatility"],
    queryFn: () => apiGet("/api/volatility"),
    staleTime: 55_000,
  });
  const { data: fg } = useQuery<FearGreedNow>({
    queryKey: ["fear-greed-current"],
    queryFn: () => apiGet("/api/fear-greed"),
    staleTime: 4 * 60_000,
    refetchInterval: 5 * 60_000,
  });

  const items = vol?.items ?? [];
  const vix = items.find((i) => i.symbol === "^VIX");
  const move = items.find((i) => i.symbol === "^MOVE");
  const fgValue = typeof fg?.value === "number" ? fg.value : null;

  // VIX / MOVE → the MKT chart (marketSearchSymbolAtom, as PORT does); F&G has
  // no price series the chart can draw, so it opens its own page — the one
  // global search's FEAR-GREED opens (composite + its components).
  const setChartSymbol = useSetAtom(marketSearchSymbolAtom);
  const setStockSymbol = useSetAtom(stockSearchSymbolAtom);
  const setView = useSetAtom(currentViewAtom);
  const openChart = (sym: string) => {
    setChartSymbol(sym);
    // biome-ignore lint/suspicious/noExplicitAny: "market" is a valid view atom value
    setView("market" as any);
  };
  const openFearGreed = () => {
    setStockSymbol("FEAR-GREED");
    // biome-ignore lint/suspicious/noExplicitAny: "stock" is a valid view atom value
    setView("stock" as any);
  };

  return (
    <div
      // inline: the app header, left of the status controls (MKT) — fixed width, never squeezed
      // by a split chart. Otherwise one line high and wrapping: a gauge that does
      // not fit drops to a second line the box clips, so whole gauges only.
      className={
        inline
          ? "shrink-0 flex items-center gap-x-3 px-2 text-[9px] font-mono whitespace-nowrap"
          : "flex-1 min-w-0 h-[14px] flex flex-wrap content-start justify-center gap-x-3 whitespace-nowrap overflow-hidden"
      }
      style={{ color: colors.textSecondary }}
    >
      <Gauge
        label="F&G"
        value={fgValue}
        pct={fgValue != null ? pctChange(fgValue, fg?.previous_close) : null}
        riskUp={false}
        title={
          fgValue != null
            ? `Fear & Greed ${zoneLabel(fgValue)} · prev close ${fg?.previous_close?.toFixed(1) ?? "—"} · ${fg?.source ?? ""}`
            : "Fear & Greed"
        }
        colors={colors}
        onOpen={openFearGreed}
      />
      <Gauge
        label="VIX"
        value={vix?.value ?? null}
        pct={vix?.pctChange ?? null}
        riskUp
        title="CBOE VIX · % vs previous close"
        colors={colors}
        onOpen={() => openChart("^VIX")}
      />
      <Gauge
        label="MOVE"
        value={move?.value ?? null}
        pct={move?.pctChange ?? null}
        riskUp
        title="ICE BofA MOVE (bond volatility) · % vs previous close"
        colors={colors}
        onOpen={() => openChart("^MOVE")}
      />
    </div>
  );
}

export const FooterGauges = memo(FooterGaugesImpl);
