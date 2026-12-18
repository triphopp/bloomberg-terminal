"use client";

import type { ThemeColors } from "../lib/theme-config";
import { type FootprintStreamState, streamNote } from "./footprint-feed";
import type { FootprintSource } from "./footprint-source";

/**
 * FP + DARK — the order-flow switches of a chart toolbar (MKT chart, chart
 * windows, the stock page). FP is offered for crypto (Binance) and US stocks /
 * ETFs (SIP prints via Alpaca); DARK only for US stocks / ETFs. Intraday only
 * for US: the prints are the regular session in whole minutes.
 */
export function OrderFlowToggles({
  colors,
  size = "sm",
  footprintSource,
  showFootprint,
  toggleFootprint,
  footprintLoading,
  footprintError,
  footprintStream,
  darkFlowEligible,
  showDarkFlow,
  toggleDarkFlow,
  darkFlowLoading,
  darkFlowError,
}: {
  colors: ThemeColors;
  size?: "sm" | "md";
  footprintSource: FootprintSource | null;
  showFootprint: boolean;
  toggleFootprint: () => void;
  footprintLoading: boolean;
  footprintError?: string | null;
  footprintStream?: FootprintStreamState | null;
  darkFlowEligible: boolean;
  showDarkFlow: boolean;
  toggleDarkFlow: () => void;
  darkFlowLoading: boolean;
  darkFlowError?: string | null;
}) {
  const cls =
    size === "md"
      ? "px-1.5 py-0.5 border font-mono text-[9px] transition-colors"
      : "text-[8px] px-1 py-0 font-bold border";
  const look = (on: boolean, tint: string) => ({
    borderColor: on ? tint : colors.border,
    color: on ? tint : colors.textSecondary,
    background: "transparent",
  });
  const fpTitle =
    footprintSource === "us"
      ? `Order Footprint — SIP prints via Alpaca (every venue, regular session; 15 min behind on the free plan). Side by the quote rule.${
          showFootprint ? `\n\n${streamNote(footprintStream)}` : ""
        }`
      : "Order Footprint (Binance)";
  return (
    <>
      {footprintSource && (
        <button
          type="button"
          className={cls}
          aria-pressed={showFootprint}
          title={showFootprint && footprintError ? `${fpTitle}\n\n${footprintError}` : fpTitle}
          style={look(showFootprint, colors.accentWarn)}
          onClick={toggleFootprint}
        >
          FP{showFootprint && footprintLoading ? "…" : showFootprint && footprintError ? " !" : ""}
          {showFootprint && footprintStream?.live ? " ●" : ""}
        </button>
      )}
      {darkFlowEligible && (
        <button
          type="button"
          className={cls}
          aria-pressed={showDarkFlow}
          title={`DARK — off-exchange levels (FINRA ADF/TRF), block prints and intermarket sweeps, last 5 sessions. Context, not a signal.${showDarkFlow && darkFlowError ? `\n\n${darkFlowError}` : ""}`}
          style={look(showDarkFlow, colors.accentBlue)}
          onClick={toggleDarkFlow}
        >
          DARK{showDarkFlow && darkFlowLoading ? "…" : showDarkFlow && darkFlowError ? " !" : ""}
        </button>
      )}
    </>
  );
}
