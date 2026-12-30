"use client";

/**
 * Chart → GLD OI: on GC=F, the strikes where GLD's open interest is piled, as
 * price lines (Yahoo lists no options on futures). Words and rules in
 * `lib/proxy-levels.ts` (pure, tested); the numbers are the backend's. Lines go
 * through `<ModularChart priceLines>`, applied in place: neither the toggle nor a
 * live tick rebuilds the chart (`rebuild-guard.ts`).
 */

import { useQuery } from "@tanstack/react-query";
import { useAtom } from "jotai";
import { LineStyle } from "lightweight-charts";
import { useMemo } from "react";
import { chartShowProxyLevelsAtom } from "../atoms";
import { apiGet, errorText, shouldRetry } from "../lib/api";
import { proxyFor } from "../lib/index-proxy";
import {
  type ProxyLevelsOut,
  hasProxyLevels,
  proxyLevelsTitle,
  proxyLines,
} from "../lib/proxy-levels";
import type { ChartPriceLine } from "./ModularChart";

// One colour for every level: a colour per side would read as a direction.
// Tailwind's violet-400, which the button uses.
const PROXY_LEVEL_COLOR = "#a78bfa"; // hex-ok: chart series colour, no theme slot

export interface ProxyLevelsState {
  /** False for every symbol but the futures with a fund that holds the same thing. */
  eligible: boolean;
  /** The fund, e.g. `GLD`. */
  proxy: string;
  shown: boolean;
  toggle: () => void;
  title: string;
  lines: ChartPriceLine[];
}

const NO_LINES: ChartPriceLine[] = [];

/** `spot` = the live price the distances are measured from. */
export function useProxyLevels(
  symbol: string | null | undefined,
  spot: number | null | undefined
): ProxyLevelsState {
  const [shown, setShown] = useAtom(chartShowProxyLevelsAtom);
  const eligible = hasProxyLevels(symbol);
  const { data, error } = useQuery<ProxyLevelsOut>({
    queryKey: ["proxy-levels", symbol],
    queryFn: ({ signal }) =>
      apiGet<ProxyLevelsOut>(
        `/api/options/proxy-levels?symbol=${encodeURIComponent(symbol ?? "")}`,
        signal
      ),
    enabled: eligible && shown,
    retry: shouldRetry(2),
    staleTime: 5 * 60_000,
    refetchInterval: 15 * 60_000,
  });
  const px = spot != null && Number.isFinite(spot) && spot > 0 ? spot : null;
  const lines = useMemo<ChartPriceLine[]>(() => {
    if (!eligible || !shown) return NO_LINES;
    const drawn = proxyLines(data, px);
    if (!drawn.length) return NO_LINES;
    return drawn.map((l) => ({
      price: l.price,
      color: PROXY_LEVEL_COLOR,
      title: l.title,
      lineStyle: l.zeroGamma
        ? LineStyle.SparseDotted
        : l.wall
          ? LineStyle.Dashed
          : LineStyle.Dotted,
      keepInView: l.keepInView,
    }));
  }, [eligible, shown, data, px]);
  const proxy = (symbol && proxyFor(symbol)) || "";
  const title = !shown
    ? `${proxy} OI: show the strikes of ${proxy} options with the most open interest on this chart`
    : data
      ? proxyLevelsTitle(data, px)
      : `${proxy} OI: ${errorText(error) ?? "loading…"}`;
  return { eligible, proxy, shown, toggle: () => setShown((v) => !v), title, lines };
}

/** Two sets of lines as one, the same array while neither changes. */
export function useJoinedLines(a: ChartPriceLine[], b: ChartPriceLine[]): ChartPriceLine[] {
  return useMemo(() => (!b.length ? a : !a.length ? b : [...a, ...b]), [a, b]);
}

export function ProxyLevelsButton({ state }: { state: ProxyLevelsState }) {
  return (
    <button
      type="button"
      aria-pressed={state.shown}
      title={state.title}
      onClick={state.toggle}
      className={`px-1 py-0 text-[8px] font-bold ${state.shown ? "text-violet-400" : "text-bb-text-sec"}`}
    >
      {state.proxy} OI
    </button>
  );
}
