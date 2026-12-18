/**
 * chartkit — the oldest bar stays on the left edge once no more history comes.
 *
 * While a wider window can still be loaded, zooming out past the oldest bar is
 * how the user asks for it (`auto-extend.ts`), so the empty space there is
 * wanted for a moment. Once the widest window the chart will load by itself is
 * on screen (MAX — climbed 5Y → 10Y → MAX, `limitAutoJump`), that space is
 * only empty: the user saw a third of the chart blank on the left, a third
 * blank on the right, and called it "AUTO does not fit" (MU, 2026-12-11).
 *
 * Pure: it reads a viewport and answers where it should be instead. The
 * adapter that applies the answer lives in `ModularChart`.
 */

import type { LogicalRange } from "./types.ts";

/**
 * Left of the oldest bar's centre the engine itself puts the edge on a fit
 * (half a bar). More than half a bar beyond that counts as empty space.
 */
const FIT_LEFT = -0.5;
const SLACK = 0.5;

/**
 * Where the viewport should be so the oldest bar sits on the left edge, or null
 * to leave it alone (no empty space on the left, or no bars).
 *
 * Two gestures reach here and each keeps what the user was doing:
 *   - a pan left past the oldest bar keeps the zoom — the view stops at the
 *     edge instead of sliding into nothing;
 *   - a zoom out past all the bars keeps the right edge — the zoom stops when
 *     every bar is on screen, the newest where it was.
 *
 * `rightPad` is the empty space in bars the chart keeps right of the newest bar
 * (the time scale's right offset, or the room a drawing tool asked for).
 */
export function clampToHistoryStart(
  range: LogicalRange,
  barCount: number,
  rightPad = 0
): LogicalRange | null {
  if (barCount <= 0) return null;
  const { from, to } = range;
  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
  if (from >= FIT_LEFT - SLACK) return null;

  const width = to - from;
  const fullRight = barCount - 1 + Math.max(0, rightPad);
  const shiftedTo = FIT_LEFT + width;
  // Pan: the same zoom, moved so the oldest bar is at the edge.
  if (shiftedTo <= Math.max(to, fullRight)) return { from: FIT_LEFT, to: shiftedTo };
  // Zoom out past every bar: all of them on screen, the right edge kept.
  return { from: FIT_LEFT, to: Math.max(to, fullRight) };
}
