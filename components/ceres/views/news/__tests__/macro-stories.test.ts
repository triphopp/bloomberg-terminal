import assert from "node:assert/strict";
import test from "node:test";
import { macroStories, macroWords } from "../macro-stories.ts";

const art = (title: string, source: string, at: string, tickers: string[] = []) => ({
  title,
  source,
  url: `https://example.com/${encodeURIComponent(title)}`,
  published_at: `2026-12-09T${at}:00Z`,
  topic: "general",
  tickers,
});

// A day of Fed coverage plus a few unrelated stories: the words "fed", "rate" and
// "hike" are everywhere, so they must not tie stories together on their own.
const DAY = [
  art("Fed raises rates despite Trump's push for cuts", "CBS News", "19:10"),
  art("US Fed raises interest rates despite extraordinary Trump pressure", "AFP", "19:20"),
  art("Fed raises rates, signals two more hikes coming despite Trump's protests", "CNBC", "19:05"),
  art("Fed Hikes Rates", "The Wall Street Journal", "19:01"),
  art("Gold reverses gain as hawkish Fed signals more rate hikes", "Bloomberg Markets", "20:00"),
  art(
    "Nvidia says it was subpoenaed over Megaspeed in delayed financial filing",
    "FT Markets",
    "21:00"
  ),
  art("Nvidia says in delayed 10-Q that SEC and DOJ are investigating Megaspeed", "CNBC", "21:30"),
  art(
    "Nvidia says in delayed 10-Q that SEC and DOJ are investigating Megaspeed, update",
    "CNBC",
    "21:45"
  ),
  art("Japan five-year bond sale demand in line with average", "Bloomberg Markets", "03:00"),
  art("PBOC sets USD/CNY mid-point at 6.7053", "investingLive", "01:15"),
  art("Samurai bond sales hit seven-year high", "Bloomberg Markets", "02:00"),
  art(
    "Hong Kong follows Fed with rate hike, testing property rebound",
    "Bloomberg Markets",
    "20:10"
  ),
  art(
    "Hong Kong follows US Federal Reserve with second base rate increase",
    "SCMP Business",
    "20:20"
  ),
];

test("filler words and weekdays are not story words", () => {
  const w = macroWords(art("Why my top pick rose today: live update", "X", "10:00"));
  assert.ok(!w.has("my") && !w.has("top") && !w.has("live") && !w.has("update"));
  assert.ok(![...w].some((t) => t.startsWith("@")));
});

test("one story across outlets is one card, counted by outlet", () => {
  const stories = macroStories(DAY);
  const nvidia = stories.find((s) => s.lead.title.includes("Nvidia"));
  assert.ok(nvidia);
  assert.equal(nvidia.items.length, 3);
  // CNBC filed it twice: still two outlets, the first teller first.
  assert.deepEqual(nvidia.sources, ["FT Markets", "CNBC"]);
  const hk = stories.find((s) => s.lead.title.includes("Hong Kong"));
  assert.ok(hk);
  assert.deepEqual([...hk.sources].sort(), ["Bloomberg Markets", "SCMP Business"]);
});

test("common words alone do not chain the day's Fed coverage into one card", () => {
  const stories = macroStories(DAY);
  const of = (needle: string) => stories.find((s) => s.items.some((a) => a.title.includes(needle)));
  // "Fed Hikes Rates" shares only common words: it stays apart from the others.
  assert.notEqual(of("Fed Hikes Rates"), of("despite Trump"));
  assert.notEqual(of("Hong Kong"), of("despite Trump"));
  assert.notEqual(of("Gold reverses"), of("Hong Kong"));
  // The decision story itself joins the outlets that say the same thing.
  const decision = of("despite Trump");
  assert.ok(decision && decision.sources.length >= 2);
  // Unrelated one-outlet stories stay stories of one.
  assert.equal(of("Samurai")?.items.length, 1);
  assert.equal(of("PBOC")?.items.length, 1);
});

test("most outlets first, then most headlines, then newest", () => {
  const stories = macroStories(DAY);
  for (let i = 1; i < stories.length; i++) {
    const a = stories[i - 1];
    const b = stories[i];
    assert.ok(
      a.sources.length > b.sources.length ||
        (a.sources.length === b.sources.length &&
          (a.items.length > b.items.length ||
            (a.items.length === b.items.length && a.newest >= b.newest)))
    );
  }
  for (const s of stories) {
    assert.ok(s.items.every((x, i) => i === 0 || s.items[i - 1].published_at >= x.published_at));
    assert.equal(s.newest, s.items[0].published_at);
    assert.ok(s.items.includes(s.lead));
  }
});

test("headlines a long way apart in time are different stories", () => {
  const stories = macroStories([
    art("Nvidia subpoenaed over Megaspeed filing", "FT Markets", "21:00"),
    {
      ...art("Nvidia subpoenaed over Megaspeed filing again", "CNBC", "21:00"),
      published_at: "2026-12-01T21:00:00Z",
    },
  ]);
  assert.equal(stories.length, 2);
});

test("empty and single inputs", () => {
  assert.deepEqual(macroStories([]), []);
  const [one] = macroStories([art("Only story", "Reuters", "10:00")]);
  assert.deepEqual(one.sources, ["Reuters"]);
  assert.equal(one.items.length, 1);
});
