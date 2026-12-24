import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";

import { type RiskLot, expiryAlerts, modelLabel } from "../option-risk.ts";

const lot = (over: Partial<RiskLot> = {}): RiskLot => ({
  id: "a",
  underlying: "XYZ",
  expiry: "2027-03-19",
  expired: false,
  delta: 0.5,
  greeks_model: "crr_american",
  iv_source: "crr_american",
  ...over,
});
const TODAY = "2026-12-23";

test("expiry alerts: critical within 7 days, warn within 21, nearest first", () => {
  const alerts = expiryAlerts(
    [
      lot({ id: "far" }),
      lot({ id: "warn", expiry: "2027-01-13" }),
      lot({ id: "crit", expiry: "2026-12-30" }),
    ],
    TODAY
  );
  assert.deepEqual(
    alerts.map((a) => [a.lot.id, a.days, a.level]),
    [
      ["crit", 7, "critical"],
      ["warn", 21, "warn"],
    ]
  );
});

test("the fallback model is marked, except on an index option", () => {
  assert.deepEqual(modelLabel(lot()), { text: "CRR", fallback: false });
  assert.equal(modelLabel(lot({ greeks_model: "black_scholes" })).fallback, true);
  assert.equal(modelLabel(lot({ iv_source: "yahoo" })).fallback, true);
  assert.equal(
    modelLabel(
      lot({
        underlying: "SPXW",
        exercise_style: "european",
        greeks_model: "black_scholes",
        iv_source: "mark",
      })
    ).fallback,
    false
  );
  assert.equal(modelLabel(lot({ delta: null })).fallback, true);
});

test("RISK → ออปชัน has no greeks of its own: it reads POSITIONS' query", () => {
  const root = new URL("../../../../", import.meta.url);
  const card = readFileSync(
    new URL("components/ceres/views/portfolio/ui/OptionGreeks.tsx", root),
    "utf8"
  );
  assert.match(card, /portfolioQueries\.openPositions\(/);
  assert.equal(existsSync(new URL("app/api/options/greeks/portfolio/route.ts", root)), false);
});
