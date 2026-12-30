import assert from "node:assert/strict";
import { test } from "node:test";
import {
  NOT_MACRO,
  OTHER,
  type ThemeCounts,
  storyTheme,
  themeLead,
  themeShares,
  themeText,
  themeTrend,
} from "../macro-themes.ts";

const THEMES = [
  { name: "Fed hikes", about: "Fed", keywords: ["fed"] },
  { name: "Bitcoin slips", about: "Crypto", keywords: ["bitcoin"] },
  { name: "Quiet", about: "", keywords: [] },
];
const SHOWN = new Set(THEMES.map((t) => t.name));

test("a story has the theme most of its headlines are about", () => {
  assert.equal(storyTheme(["Fed hikes", "Fed hikes", "Bitcoin slips"], SHOWN), "Fed hikes");
  assert.equal(storyTheme([OTHER, OTHER, "Fed hikes"], SHOWN), OTHER);
  assert.equal(storyTheme([OTHER, "Fed hikes"], SHOWN), "Fed hikes"); // tie: a theme first
  assert.equal(storyTheme([NOT_MACRO, OTHER], SHOWN), OTHER);
  assert.equal(storyTheme([NOT_MACRO], SHOWN), NOT_MACRO);
});

test("a hidden theme, last week's theme or none at all is other", () => {
  assert.equal(storyTheme(["Gone"], SHOWN), OTHER);
  assert.equal(storyTheme([undefined], SHOWN), OTHER);
  assert.equal(storyTheme([], SHOWN), OTHER);
});

test("shares: of the macro stories only, and they add up with other", () => {
  const stories = ["Fed hikes", "Fed hikes", "Bitcoin slips", OTHER, NOT_MACRO, NOT_MACRO];
  const { shares, other, notMacro, macro } = themeShares(stories, THEMES);
  assert.deepEqual(
    shares.map((s) => [s.name, s.stories, s.share]),
    [
      ["Fed hikes", 2, 0.5],
      ["Bitcoin slips", 1, 0.25],
      ["Quiet", 0, 0],
    ]
  );
  assert.deepEqual([other, notMacro, macro], [1, 2, 4]);
  assert.equal(themeShares([NOT_MACRO], THEMES).shares[0].share, 0);
});

const day = (d: string, total: number, n: number) => ({ day: d, total, themes: { X: n } });

test("trend: needs three earlier days; flat under the threshold", () => {
  const counts = (today: number): ThemeCounts => ({
    themes: ["X"],
    days: [day("1", 100, 10), day("2", 100, 10), day("3", 100, 10), day("4", 100, today)],
  });
  assert.equal(themeTrend(counts(20), "X"), "up");
  assert.equal(themeTrend(counts(4), "X"), "down");
  assert.equal(themeTrend(counts(11), "X"), "flat");
  assert.equal(
    themeTrend({ themes: ["X"], days: [day("1", 100, 1), day("2", 100, 2)] }, "X"),
    null
  );
  assert.equal(
    themeTrend(
      { themes: ["X"], days: [day("1", 0, 0), day("2", 0, 0), day("3", 100, 5), day("4", 100, 9)] },
      "X"
    ),
    null
  );
  assert.equal(themeTrend(undefined, "X"), null);
});

test("a theme is told by its brief, by its name or about when it has none", () => {
  const brief = [
    { text: "Gold fell 2%.", sources: ["Gold drops 2%"] },
    { text: "It recovered.", sources: ["Gold recovers"] },
  ];
  assert.equal(themeLead({ name: "Gold slips", brief }), "Gold fell 2%.");
  assert.equal(themeText({ about: "a", brief }), "Gold fell 2%. It recovered.");
  assert.equal(themeLead({ name: "Gold slips", brief: [] }), "Gold slips");
  assert.equal(themeText({ about: "a", brief: [] }), "a");
});
