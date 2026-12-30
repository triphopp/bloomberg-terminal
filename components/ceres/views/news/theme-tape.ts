/**
 * The week's MACRO themes on the tape at the bottom of every view: which ones, and
 * where they stand among the quotes. Pure, tested in `__tests__/theme-tape.test.ts`.
 */

import { themeShares } from "./macro-themes.ts";
import type { ActiveTheme, ThemeCounts, ThemeShare } from "./macro-themes.ts";

/** Themes at least one story is about, largest first: the same rows, and the same
 *  share, as the THEMES strip of NEWS → MACRO in STORY mode. `stories` = each story's
 *  theme (`storyTheme`). */
export function tapeThemes(
  stories: readonly string[],
  themes: readonly ActiveTheme[],
  counts?: ThemeCounts
): ThemeShare[] {
  return themeShares(stories, themes, counts).shares.filter((s) => s.stories > 0);
}

/** `extras` spread evenly among `items`, both in their own order. No items = nothing
 *  to stand among: an empty tape must go on saying that its quotes are missing. */
export function spreadAmong<A, B>(items: readonly A[], extras: readonly B[]): (A | B)[] {
  const out: (A | B)[] = [];
  let placed = 0;
  items.forEach((item, i) => {
    out.push(item);
    const due = Math.floor(((i + 1) * extras.length) / items.length);
    while (placed < due) out.push(extras[placed++]);
  });
  return out;
}

/** Seconds one pass of the tape takes: 4 per quote, and time to read a sentence. */
export function tapeSeconds(quotes: number, leads: readonly string[]): number {
  const reading = leads.reduce((sum, lead) => sum + Math.max(4, lead.length * 0.1), 0);
  return Math.max(30, Math.round(quotes * 4 + reading));
}
