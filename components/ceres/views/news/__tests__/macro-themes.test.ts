import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type ThemeCounts,
  themeRegex,
  themeShares,
  themeTrend,
} from "../macro-themes.ts";

test("regex: whole words, plural, hyphen, case — the backend's twin", () => {
  const rx = themeRegex(["rate hike", "AI", "fed"]);
  assert.ok(rx);
  assert.ok(rx.test("fed rate hikes again"));
  assert.ok(rx.test("the rate-hike debate"));
  assert.ok(rx.test("fed's next move"));
  assert.ok(rx.test("ai spending"));
  assert.ok(!rx.test("said the chair"));
  assert.ok(!rx.test("federal budget"));
  assert.equal(themeRegex([]), null);
  assert.equal(themeRegex(["  "]), null);
});

test("regex: special characters are literal", () => {
  const rx = themeRegex(["s&p 500", "u.s. dollar"]);
  assert.ok(rx);
  assert.ok(rx.test("the s&p 500 closes higher"));
  assert.ok(rx.test("u.s. dollar slides"));
  assert.ok(!rx.test("uxsx dollar"));
});

const THEMES = [
  { name: "Fed / rates", about: "Fed", keywords: ["fed", "fomc"] },
  { name: "Crypto", about: "Crypto", keywords: ["bitcoin"] },
  { name: "Empty", about: "", keywords: [] },
];

test("shares: a story counts once per theme, under several themes, rest unthemed", () => {
  const groups = [
    ["Fed raises rates", "FOMC holds"],          // Fed (once, not twice)
    ["Bitcoin falls after Fed decision"],       // Fed + Crypto
    ["Bitcoin miners sell"],                    // Crypto
    ["Apple ships a phone"],                    // none
  ];
  const { shares, unthemed } = themeShares(groups, THEMES);
  assert.deepEqual(
    shares.map((s) => [s.name, s.stories, s.share]),
    [
      ["Crypto", 2, 0.5],
      ["Fed / rates", 2, 0.5],
      ["Empty", 0, 0],
    ],
  );
  assert.equal(unthemed, 1);
  assert.deepEqual(themeShares([], THEMES).unthemed, 0);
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
  assert.equal(themeTrend({ themes: ["X"], days: [day("1", 100, 1), day("2", 100, 2)] }, "X"), null);
  assert.equal(
    themeTrend({ themes: ["X"], days: [day("1", 0, 0), day("2", 0, 0), day("3", 100, 5), day("4", 100, 9)] }, "X"),
    null,
  );
  assert.equal(themeTrend(undefined, "X"), null);
});
