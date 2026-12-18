/**
 * The options pages on saved chains: the labels, the clock, and — for every pinned case of
 * backend/tests/fixtures/option_chains — the real answer of the backend through the code
 * that draws it. `npm run test:session`.
 */
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";

import { daysToExpiry } from "../bs-greeks.ts";
import { type IvMinimumResponse, SVI_HEATMAP_BUCKETS, sviHeatmap } from "../iv-minimum.ts";
import {
  type AmericanIvResponse,
  type IvSmileChain,
  buildIvSmile,
  chooseSmileExpiry,
  expiryDays,
} from "../iv-smile.ts";
import { type SurfacePoint, termStructure } from "../options-term.ts";
import {
  type ChainOrigin,
  type SavedSessions,
  asOfDate,
  asOfDay,
  isPickedDay,
  savedChoices,
  savedLabel,
} from "../saved-chain.ts";

interface Answer {
  chain: IvSmileChain;
  americanIv: AmericanIvResponse | null;
  ivMinimum: IvMinimumResponse;
  surface: ChainOrigin & { spot: number; surface: SurfacePoint[]; expirations: string[] };
  shown: string;
}

const FOLDER = join(
  dirname(fileURLToPath(import.meta.url)),
  "../../../../backend/tests/fixtures/option_chains"
);
const TAIL = ".expected.json.gz";
const cases = readdirSync(FOLDER)
  .filter((f) => f.endsWith(TAIL))
  .map((f) => f.slice(0, -TAIL.length));
const load = (name: string): Answer =>
  JSON.parse(gunzipSync(readFileSync(join(FOLDER, name + TAIL))).toString("utf8")).answer;

test("the day and the label are New York's, whatever the machine's zone", () => {
  const at = "2026-12-17T21:00:00Z"; // 04:00 on the 18th in Bangkok
  assert.equal(asOfDay(at), "2026-12-17");
  assert.equal(asOfDay(null), undefined);
  assert.equal(asOfDate(at)?.getTime(), Date.UTC(2026, 11, 17, 21));
  const stamp = { session: "2026-12-17", at, note: "", reason: "blank" } as never;
  assert.equal(savedLabel(stamp), "SAVED · 17 DEC 16:00 ET");
  assert.equal(savedLabel(null), null);
});

test("the DATA menu: AUTO first, thin sessions say so, other reads and cases follow", () => {
  const menu = savedChoices({
    sessions: [
      {
        session: "2026-12-17",
        slots: ["last", "open"],
        at: "2026-12-17T21:00:00Z",
        quotedShare: 0.3,
      },
    ],
    scenarios: [{ name: "thin-open", at: "", why: "" }],
  } as unknown as SavedSessions);
  assert.deepEqual(
    menu.map((c) => c.value),
    ["auto", "2026-12-17", "2026-12-17.open", "scenario:thin-open"]
  );
  assert.match(menu[1].label, /17 DEC 16:00 ET · THIN/);
  assert.equal(savedChoices(undefined).length, 1);
  assert.equal(isPickedDay("auto"), false);
  assert.equal(isPickedDay("2026-12-17"), true);
});

test("days to expiry are counted from the saved moment", () => {
  const now = asOfDate("2026-12-17T21:00:00Z");
  assert.ok(Math.abs(daysToExpiry("2026-12-31", now) - 14) < 1);
  assert.equal(expiryDays("2026-12-31", "2026-12-17"), 14);
});

test("there are cases to read", () => assert.ok(cases.length >= 9));

for (const name of cases) {
  test(`${name}: every panel reads the answer`, () => {
    const a = load(name);
    const today = asOfDay(a.surface.asOf);
    assert.ok(today, "a saved answer carries its moment");
    const expiry = chooseSmileExpiry(a.chain.expirations, today);
    assert.ok(expiry && expiryDays(expiry, today) >= 0);

    // Term structure: one row per expiry, days from that day, numbers or an honest blank.
    const rows = termStructure(
      a.surface.surface,
      a.surface.spot,
      a.surface.expirations,
      today,
      true
    );
    assert.equal(rows.length, a.surface.expirations.length);
    for (const r of rows) {
      assert.ok(r.days >= 0, `${r.expiry} has ${r.days} days`);
      if (r.atmIv != null) assert.ok(r.atmIv > 1 && r.atmIv < 600, `${r.expiry} ATM ${r.atmIv}`);
    }

    // Smile of the shown expiry.
    const tree = a.americanIv && "contracts" in a.americanIv ? a.americanIv : null;
    const smile = buildIvSmile(
      a.chain,
      25,
      true,
      tree ? { source: "crr", contracts: tree.contracts } : undefined
    );
    for (const p of smile.points)
      for (const iv of [p.callIV, p.putIV])
        if (iv != null) assert.ok(Number.isFinite(iv) && iv > 0);

    // Fitted surface: a cell is a number inside the quotes, or nothing.
    const heat = sviHeatmap(a.ivMinimum.slices, a.surface.spot, SVI_HEATMAP_BUCKETS);
    const cells = heat.rows.flatMap((r) => [...r.cells.values()]);
    for (const v of cells) if (v != null) assert.ok(v > 1 && v < 600, `cell ${v}`);

    if (name === "thin-open" || name === "blank-shut")
      assert.equal(a.chain.quotes?.thin, true, "thin quotes are said");
    if (a.ivMinimum.fitted === 0) {
      assert.equal(cells.filter((v) => v != null).length, 0);
    } else {
      assert.ok(rows.some((r) => r.atmIv != null));
      assert.ok(cells.some((v) => v != null));
    }
  });
}
