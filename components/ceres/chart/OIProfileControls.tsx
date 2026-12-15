"use client";

/**
 * OI button of the chart toolbar + the expiry window (7D / 30D / 60D) while it is on.
 * The strip itself is chart/oi-profile-overlay.ts; state in useChartIndicators.
 */

import { OI_MAX_DTE_CHOICES, type OiMaxDte } from "./oi-profile-overlay";

const OI_COLOR = "#ffb74d";

interface Props {
  shown: boolean;
  maxDte: OiMaxDte;
  onToggle: () => void;
  onMaxDte: (d: OiMaxDte) => void;
  border: string;
  muted: string;
}

export function OIProfileControls({ shown, maxDte, onToggle, onMaxDte, border, muted }: Props) {
  return (
    <span className="inline-flex items-center gap-px">
      <button
        type="button"
        className="text-[8px] px-1 py-0 font-bold border"
        aria-pressed={shown}
        title="Open Interest by strike — calls + puts outstanding at each strike, from the last US session's snapshot (Yahoo shows OI only in US hours). A count of contracts: it does not say who is long or short."
        style={{
          borderColor: shown ? OI_COLOR : border,
          color: shown ? OI_COLOR : muted,
          background: shown ? `${OI_COLOR}15` : "transparent",
        }}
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
            title={`OI of expiries within ${d} days of the snapshot's session`}
            style={{
              borderColor: maxDte === d ? OI_COLOR : border,
              color: maxDte === d ? OI_COLOR : muted,
              background: maxDte === d ? `${OI_COLOR}15` : "transparent",
            }}
            onClick={() => onMaxDte(d)}
          >
            {d}D
          </button>
        ))}
    </span>
  );
}
