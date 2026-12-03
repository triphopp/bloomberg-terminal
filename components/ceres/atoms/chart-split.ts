import { atom } from "jotai";
import { atomWithStorage } from "jotai/utils";
import { INITIAL_SPLIT, MAIN_PANE_ID, type SplitNode, sanitizeSplit } from "../chart/split-layout";
import type { BarInterval, TimePeriod } from "../chart/types";

/**
 * MKT split charts — the chart area cut into several charts (Alt/⌘-click a
 * symbol). Tree rules and guards live in `chart/split-layout.ts`; the area that
 * draws it is `chart/ChartSplitArea.tsx`.
 *
 * The layout persists per browser, like the floating chart windows. What is read
 * back from storage is validated: a broken or over-cap tree resets to the main
 * chart alone.
 */
const splitStorageAtom = atomWithStorage<unknown>(
  "bloomberg_mkt_chart_split",
  INITIAL_SPLIT,
  undefined,
  {
    getOnInit: true,
  }
);

export const chartSplitAtom = atom(
  (get) => sanitizeSplit(get(splitStorageAtom)),
  (_get, set, next: SplitNode) => set(splitStorageAtom, next)
);

/** The pane the next Alt/⌘-click cuts in two. Not persisted. */
export const focusedSplitPaneAtom = atom<string>(MAIN_PANE_ID);

export interface SplitChartRequest {
  symbol: string;
  label?: string;
  timePeriod?: TimePeriod;
  barInterval?: BarInterval;
  /** Makes two requests for the same symbol distinct. */
  nonce: number;
}

/**
 * "Open this symbol beside the focused chart." Consumed by <ChartSplitArea>,
 * which is the only place that knows the pane sizes the guards need.
 */
export const splitChartRequestAtom = atom<SplitChartRequest | null>(null);
