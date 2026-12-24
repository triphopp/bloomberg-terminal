"use client";

/**
 * VP button of the chart toolbar + while it is on: what the rows are coloured by
 * (VOL · Δ · B/S · OFF), nPOC and HVN. Used by the MKT chart, the split panes, the chart
 * windows and the stock page, so all of them hold the same options.
 *
 * Δ, B/S and OFF need prints (SIP): on an estimate they are disabled with the reason —
 * a buy / sell split guessed from bars was no better than a coin (chart/vp-profile.ts).
 */

import { useAtom } from "jotai";

import { chartVPConfigAtom } from "../atoms";
import type { ThemeColors } from "../lib/theme-config";
import { vpMode } from "./indicators/volume-profile";
import type { VPMode } from "./vp-profile";
import type { VPStatus } from "./vp-status";

const STRIP_NOTE =
  "Older sessions on screen have no prints: the strip beside the price scale then counts only the ones that do and says how many (VRVP 5D).";

const MODES: { mode: VPMode; label: string; tip: string }[] = [
  { mode: "volume", label: "VOL", tip: "Volume at each price, value area and point of control" },
  {
    mode: "delta",
    label: "Δ",
    tip: "Length = volume, colour = who won the price: green buyers, red sellers, stronger = more one-sided. Side of each print by the quote rule. Context, not a signal.",
  },
  {
    mode: "sides",
    label: "B/S",
    tip: "Each row cut by side: green = bought at the ask, red = sold at the bid, grey = no side (auctions). Volume that traded, not orders waiting. Side of each print by the quote rule. Context, not a signal.",
  },
  {
    mode: "off",
    label: "OFF",
    tip: "Solid part = traded off-exchange (FINRA ADF/TRF: dark pools, internalised retail, single dealers). Context, not a signal.",
  },
];

interface Props {
  colors: ThemeColors;
  /** False for a symbol that reports no volume. */
  available: boolean;
  shown: boolean;
  onToggle: () => void;
  status: VPStatus;
  size?: "sm" | "md";
}

export function VPControls({ colors, available, shown, onToggle, status, size = "sm" }: Props) {
  const [config, setConfig] = useAtom(chartVPConfigAtom);
  const mode = vpMode(config);
  const on = shown && available;
  const cls = `${size === "md" ? "px-1.5 py-0.5 font-mono text-[9px]" : "px-1 py-0 text-[8px] font-bold"} disabled:cursor-not-allowed disabled:opacity-40`;
  const look = (lit: boolean) => ({ color: lit ? colors.accent : colors.textSecondary });
  return (
    <span className="inline-flex items-center gap-px">
      <button
        type="button"
        className={cls}
        aria-pressed={on}
        disabled={!available}
        // Several symbols report no volume: calculated indices (^VIX — a formula over
        // option prices), yields (^TNX), FX (=X). Greyed with the reason, never removed:
        // gone reads as "the indicator vanished".
        title={
          available
            ? `Volume Profile — volume by price per session, and of the bars on screen beside the price scale.${on ? `\n\n${status.note}` : ""}`
            : "Volume Profile — this symbol reports no volume (calculated indices like VIX, plus yields and FX, quote a level with nothing trading behind it)"
        }
        style={look(on)}
        onClick={onToggle}
      >
        VP{on && status.loading ? "…" : ""}
      </button>
      {on &&
        MODES.map((m) => {
          const needsPrints = m.mode !== "volume" && !status.sip;
          // What is drawn: an estimate is plain volume whatever is chosen.
          const lit = status.sip ? mode === m.mode : m.mode === "volume";
          return (
            <button
              key={m.mode}
              type="button"
              className={cls}
              aria-pressed={lit}
              disabled={needsPrints}
              title={
                needsPrints
                  ? `${m.tip}\n\nNeeds prints. ${status.note}`
                  : m.mode === "volume"
                    ? m.tip
                    : `${m.tip}\n\n${STRIP_NOTE}`
              }
              style={look(lit)}
              onClick={() => setConfig({ ...config, mode: m.mode })}
            >
              {m.label}
            </button>
          );
        })}
      {on &&
        (
          [
            ["showNakedPoc", "nPOC", "Extend the POCs no later session has traded through"],
            ["showHvnLvn", "HVN", "Mark high / low volume nodes on the strip"],
          ] as const
        ).map(([field, label, tip]) => (
          <button
            key={field}
            type="button"
            className={cls}
            aria-pressed={config[field]}
            title={tip}
            style={look(config[field])}
            onClick={() => setConfig({ ...config, [field]: !config[field] })}
          >
            {label}
          </button>
        ))}
    </span>
  );
}
