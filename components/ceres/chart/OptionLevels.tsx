"use client";

/**
 * Chart → K/BE — the strikes and expiry breakevens of the options held on the
 * chart's symbol as price lines, each titled with how far the price is from it.
 * Logic in `lib/option-levels.ts` (pure, tested). The lines go through
 * `<ModularChart priceLines>`, applied in place: toggling or a live tick never
 * rebuilds the chart (`rebuild-guard.ts`).
 *
 * Reads the personal book's open lots (`/api/options/positions/list`, no
 * `account_id` = accounts with no fund — `account_scope.py`).
 */

import { useQuery } from "@tanstack/react-query";
import { useAtom } from "jotai";
import { LineStyle } from "lightweight-charts";
import { useMemo } from "react";
import { chartShowOptionLevelsAtom } from "../atoms";
import { apiGet, shouldRetry } from "../lib/api";
import { fmtPriceStd } from "../lib/number-format";
import {
  type OpenOptionLot,
  type OptionLevel,
  buildOptionLevels,
  fmtDistance,
} from "../lib/option-levels";
import type { ChartPriceLine } from "./ModularChart";

// Price-line series colours: the theme has no slot for a chart series, and K vs BE
// must stay told apart from the candles in both themes.
export const OPTION_STRIKE_COLOR = "#38bdf8"; // hex-ok: chart series colour, no theme slot
export const OPTION_BE_COLOR = "#f59e0b"; // hex-ok: chart series colour, no theme slot

/** Today on the US exchange calendar — an option still trades on its expiry day. */
function usToday(): string {
  try {
    return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

export function useOpenOptionLots() {
  return useQuery<OpenOptionLot[]>({
    queryKey: ["option-open-lots", "personal"],
    queryFn: async ({ signal }) => {
      const d = await apiGet<unknown>("/api/options/positions/list", signal);
      return Array.isArray(d) ? (d as OpenOptionLot[]) : [];
    },
    retry: shouldRetry(2),
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  });
}

export interface OptionLevelsState {
  shown: boolean;
  toggle: () => void;
  levels: OptionLevel[];
  lines: ChartPriceLine[];
}

const NO_LINES: ChartPriceLine[] = [];

/** `spot` = the live price the distances are measured from. */
export function useOptionLevels(
  symbol: string | null | undefined,
  spot: number | null | undefined
): OptionLevelsState {
  const [shown, setShown] = useAtom(chartShowOptionLevelsAtom);
  const { data: lots } = useOpenOptionLots();
  const px = spot != null && Number.isFinite(spot) && spot > 0 ? spot : null;
  const levels = useMemo(
    () => (symbol && lots?.length ? buildOptionLevels(lots, symbol, px, usToday()) : []),
    [lots, symbol, px]
  );
  const lines = useMemo<ChartPriceLine[]>(
    () =>
      shown && levels.length
        ? levels.map((l) => ({
            price: l.price,
            color: l.kind === "strike" ? OPTION_STRIKE_COLOR : OPTION_BE_COLOR,
            title: [l.label, fmtDistance(l.distancePct)].filter(Boolean).join(" · "),
            lineStyle: l.kind === "strike" ? LineStyle.Dotted : LineStyle.Dashed,
          }))
        : NO_LINES,
    [shown, levels]
  );
  return { shown, toggle: () => setShown((v) => !v), levels, lines };
}

/** The toolbar button (sits before VP). Greyed when nothing is held on the symbol. */
export function OptionLevelsButton({
  state,
  symbol,
  border,
  muted,
  bold = false,
}: {
  state: OptionLevelsState;
  symbol: string | null | undefined;
  border: string;
  muted: string;
  bold?: boolean;
}) {
  const has = state.levels.length > 0;
  const on = state.shown && has;
  const title = has
    ? [
        `K/BE — strikes (dotted) and expiry breakevens (dashed) of the options held on ${symbol}, with the move needed to reach each from the live price.`,
        "BE = per contract, at its expiry: call K + premium, put K − premium (lots averaged by size, opening fees included). A spread shows each leg's BE, not the spread's.",
        "",
        ...state.levels.map(
          (l) => `${l.label}  ${fmtPriceStd(l.price)}  ${fmtDistance(l.distancePct)}`
        ),
      ].join("\n")
    : `K/BE — no open options on ${symbol ?? "this symbol"} in the personal book`;
  return (
    <button
      type="button"
      aria-pressed={on}
      disabled={!has}
      title={title}
      onClick={state.toggle}
      className={`text-[8px] px-1 py-0 border ${bold ? "font-bold" : "font-normal"}`}
      style={{
        borderColor: on ? OPTION_STRIKE_COLOR : border,
        color: !has ? border : on ? OPTION_STRIKE_COLOR : muted,
        background: on ? `${OPTION_STRIKE_COLOR}15` : "transparent",
        cursor: has ? "pointer" : "not-allowed",
      }}
    >
      K/BE
    </button>
  );
}
