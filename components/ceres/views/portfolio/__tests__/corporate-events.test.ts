import assert from "node:assert/strict";
import { test } from "node:test";
import { type CompanyEventLike, corporateMarks } from "../ui/corporate-events.ts";
import { LEFT_HEADERS, byCostDesc } from "../ui/option-order.ts";

const ev = (symbol: string, date: string, kind: string, extra: Partial<CompanyEventLike> = {}) => ({
  date,
  category: "COMPANY",
  kind,
  symbol,
  title: kind === "DIVIDEND" ? "Ex-dividend" : kind,
  detail: "",
  estimated: false,
  done: false,
  ...extra,
});

test("XD today, earnings ahead; past and far events dropped", () => {
  const m = corporateMarks(
    [
      ev("AOT", "2026-12-08", "DIVIDEND"),
      ev("AOT", "2026-12-01", "DIVIDEND"),
      ev("aot", "2026-12-14", "EARNINGS", { estimated: true }),
      ev("GULF", "2027-02-01", "DIVIDEND"),
      ev("XPG", "2026-12-09", "NOTE"),
    ],
    "2026-12-08"
  );
  const aot = m.get("AOT") ?? [];
  assert.deepEqual(
    aot.map((x) => x.label),
    ["XD", "ERN 6D"]
  );
  assert.equal(aot[1].estimated, true);
  assert.equal(m.has("GULF"), false);
  assert.equal(m.has("XPG"), false);
});

test("one mark per kind — the soonest", () => {
  const m = corporateMarks(
    [ev("OR", "2026-12-12", "DIVIDEND"), ev("OR", "2026-12-10", "DIVIDEND")],
    "2026-12-08"
  );
  assert.deepEqual(
    (m.get("OR") ?? []).map((x) => x.label),
    ["XD 2D"]
  );
});

test("options sorted by cost, largest first; headers align with cells", () => {
  const lot = (cost: number, strike: number) => ({
    cost_basis_usd: cost,
    underlying: "INTC",
    expiry: "2026-12-31",
    strike,
  });
  const out = [lot(195, 69), lot(2710, 62), lot(1450, 66)].sort(byCostDesc);
  assert.deepEqual(
    out.map((l) => l.strike),
    [62, 66, 69]
  );
  assert.equal(LEFT_HEADERS.has("Strike"), false);
  assert.equal(LEFT_HEADERS.has("Underlying"), true);
});
