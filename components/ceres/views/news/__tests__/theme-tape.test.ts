import assert from "node:assert/strict";
import { test } from "node:test";
import { spreadAmong, tapeSeconds, tapeThemes } from "../theme-tape.ts";

const THEMES = [
  { name: "Fed", about: "", keywords: ["fed"] },
  { name: "Oil", about: "", keywords: ["oil"] },
  { name: "Gold", about: "", keywords: ["gold"] },
];

test("only themes with a story, largest first, share of the macro stories", () => {
  const rows = tapeThemes(["Oil", "Fed", "Oil", "other", "not-macro"], THEMES);
  assert.deepEqual(
    rows.map((r) => [r.name, r.share]),
    [
      ["Oil", 0.5],
      ["Fed", 0.25],
    ]
  );
  assert.deepEqual(tapeThemes([], THEMES), []);
});

test("themes are spread among the quotes, order kept, none lost", () => {
  assert.deepEqual(spreadAmong(["a", "b", "c", "d"], [1, 2]), ["a", "b", 1, "c", "d", 2]);
  assert.deepEqual(spreadAmong(["a", "b"], [1, 2, 3]), ["a", 1, "b", 2, 3]);
  assert.deepEqual(spreadAmong(["a", "b"], []), ["a", "b"]);
});

test("no quotes = nothing on the tape, so it still says they are missing", () => {
  assert.deepEqual(spreadAmong([], [1, 2]), []);
});

test("a sentence stays on the tape long enough to be read", () => {
  assert.equal(tapeSeconds(3, []), 30);
  assert.equal(tapeSeconds(20, ["Oil"]), 84); // a bare name counts as one quote
  assert.equal(tapeSeconds(20, ["x".repeat(180)]), 98);
});
