import assert from "node:assert/strict";
import { test } from "node:test";

import {
  RS_SORTS,
  fallMark,
  fallNote,
  fmtMoney,
  priceLine,
  rsCell,
  rsHeadline,
  rsPath,
  rsTooltip,
  rsTrend,
  sessionLabel,
} from "../rs-rating.ts";

test("trend needs a move of 10 percentile points", () => {
  assert.equal(rsTrend(90, 80), "up");
  assert.equal(rsTrend(90, 81), "flat");
  assert.equal(rsTrend(50, 60), "down");
  assert.equal(rsTrend(50, null), null);
  assert.equal(rsTrend(null, 50), null);
});

test("cell = percentile + trend mark", () => {
  assert.equal(rsCell({ rs: 97, rs_3m: 71 }), "97▲");
  assert.equal(rsCell({ rs: 40, rs_3m: 80 }), "40▼");
  assert.equal(rsCell({ rs: 55, rs_3m: 50 }), "55");
  assert.equal(rsCell({ rs: 0, rs_3m: null }), "0");
  assert.equal(rsCell({ rs: null, rs_3m: 10 }), "—");
});

test("money sizes", () => {
  assert.equal(fmtMoney(4.92e12), "$4.92T");
  assert.equal(fmtMoney(8.9e9), "$8.9B");
  assert.equal(fmtMoney(300e6), "$300M");
  assert.equal(fmtMoney(null), "—");
  assert.equal(fmtMoney(1.06e12, "THB"), "฿1.06T");
});

test("tooltip carries the path, 12-1, high and size", () => {
  const t = rsTooltip({
    symbol: "XYZ",
    name: "Xyz Corp",
    sector: "Technology",
    industry: "Semiconductors",
    exch: "NMS",
    mcap: 2e9,
    close: 10,
    rs_raw: 150,
    rs: 97,
    rs_1m: 95,
    rs_3m: 71,
    rs_6m: 40,
    mom12_1: 85.3,
    mom_pct: 96,
    from_high: -2.1,
    ret3m: 12.44,
    vs200: 20.1,
    adv50: 5e7,
    liquid: true,
    industry_rs: 88,
    falling: false,
  });
  assert.match(t, /Xyz Corp/);
  assert.match(t, /Semiconductors \(industry RS 88\)/);
  assert.match(t, /RS 97 · 1M ago 95 · 3M ago 71 · 6M ago 40/);
  assert.match(t, /12-1 \+85\.3% \(pct 96\) · -2\.1% from 52W high/);
  assert.match(t, /3M \+12\.4% abs · \+20\.1% vs 200D/);
  assert.match(t, /cap \$2\.0B · traded\/day 50d \$50M$/);
  assert.equal(
    rsPath({ rs: 1, rs_1m: null, rs_3m: null, rs_6m: null }),
    "RS 1 · 1M ago — · 3M ago — · 6M ago —"
  );
});

test("price line: the price alone, unknown 200D said, absent fields = no line", () => {
  assert.equal(priceLine({ ret3m: -8.06, vs200: -3.2 }), "3M -8.1% abs · -3.2% vs 200D");
  assert.equal(
    priceLine({ ret3m: -8, vs200: null }),
    "3M -8.0% abs · — (under 200 sessions) vs 200D"
  );
  assert.equal(priceLine({}), null);
});

test("FALL is a sort of its own, after the others", () => {
  assert.deepEqual(
    RS_SORTS.map((s) => s.key),
    ["rs", "d3m", "near_high", "mom", "fall"]
  );
});

test("FALL note: what was left out, or why nothing was", () => {
  assert.equal(fallNote({ sort: "rs", price_fields: true, not_falling: null }), null);
  assert.match(
    fallNote({ sort: "fall", price_fields: true, not_falling: 14 }) ?? "",
    /^14 with RS down but price not falling/
  );
  assert.match(
    fallNote({ sort: "fall", price_fields: true, not_falling: 0 }) ?? "",
    /every name here is falling/
  );
  assert.match(
    fallNote({ sort: "fall", price_fields: false, not_falling: 0 }) ?? "",
    /not filtered until the next run/
  );
});

test("FALL mark only on a kept row whose 200D is unknown", () => {
  assert.equal(fallMark({ falling: null }, true).mark, "?");
  assert.equal(fallMark({ falling: true }, true).mark, "");
  assert.equal(fallMark({ falling: null }, false).mark, "");
});

test("session label", () => {
  assert.equal(sessionLabel("2026-12-11"), "Dec 11");
  assert.equal(sessionLabel(null), "—");
});

test("headline names the ranking, and of how many when only the liquid are listed", () => {
  const counts = { members: 636, universe: 636, downloaded: 632, ranked: 1615, liquid: 140 };
  const th = {
    universe: { id: "set", name: "SET", source: "x", as_of: null },
    reference: "TDEX (SET50)",
    session: "2026-12-18",
    total_matching: 140,
    sort: "rs",
    liquid: true,
    counts,
  };
  assert.equal(
    rsHeadline(th),
    "SET · RS vs TDEX (SET50) · close Dec 18 · 140 liquid of 1,615 ranked"
  );
  assert.equal(
    rsHeadline({ ...th, liquid: false, total_matching: 1615 }),
    "SET · RS vs TDEX (SET50) · close Dec 18 · 1,615 ranked"
  );
  assert.match(rsHeadline({ ...th, sort: "fall", total_matching: 30 }), /30 kept of 1,615 ranked$/);
});
