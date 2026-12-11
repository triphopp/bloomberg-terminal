/**
 * MACRO themes — which stories on the tab belong to which theme, by the keywords of
 * the week's themes (`backend/macro_themes.py`: DeepSeek designs them from nothing each
 * run; no theme is written in code). Matching is the backend's twin: whole words,
 * spaces or hyphens between a phrase's words, a plural "s"/"es" allowed, case ignored.
 *
 * Pure — tested in `__tests__/macro-themes.test.ts`. A share is what the newswire is
 * busy with, never a signal.
 */

export interface ActiveTheme {
  name: string;
  about: string;
  keywords: string[];
}

export interface RunTheme extends ActiveTheme {
  /** Headlines of the week its keywords found when the run was made. */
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
  /** Stories (cards) holding at least one headline of the theme. */
  stories: number;
  share: number;
  trend: "up" | "down" | "flat" | null;
}

const normKw = (s: string) => s.trim().toLowerCase().replace(/\s+/g, " ");
const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** One regex over the keywords, or null for none. Twin of `macro_themes.matcher`. */
export function themeRegex(keywords: readonly string[]): RegExp | null {
  const kws = [...new Set(keywords.map(normKw).filter(Boolean))].sort(
    (a, b) => b.length - a.length
  );
  if (!kws.length) return null;
  const parts = kws.map((k) => `${k.split(" ").map(escapeRe).join("[\\s-]+")}(?:e?s)?`);
  return new RegExp(`(?<![a-z0-9])(?:${parts.join("|")})(?![a-z0-9])`);
}

export function matchesTheme(rx: RegExp | null, title: string): boolean {
  return rx?.test(title.toLowerCase()) === true;
}

/** A theme's regexes, built once per dictionary. */
export function themeMatchers(themes: readonly ActiveTheme[]): Map<string, RegExp | null> {
  return new Map(themes.map((t) => [t.name, themeRegex(t.keywords)]));
}

/** Does any headline of the group belong to the theme? */
export function groupInTheme(titles: readonly string[], rx: RegExp | null): boolean {
  return rx !== null && titles.some((t) => matchesTheme(rx, t));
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
 * Share of the groups (story cards, or single headlines in TIME mode) in each theme,
 * largest first. A group may count under several themes; `unthemed` is the rest.
 */
export function themeShares(
  groups: readonly (readonly string[])[],
  themes: readonly ActiveTheme[],
  counts?: ThemeCounts
): { shares: ThemeShare[]; unthemed: number } {
  const matchers = themeMatchers(themes);
  const inAny = new Array(groups.length).fill(false);
  const shares = themes.map((t) => {
    const rx = matchers.get(t.name) ?? null;
    let n = 0;
    groups.forEach((g, i) => {
      if (groupInTheme(g, rx)) {
        n += 1;
        inAny[i] = true;
      }
    });
    return {
      name: t.name,
      about: t.about,
      stories: n,
      share: groups.length ? n / groups.length : 0,
      trend: themeTrend(counts, t.name),
    };
  });
  shares.sort((a, b) => b.stories - a.stories || a.name.localeCompare(b.name));
  return { shares, unthemed: inAny.filter((x) => !x).length };
}
