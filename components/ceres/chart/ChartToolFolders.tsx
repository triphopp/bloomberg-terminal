"use client";

/**
 * The chart tools of a toolbar, filed by what they read: VOLUME · OPTIONS ·
 * DRAW · ANALYSIS. Used by the MKT chart and by ChartPanel (split panes and
 * chart windows), so both always hold the same tools in the same place.
 * A new chart tool = a <ToolRow> in its folder here.
 */

import type React from "react";
import type { ThemeColors } from "../lib/theme-config";
import { OIProfileControls } from "./OIProfileControls";
import { OptionLevelsButton, type OptionLevelsState } from "./OptionLevels";
import { OrderFlowToggles } from "./OrderFlowToggles";
import { PriceRangeControls } from "./PriceRangeControls";
import { RegressionControls } from "./RegressionControls";
import { ToolFolder, ToolRow } from "./ToolFolder";
import { TrendLineControls } from "./TrendLineControls";

const VEVT_COLOR = "#26a69a"; // hex-ok: the tool's own colour on the chart, no theme slot
const PE_COLOR = "#ba68c8"; // hex-ok: the tool's own colour on the chart, no theme slot

/** A control's props without the colours, which the folders fill in. */
// biome-ignore lint/suspicious/noExplicitAny: the constraint React.ComponentProps itself uses
type Bare<C extends React.JSXElementConstructor<any>> = Omit<
  React.ComponentProps<C>,
  "border" | "muted" | "colors"
>;

