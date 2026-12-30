import assert from "node:assert/strict";
import { test } from "node:test";
import {
  type EpsQuarter,
  type EpsSeries,
  epsNames,
  inCents,
  streetPe,
  withFiledEps,
  withGaap,
} from "../eps.ts";
import type { Period } from "../statements.ts";

const quarter = (end: string | null, gaap: number | null, reported: string): EpsQuarter => ({
  start: null,
  end,
  gaap,
  gaap_first: gaap,
  filed: null,
  worked: false,
  reported,
  street: 1,
  expected: null,
  same: gaap == null ? null : gaap === 1,
  year_gaap: null,
  year_street: null,
});

const series = (over: Partial<EpsSeries>): EpsSeries => ({
  symbol: "AAA",
  basis: "non-GAAP",
  compared: 8,
  agreed: 0,
  gaap: "SEC",
  note: null,
  year_gaap: { value: 0.57, to: "2026-10-31" },
  year_street: { value: 3.95, to: "2026-11-18" },
  quarters: [],
  years: [],
  splits: [],
  ...over,
});

test("a filed and an expected figure are never given one name when they are two", () => {
  const n = epsNames(series({}));
  assert.deepEqual([n.filed, n.street, n.year], [" (GAAP)", " (non-GAAP)", 3.95]);
  assert.match(n.why ?? "", /0 of the last 8 quarters/);
});

test("a company whose figure is GAAP has one name and no second year", () => {
  const n = epsNames(series({ basis: "GAAP", agreed: 8 }));
  assert.deepEqual([n.filed, n.street, n.year], [" (GAAP)", " (GAAP)", null]);
});

test("nothing is claimed where it is not known", () => {
  for (const s of [
    undefined,
    series({ gaap: "none", basis: "unknown" }),
    series({ gaap: "failed" }),
  ])
    assert.deepEqual(epsNames(s), { filed: "", street: "", year: null, why: null });
  const young = epsNames(series({ basis: "unknown", compared: 2 }));
  assert.deepEqual([young.filed, young.street, young.year], [" (GAAP)", "", null]);
});

test("the P/E a forward P/E may be held against, none for a loss", () => {
  assert.equal(streetPe(79, epsNames(series({}))), 20);
  assert.equal(streetPe(null, epsNames(series({}))), null);
  const loss = series({ year_street: { value: -1, to: "2026-11-18" } });
  assert.equal(streetPe(79, epsNames(loss)), null);
  assert.equal(streetPe(79, epsNames(series({ basis: "GAAP" }))), null);
});

test("the statements take the filed EPS of the same quarter, by a week and a half at most", () => {
  const period = (end: string, eps: number | null): Period => ({
    end,
    revenue: 1,
    grossProfit: 1,
    netIncome: 1,
    eps,
    fcf: null,
  });
  const rows = [period("2026-06-30", 5.1), period("2026-09-30", 52.6), period("2026-12-31", 9)];
  const filed = [
    { end: null, gaap: 1 },
    { end: "2026-06-30", gaap: null },
    { end: "2026-10-02", gaap: 6.575 },
    { end: "2026-12-15", gaap: 7 },
  ];
  assert.deepEqual(
    withFiledEps(rows, filed).map((p) => p.eps),
    [5.1, 6.575, 9]
  );
  assert.deepEqual(withFiledEps(rows, undefined), rows);
});

test("a split leaves no fraction of a cent on the page", () => {
  assert.deepEqual([0.0938, -0.2467, 6.575, null].map(inCents), [0.09, -0.25, 6.58, null]);
});

test("a report finds its quarter by the day it was made", () => {
  const s = series({ quarters: [quarter("2026-09-30", 0.6, "2026-10-29")] });
  const [a, b] = withGaap([{ date: "2026-10-29 16:00" }, { date: "2026-07-23" }], s);
  assert.equal(a.quarter?.gaap, 0.6);
  assert.equal(b.quarter, null);
  assert.equal(withGaap([{ date: "2026-10-29" }], undefined)[0].quarter, null);
});
