// MACRO tab, STORY mode: the newswire's headlines grouped into stories and ranked
// by how many OUTLETS told each one. Eleven feeds carry ~150 headlines; a story
// that Bloomberg, FT, CNBC and Reuters all ran stands above one a single fast wire
// posted. Pure: tested in __tests__/macro-stories.test.ts.
//
// Not WATCHLIST's `clusterStories`: that one matches templated headlines ("Why AMD
// Stock Fell Today" / "Why Intel Stock Fell Today") by plain word overlap, and on
// the newswire it grouped 150 headlines into 148 — two outlets word one story
// differently. Here words are weighted by how rare they are in the batch (IDF):
// on an FOMC day "fed", "rate" and "hike" are in half the headlines and say
// little, while "megaspeed" or "subpoenaed" say which story it is. Two headlines
// are one story when their shared words carry enough weight, both relative to
// each headline (cosine, COS) and absolutely (MIN_SHARED_WEIGHT — so two common
// words cannot chain a whole day of Fed coverage into one card through a
// three-word headline such as "Fed Hikes Rates"). Single link, within WINDOW_MS.
// Tuned 2026-12-10 on a live 150-headline pull (FOMC day): 150 → 125 stories,
// the decision itself one card of 11 outlets; Nvidia's delayed 10-Q (FT + CNBC)
// and Hong Kong's matching hike (Bloomberg + SCMP) each one card.
//
// The count is of distinct sources, not headlines: one outlet filing three
// updates is still one outlet. It reads coverage, not importance to the book —
// never a signal.

import { storyWords } from "./story-clusters.ts";
import type { Article } from "./types";

const COS = 0.3;
/** In "rare words": a word's weight is its IDF over the batch's largest IDF, so a word
 *  in one headline only weighs 1 whatever the batch size (150 headlines or 15). */
const MIN_SHARED_WEIGHT = 1.6;
const MIN_SHARED_WORDS = 2;
const WINDOW_MS = 36 * 3_600_000;
/** Words of listicles and live blogs that say nothing about which story it is. */
const FILLER = new Set(
  "my top best buy hold here why should live update updates says said report reports".split(" ")
);

export interface MacroStory {
  key: string;
  /** The headline that shares the most weight with the rest — the one to read. */
  lead: Article;
  /** Newest first. */
  items: Article[];
  /** Distinct outlets, in the order they first told it. */
  sources: string[];
  newest: string;
  oldest: string;
}

/** The words of a headline that can tie it to another. Exported for the tests. */
export function macroWords(a: Article): Set<string> {
  const words = storyWords({
    title: a.title,
    published_at: a.published_at || "",
    symbols: a.tickers ?? [],
    sentiment: "NEU",
  });
  // "@<day>" (a weekday or "today") ties every headline of one day together.
  return new Set([...words].filter((w) => !FILLER.has(w) && !w.startsWith("@")));
}

/** Stories, most outlets first; then most headlines; then newest. */
export function macroStories(articles: Article[]): MacroStory[] {
  const arts = [...articles].sort((a, b) =>
    (b.published_at || "").localeCompare(a.published_at || "")
  );
  const n = arts.length;
  const words = arts.map(macroWords);
  const df = new Map<string, number>();
  for (const w of words) for (const t of w) df.set(t, (df.get(t) ?? 0) + 1);
  const top = Math.log(n + 1) || 1;
  const idf = (t: string) => Math.log((n + 1) / (df.get(t) ?? 1)) / top;
  const mass = words.map((w) => [...w].reduce((s, t) => s + idf(t), 0));
  const at = arts.map((a) => Date.parse(a.published_at));

  const sharedWeight = (i: number, j: number): number => {
    let weight = 0;
    let count = 0;
    for (const t of words[i]) {
      if (words[j].has(t)) {
        weight += idf(t);
        count++;
      }
    }
    return count >= MIN_SHARED_WORDS ? weight : 0;
  };

  const parent = arts.map((_, i) => i);
  const root = (start: number): number => {
    let i = start;
    while (parent[i] !== i) {
      parent[i] = parent[parent[i]];
      i = parent[i];
    }
    return i;
  };
  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      const close =
        !Number.isFinite(at[i]) || !Number.isFinite(at[j]) || Math.abs(at[i] - at[j]) <= WINDOW_MS;
      if (!close) continue;
      const w = sharedWeight(i, j);
      if (w >= MIN_SHARED_WEIGHT && w / Math.sqrt(mass[i] * mass[j]) >= COS) {
        parent[root(i)] = root(j);
      }
    }
  }

  const groups = new Map<number, number[]>();
  for (let i = 0; i < n; i++) {
    const r = root(i);
    const g = groups.get(r);
    if (g) g.push(i);
    else groups.set(r, [i]);
  }

  return [...groups.values()]
    .map((members) => {
      let lead = members[0];
      let best = -1;
      if (members.length > 1) {
        for (const i of members) {
          let score = 0;
          for (const j of members) if (j !== i) score += sharedWeight(i, j);
          if (score > best) {
            best = score;
            lead = i;
          }
        }
      }
      const items = members.map((i) => arts[i]);
      const sources: string[] = [];
      for (const a of [...items].reverse()) if (!sources.includes(a.source)) sources.push(a.source);
      return {
        key: `${arts[lead].published_at}|${arts[lead].title}`,
        lead: arts[lead],
        items,
        sources,
        newest: items[0].published_at,
        oldest: items[items.length - 1].published_at,
      };
    })
    .sort(
      (a, b) =>
        b.sources.length - a.sources.length ||
        b.items.length - a.items.length ||
        (b.newest || "").localeCompare(a.newest || "")
    );
}
