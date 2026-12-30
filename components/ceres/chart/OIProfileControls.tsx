"use client";

/**
 * OI button of the chart toolbar + while it is on: the expiry window
 * (7D / 30D / 60D / 180D / ALL), LINES (MAX / C / P across the price pane), SD
 * (±1 / ±2 / ±3 standard deviations around the live price to the window's last
 * expiry — chart/oi-sd-overlay.ts) and SLIM (the first 64 px stacked strip instead
 * of the wide butterfly — same data).
 * The strip itself is chart/oi-profile-overlay.ts; state in useChartIndicators.
 */

import { useAtom } from "jotai";

import { chartOILinesAtom, chartOISdAtom, chartOIStyleAtom } from "../atoms";
import { SD_COUNTS } from "../lib/options-term";
import { OI_ALL_DTE, OI_MAX_DTE_CHOICES, type OiMaxDte, oiWindowLabel } from "./oi-profile-overlay";

const OI_COLOR = "#ffb74d"; // hex-ok: toolbar button colour, no theme slot (as K/BE beside it)

interface Props {
  shown: boolean;
  maxDte: OiMaxDte;
  onToggle: () => void;
  onMaxDte: (d: OiMaxDte) => void;
  border: string;
  muted: string;
}

export function OIProfileControls({ shown, maxDte, onToggle, onMaxDte, border, muted }: Props) {
  const [lines, setLines] = useAtom(chartOILinesAtom);
  const [style, setStyle] = useAtom(chartOIStyleAtom);
  const [sd, setSd] = useAtom(chartOISdAtom);
  const chip = (on: boolean) => ({
    borderColor: on ? OI_COLOR : border,
    color: on ? OI_COLOR : muted,
    background: on ? `${OI_COLOR}15` : "transparent",
  });
  return (
    <span className="inline-flex items-center gap-px">
      <button
        type="button"
        className="text-[8px] px-1 py-0 font-bold border"
        aria-pressed={shown}
        title="Open Interest by strike — calls (left) and puts (right) outstanding at each strike, from the last US session's snapshot (Yahoo shows OI only in US hours). A count of contracts: it does not say who is long or short."
        style={chip(shown)}
        onClick={onToggle}
      >
        OI
      </button>
      {shown &&
        OI_MAX_DTE_CHOICES.map((d) => (
          <button
            key={d}
            type="button"
            className="text-[7px] px-0.5 py-0 font-bold border"
            aria-pressed={maxDte === d}
            title={
              d >= OI_ALL_DTE
                ? "OI of every listed expiry (Yahoo lists ~2 years); past 60 days drawn pale"
                : `OI of expiries within ${d} days of the snapshot's session${d > 60 ? "; past 60 days drawn pale" : ""}`
            }
            style={chip(maxDte === d)}
            onClick={() => onMaxDte(d)}
          >
            {oiWindowLabel(d)}
          </button>
        ))}
      {shown && (
        <button
          type="button"
          className="text-[7px] px-0.5 py-0 font-bold border"
          aria-pressed={lines}
          title="Run the MAX / C / P strikes as lines across the price pane (and through the VP strip). Solid = high open interest: the MAX strike, or one with at least two thirds of its contracts. Dashed = the most calls or puts, but a smaller pile."
          style={chip(lines)}
          onClick={() => setLines((v) => !v)}
        >
          LINES
        </button>
      )}
      {shown && (
        <button
          type="button"
          className="text-[7px] px-0.5 py-0 font-bold border"
          aria-pressed={sd > 0}
          title="±SD around the live price to the window's last expiry: price × ATM IV × √(days/365), the same ±1σ as OPT. Click: ±1σ → ±2σ → ±3σ → off. If the IV is right and returns are normal, ~68% of outcomes end inside ±1σ, 95% inside ±2σ, 99.7% inside ±3σ; real tails are fatter. IV is kept for expiries within 60 days, so 180D / ALL use the last one inside that — the line names its date. What the options price in, not a forecast."
          style={chip(sd > 0)}
          onClick={() => setSd((v) => SD_COUNTS[(v + 1) % SD_COUNTS.length])}
        >
          {sd > 0 ? `±${sd}σ` : "SD"}
        </button>
      )}
      {shown && (
        <button
          type="button"
          className="text-[7px] px-0.5 py-0 font-bold border"
          aria-pressed={style === "slim"}
          title="SLIM: the narrow 64 px strip — calls + puts stacked in one bar, MAX line, C / P ticks. Off: the wide butterfly with counts and strike tags. Same data."
          style={chip(style === "slim")}
          onClick={() => setStyle((v) => (v === "slim" ? "wide" : "slim"))}
        >
          SLIM
        </button>
      )}
    </span>
  );
}