function ToolToggle({
  on,
  tint,
  disabled = false,
  title,
  onClick,
  colors,
  children,
}: {
  on: boolean;
  tint: string;
  disabled?: boolean;
  title: string;
  onClick: () => void;
  colors: ThemeColors;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      className="px-1 py-0 text-[8px] font-bold disabled:cursor-not-allowed"
      aria-pressed={on}
      disabled={disabled}
      title={title}
      style={{ color: on ? tint : colors.textSecondary }}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

export interface ChartToolFoldersProps {
  colors: ThemeColors;
  symbol: string | null | undefined;
  volume: {
    /** False for a symbol that reports none — see the tooltip. */
    available: boolean;
    showProfile: boolean;
    toggleProfile: () => void;
    showEvents: boolean;
    toggleEvents: () => void;
  };
  flow: Bare<typeof OrderFlowToggles>;
  /** null = the chart draws lines of its own instead. */
  levels: OptionLevelsState | null;
  /** null = no listed options. */
  oi: Bare<typeof OIProfileControls> | null;
  regression: Bare<typeof RegressionControls>;
  trend: Bare<typeof TrendLineControls>;
  range: Bare<typeof PriceRangeControls>;
  /** null = no earnings to divide by (index, FX, crypto…). */
  valuation: { shown: boolean; loading: boolean; toggle: () => void } | null;
  /** MKT's COMPARE button; its editor is open = the folder steps aside. */
  compare?: { button: React.ReactNode; editorOpen: boolean };
}

export function ChartToolFolders({
  colors,
  symbol,
  volume,
  flow,
  levels,
  oi,
  regression,
  trend,
  range,
  valuation,
  compare,
}: ChartToolFoldersProps) {
  const look = { border: colors.border, muted: colors.textSecondary };
  const names = (...list: [boolean, string][]) => list.filter(([on]) => on).map(([, n]) => n);

  // One drawing tool is armed at a time (useChartIndicators).
  const armed = regression.armed
    ? { name: "REG", pending: regression.pending, onCancel: regression.onToggle }
    : trend.armed
      ? { name: "LINE", pending: trend.pending, onCancel: trend.onToggle }
      : range.armed
        ? { name: "RANGE", pending: range.pending, onCancel: range.onToggle }
        : null;

  return (
    <>
      <ToolFolder
        label="VOLUME"
        colors={colors}
        active={names(
          [volume.available && volume.showProfile, "VP"],
          [volume.available && volume.showEvents, "VEVT"],
          [flow.footprintSource != null && flow.showFootprint, "FP"],
          [flow.darkFlowEligible && flow.showDarkFlow, "DARK"]
        )}
      >
        <ToolRow name="Volume profile" off={!volume.available}>
          <ToolToggle
            on={volume.showProfile && volume.available}
            tint={colors.accent}
            disabled={!volume.available}
            colors={colors}
            // Several symbols report no volume: calculated indices (^VIX — a
            // formula over option prices), yields (^TNX), FX (=X). Cash indices
            // like ^GSPC do. Greyed with the reason, never removed: gone reads
            // as "the indicator vanished".
            title={
              volume.available
                ? "Volume Profile"
                : "Volume Profile — this symbol reports no volume (calculated indices like VIX, plus yields and FX, quote a level with nothing trading behind it)"
            }
            onClick={volume.toggleProfile}
          >
            VP
          </ToolToggle>
        </ToolRow>
        <ToolRow name="Volume events" off={!volume.available}>
          <ToolToggle
            on={volume.showEvents && volume.available}
            tint={VEVT_COLOR}
            disabled={!volume.available}
            colors={colors}
            title={
              volume.available
                ? "Volume Events — classify each bar's participation against its result (climax / absorption / vacuum / breakout / no-demand / dry-up) as chips on the bars plus a list below"
                : "Volume Events — this symbol reports no volume, so there is nothing to classify"
            }
            onClick={volume.toggleEvents}
          >
            VEVT
          </ToolToggle>
        </ToolRow>
        {flow.footprintSource && (
          <ToolRow name="Order footprint">
            <OrderFlowToggles {...flow} colors={colors} darkFlowEligible={false} />
          </ToolRow>
        )}
        {flow.darkFlowEligible && (
          <ToolRow name="Off-exchange prints">
            <OrderFlowToggles {...flow} colors={colors} footprintSource={null} />
          </ToolRow>
        )}
      </ToolFolder>

      {(levels || oi) && (
        <ToolFolder
          label="OPTIONS"
          colors={colors}
          active={names(
            [(levels?.shown && levels.levels.length > 0) ?? false, "K/BE"],
            [oi?.shown ?? false, "OI"]
          )}
        >
          {levels && (
            <ToolRow name="My strikes + breakeven" off={levels.levels.length === 0}>
              <OptionLevelsButton state={levels} symbol={symbol} {...look} bold />
            </ToolRow>
          )}
          {oi && (
            <ToolRow name="Open interest">
              <OIProfileControls {...oi} {...look} />
            </ToolRow>
          )}
        </ToolFolder>
      )}

      <ToolFolder
        label="DRAW"
        colors={colors}
        active={names(
          [regression.channels.length > 0, `REG ×${regression.channels.length}`],
          [trend.count > 0, `LINE ×${trend.count}`],
          [range.shown, "RANGE"]
        )}
        closeWhen={armed != null}
        busy={
          armed && {
            text: `${armed.name} ${armed.pending ? "2/2" : "1/2"}`,
            onCancel: armed.onCancel,
          }
        }
      >
        <ToolRow name="Regression channel">
          <RegressionControls {...regression} {...look} />
        </ToolRow>
        <ToolRow name="Trend line">
          <TrendLineControls {...trend} {...look} />
        </ToolRow>
        <ToolRow name="Price range">
          <PriceRangeControls {...range} {...look} />
        </ToolRow>
      </ToolFolder>

      {(compare || valuation) && (
        <ToolFolder
          label="ANALYSIS"
          colors={colors}
          active={names([valuation?.shown ?? false, "P/E"])}
          closeWhen={compare?.editorOpen}
        >
          {compare && <ToolRow name="Compare symbols">{compare.button}</ToolRow>}
          {valuation && (
            <ToolRow name="Valuation history">
              <ToolToggle
                on={valuation.shown}
                tint={PE_COLOR}
                colors={colors}
                title="Toggle Trailing P/E history pane"
                onClick={valuation.toggle}
              >
                P/E{valuation.shown && valuation.loading ? "…" : ""}
              </ToolToggle>
            </ToolRow>
          )}
        </ToolFolder>
      )}
    </>
  );
}
