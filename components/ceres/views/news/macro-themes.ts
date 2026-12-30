/**
 * MACRO themes — the share of the stories on screen each of the week's themes holds
 * (`backend/macro_themes.py`: DeepSeek designs them from nothing each run; no theme is
 * written in code). Which headline is about which theme comes with the article
 * (`Article.theme`): read by the model, its keywords until then (`theme_labels.py`).
 *
 * Pure — tested in `__tests__/macro-themes.test.ts`. A share is what the newswire is
 * busy with, never a signal.
 */

/** `Article.theme` of macro news no theme covers, and of what is not macro news at all
 *  (a stock pick, personal finance) — the latter is left out of every share. */
export const OTHER = "other";
export const NOT_MACRO = "not-macro";

/** One sentence of a brief and the headlines it rests on. */
export interface BriefSentence {
  text: string;
  sources: string[];
}

export interface ActiveTheme {
  name: string;
  about: string;
  /** What happened, at most 100 words; the first sentence tells it by itself. Empty when
   *  the model gave none that passed the checks (`backend/theme_briefs.py`). */
  brief?: BriefSentence[];
  keywords: string[];
}

export interface RunTheme extends ActiveTheme {
  /** Which headlines belong and which near ones do not — what the model files them by. */
  scope?: string;
  /** Headlines of the week it held when the run was made. */
  headlines: number;
  examples?: string[];
}

export interface ThemeRun {
  at: string;
  reason?: string;
  model?: string;
  ok: boolean;
  error?: string;
  headlines?: number;
  themes?: number;
  dropped?: number;
  seconds?: number;
  usage?: { prompt_tokens?: number; completion_tokens?: number };
}

export interface ThemePeriod {
  from: string;
  to: string;
  headlines: number;
  /** Without what is not macro news; absent on runs before 2026-12-27. */
  macro?: number;
  covered: number;
}

export interface ThemesStatus {
  on: boolean;
  /** What is counted: the run's themes minus hidden ones and rejected words. */
  themes: ActiveTheme[];
  run_themes: RunTheme[];
  hidden: string[];
  rejected: string[];
  period: ThemePeriod | null;
  last_run: ThemeRun | null;
  updated: string | null;
  enabled: boolean;
  has_key: boolean;
  model: string;
  running: boolean;
  schedule: string;
}

export interface ThemeHistoryRun {
  at: string;
  model?: string;
  period: ThemePeriod | null;
  themes: RunTheme[];
}

export interface ThemeCounts {
  days: { day: string; total: number; themes: Record<string, number> }[];
  themes: string[];
}

export interface ThemeShare {
  name: string;
  about: string;
  brief: BriefSentence[];
  /** Stories (cards) that are about the theme. */
  stories: number;
  share: number;
  trend: "up" | "down" | "flat" | null;
}

/**
 * The one theme of a story: what most of its headlines are about; on a tie a theme
 * before "other", "other" before "not macro". A theme not in `shown` (hidden, or of the
 * week before) and an article without one count as "other".
 */
export function storyTheme(
  labels: readonly (string | undefined)[],
  shown: ReadonlySet<string>
): string {
  const rank = (t: string) => (t === NOT_MACRO ? 0 : t === OTHER ? 1 : 2);
  const n = new Map<string, number>();
  for (const raw of labels) {
    const t = raw === NOT_MACRO || (raw && shown.has(raw)) ? raw : OTHER;
    n.set(t, (n.get(t) ?? 0) + 1);
  }
  let best = OTHER;
  let top = 0;
  for (const [t, k] of n) {
    if (k > top || (k === top && rank(t) > rank(best))) {
      best = t;
      top = k;
    }
  }
  return best;
}

/**
 * Today's direction of a theme against the days before it, from the archive's daily
 * counts (headline share of the day). Needs three earlier days with headlines; a move
 * under a quarter of the earlier mean (and under 2 points) is flat.
 */
export function themeTrend(counts: ThemeCounts | undefined, name: string): ThemeShare["trend"] {
  if (!counts || counts.days.length < 4) return null;
  const share = (d: ThemeCounts["days"][number]) =>
    d.total > 0 ? (d.themes[name] ?? 0) / d.total : null;
  const last = counts.days[counts.days.length - 1];
  const now = share(last);
  const before = counts.days
    .slice(0, -1)
    .map(share)
    .filter((x): x is number => x !== null);
  if (now === null || before.length < 3) return null;
  const mean = before.reduce((a, b) => a + b, 0) / before.length;
  const diff = now - mean;
  if (Math.abs(diff) < Math.max(0.02, mean * 0.25)) return "flat";
  return diff > 0 ? "up" : "down";
}

/**
 * Share of the macro stories in each theme, largest first, from the stories' themes
 * (`storyTheme`). One story has one theme, so the shares and `other` add up to 100%.
 */
export function themeShares(
  stories: readonly string[],
  themes: readonly ActiveTheme[],
  counts?: ThemeCounts
): { shares: ThemeShare[]; other: number; notMacro: number; macro: number } {
  const n = new Map<string, number>();
  for (const t of stories) n.set(t, (n.get(t) ?? 0) + 1);
  const notMacro = n.get(NOT_MACRO) ?? 0;
  const macro = stories.length - notMacro;
  const shares = themes.map((t) => {
    const k = n.get(t.name) ?? 0;
    return {
      name: t.name,
      about: t.about,
      brief: t.brief ?? [],
      stories: k,
      share: macro ? k / macro : 0,
      trend: themeTrend(counts, t.name),
    };
  });
  shares.sort((a, b) => b.stories - a.stories || a.name.localeCompare(b.name));
  return { shares, other: n.get(OTHER) ?? 0, notMacro, macro };
}

/** The theme told in one sentence: what the tape shows. Its name when there is no brief. */
export function themeLead(t: { name: string; brief: readonly BriefSentence[] }): string {
  return t.brief[0]?.text ?? t.name;
}

/** Everything known about the theme, for a tooltip. */
export function themeText(t: { about: string; brief: readonly BriefSentence[] }): string {
  return t.brief.map((b) => b.text).join(" ") || t.about;
}
