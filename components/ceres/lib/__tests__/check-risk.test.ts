import assert from "node:assert/strict";
import { test } from "node:test";
import type { PrebuyCheck, PrebuyCheckItem } from "../../hooks/usePrebuyCheck";
import { riskHeadline, riskMeaning, riskName, riskTooltip, sizeCapText } from "../check-risk.ts";

const item = (
  id: string,
  state: PrebuyCheckItem["state"],
  title: string,
  extra: Partial<PrebuyCheckItem> = {}
): PrebuyCheckItem => ({ id, group: "TIMING", state, title, detail: "", view: null, ...extra });

const data = (tier: PrebuyCheck["tier"], checks: PrebuyCheckItem[]): PrebuyCheck => ({
  symbol: "LLY",
  as_of: "2026-12-21",
  applicable: true,
  tier,
  checks,
  events: [],
  pending: [],
  rules: {},
});

// Titles exactly as backend/prebuy_check.py writes them.
const LAGGING = item("rotation", "CONFLICT", "Sector lagging (Health Care (XLV))");
const BELOW200 = item("trend", "CONFLICT", "Below its 200-day average");
const EARN = item("earnings", "CONFLICT", "Earnings in 3 days");
const WEIGHT = item("weight", "CONFLICT", "Weight 12.4% after buy — over the 10% cap");
const SECTOR = item("sector", "CONFLICT", "Health Care 27.1% after buy — over the 25% cap");
const NO_THESIS = item("thesis", "OPEN", "No thesis");
const NO_KILL = item("kill", "OPEN", "No kill line");
const OK = item("macro", "PASS", "No high-impact macro in 3 days");

test("the chip names the risk, never a tier letter", () => {
  const h = riskHeadline(data("B", [LAGGING, NO_THESIS, OK]));
  assert.deepEqual(h, { text: "RISK Sector lagging", level: "one" });
});

test("two risks are named, the rest counted", () => {
  const h = riskHeadline(data("C", [LAGGING, BELOW200, EARN, WEIGHT]));
  assert.deepEqual(h, { text: "RISK Sector lagging · Below 200D +2", level: "many" });
});

test("caps read as size against the limit", () => {
  assert.equal(riskName(WEIGHT), "Position 12.4% > 10% cap");
  assert.equal(riskName(SECTOR), "Sector 27.1% > 25% cap");
  assert.equal(riskName(EARN), "Earnings in 3 days");
  assert.equal(
    riskName(item("trend", "CONFLICT", "Below a falling 50-day average")),
    "Below falling 50D"
  );
});

test("no conflict: what is unanswered, then clear", () => {
  assert.deepEqual(riskHeadline(data("B", [NO_THESIS, NO_KILL, OK])), {
    text: "UNANSWERED No thesis · No kill line",
    level: "open",
  });
  assert.deepEqual(riskHeadline(data("A", [OK])), { text: "No risk flagged", level: "none" });
});

test("a fact still loading is never shown as clear", () => {
  const h = riskHeadline(data(null, [item("earnings", "PENDING", "Earnings date"), OK]));
  assert.equal(h?.level, "loading");
  // … but a conflict already found is named at once.
  assert.equal(
    riskHeadline(data("B", [BELOW200, item("earnings", "PENDING", "Earnings date")]))?.text,
    "RISK Below 200D"
  );
});

test("no chip when there is nothing to check", () => {
  assert.equal(riskHeadline(undefined), null);
  assert.equal(riskHeadline({ ...data(null, []), applicable: false }), null);
});

test("every conflict and open question says what it means; a pass does not", () => {
  const all = [LAGGING, BELOW200, EARN, WEIGHT, SECTOR, NO_THESIS, NO_KILL];
  all.push(item("macro", "CONFLICT", "FOMC decision in 2 days"));
  all.push(item("rules", "OPEN", "No holding rules"));
  for (const c of all) assert.ok(riskMeaning(c), c.id);
  assert.equal(riskMeaning(OK), null);
});

test("tooltip lists each risk with its meaning", () => {
  const t = riskTooltip(data("B", [LAGGING, NO_THESIS, OK]));
  assert.match(t, /✕ Sector lagging \(Health Care \(XLV\)\) — /);
  assert.match(t, /\? No thesis — /);
  assert.match(riskTooltip(data("A", [OK])), /1 measured/);
});

test("size reads as a percentage", () => {
  assert.equal(sizeCapText(0.5), "size cap 50%");
  assert.equal(sizeCapText(0), "size cap 0%");
});
