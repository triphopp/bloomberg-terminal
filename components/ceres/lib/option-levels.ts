/**
 * Chart → K/BE — the strikes and expiry breakevens of the options we hold on the
 * chart's symbol, each with how far the price is from it (pure, no React),
 * tested in `__tests__/option-levels.test.ts`.
 *
 * Input = open lots as `/api/options/positions/list` returns them (the personal
 * book; `quantity` is signed, what is still open). A breakeven is per CONTRACT
 * (the user's choice, 2026-12-10): the price at expiry where that one contract —
 * its lots averaged by size — nets to zero, premium and opening fees included
 * (call K + premium, put K − premium). Each position is read on its own, so a
 * spread shows each leg's BE, not the spread's. Solved by the same exact
 * segment solver as `expiryBreakevens` (straight between strikes). Context for
 * watching a position — never a signal.
 */

export interface OpenOptionLot {
  underlying: string;
  expiry: string; // YYYY-MM-DD
  strike: number;
  option_type: "call" | "put" | string;
  multiplier?: number | null;
  entry_price?: number | null;
  entry_fees?: number | null;
  quantity: number; // signed, still open
  quantity_opened?: number | null;
}

export interface OptionLevel {
  kind: "strike" | "breakeven";
  price: number;
  /** Short tag for the line, e.g. `K C+2 19DEC` or `BE C+2 250 19DEC`. */
  label: string;
  expiries: string[];
  /** (price ÷ spot − 1) × 100; null without a spot. */
  distancePct: number | null;
}

interface Leg {
  strike: number;
  call: boolean;
  qty: number; // signed contracts
  mult: number;
  premium: number; // per share
  fees: number; // $ for the open part
}

const MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];

/** `2026-12-19` → `19DEC` (`19DEC27` when not this year). */
export function shortExpiry(expiry: string, thisYear?: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(expiry);
  if (!m) return expiry;
  const tag = `${Number(m[3])}${MONTHS[Number(m[2]) - 1] ?? m[2]}`;
  return thisYear != null && Number(m[1]) !== thisYear ? `${tag}${m[1].slice(2)}` : tag;
}

const valueAt = (legs: Leg[], s: number) =>
  legs.reduce((acc, l) => {
    const intrinsic = l.call ? Math.max(s - l.strike, 0) : Math.max(l.strike - s, 0);
    return acc + (intrinsic - l.premium) * l.qty * l.mult - l.fees;
  }, 0);

/** Prices at expiry where the legs net to zero, ascending. */
export function expiryBreakevens(legs: Leg[]): number[] {
  if (!legs.length) return [];
  const kinks = [...new Set(legs.map((l) => l.strike).filter((k) => k > 0))].sort((a, b) => a - b);
  const pts = [0, ...kinks];
  const out: number[] = [];
  const push = (p: number) => {
    if (p > 0 && Number.isFinite(p) && !out.some((q) => Math.abs(q - p) < 1e-9)) out.push(p);
  };
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i];
    const b = pts[i + 1];
    const fa = valueAt(legs, a);
    const fb = valueAt(legs, b);
    if (fa === 0 && i > 0) push(a);
    if (fa * fb < 0) push(a + (b - a) * (fa / (fa - fb)));
  }
  // Past the top strike the payoff is a straight line with the calls' net slope.
  const top = pts[pts.length - 1];
  const fTop = valueAt(legs, top);
  if (fTop === 0 && top > 0) push(top);
  const slope = legs.filter((l) => l.call).reduce((a, l) => a + l.qty * l.mult, 0);
  if (slope !== 0 && fTop !== 0 && Math.sign(fTop) !== Math.sign(slope)) push(top - fTop / slope);
  return out.sort((a, b) => a - b);
}

function toLeg(l: OpenOptionLot): Leg | null {
  const strike = Number(l.strike);
  const qty = Number(l.quantity);
  const premium = Number(l.entry_price);
  if (!(strike > 0) || !qty || !Number.isFinite(premium)) return null;
  const mult = Number(l.multiplier) > 0 ? Number(l.multiplier) : 100;
  const opened = Number(l.quantity_opened);
  const fees =
    Number(l.entry_fees) > 0 && opened > 0 ? (Number(l.entry_fees) * Math.abs(qty)) / opened : 0;
  return { strike, call: String(l.option_type).toLowerCase() === "call", qty, mult, premium, fees };
}

const fmtQty = (q: number) => {
  const a = Math.abs(q);
  return `${q < 0 ? "−" : "+"}${Number.isInteger(a) ? a : Number(a.toFixed(4))}`;
};

/** The open lots on one symbol, expired but never closed ones included. */
export function openLotsOn(lots: readonly OpenOptionLot[], symbol: string): OpenOptionLot[] {
  const sym = symbol.trim().toUpperCase();
  return lots.filter(
    (l) =>
      String(l.underlying ?? "")
        .trim()
        .toUpperCase() === sym && Number(l.quantity) !== 0
  );
}

/**
 * Lines for one symbol. `today` (YYYY-MM-DD) drops contracts already past
 * expiry that were never closed in the book — they have no level left to reach.
 */
export function buildOptionLevels(
  lots: OpenOptionLot[],
  symbol: string,
  spot: number | null,
  today?: string
): OptionLevel[] {
  const year = today ? Number(today.slice(0, 4)) : undefined;
  const mine = openLotsOn(lots, symbol).filter((l) => !today || String(l.expiry) >= today);
  const dist = (p: number) => (spot && spot > 0 ? (p / spot - 1) * 100 : null);

  // Net contracts per (expiry, strike, type) — two lots of one contract are one
  // position; its legs are kept for that contract's own breakeven.
  const net = new Map<
    string,
    { expiry: string; strike: number; call: boolean; qty: number; legs: Leg[] }
  >();
  for (const l of mine) {
    const leg = toLeg(l);
    if (!leg) continue;
    const key = `${l.expiry}|${leg.strike}|${leg.call ? "C" : "P"}`;
    const n = net.get(key) ?? {
      expiry: String(l.expiry),
      strike: leg.strike,
      call: leg.call,
      qty: 0,
      legs: [],
    };
    n.qty += leg.qty;
    n.legs.push(leg);
    net.set(key, n);
  }

  // One strike line per price; the contracts on it named together.
  const strikes = new Map<number, { tags: string[]; expiries: string[] }>();
  for (const n of [...net.values()].sort((a, b) => a.expiry.localeCompare(b.expiry))) {
    if (Math.abs(n.qty) < 1e-9) continue;
    const s = strikes.get(n.strike) ?? { tags: [], expiries: [] };
    s.tags.push(`${n.call ? "C" : "P"}${fmtQty(n.qty)} ${shortExpiry(n.expiry, year)}`);
    if (!s.expiries.includes(n.expiry)) s.expiries.push(n.expiry);
    strikes.set(n.strike, s);
  }
  const out: OptionLevel[] = [...strikes].map(([k, s]) => ({
    kind: "strike",
    price: k,
    label: `K ${s.tags.join("/")}`,
    expiries: s.expiries,
    distancePct: dist(k),
  }));

  // One BE per contract: its own premium (lots averaged by size) + opening fees —
  // each position read on its own, not as part of a spread.
  for (const n of [...net.values()].sort(
    (a, b) => a.expiry.localeCompare(b.expiry) || a.strike - b.strike
  )) {
    if (Math.abs(n.qty) < 1e-9) continue;
    for (const be of expiryBreakevens(n.legs)) {
      out.push({
        kind: "breakeven",
        price: Number(be.toFixed(4)),
        label: `BE ${n.call ? "C" : "P"}${fmtQty(n.qty)} ${n.strike} ${shortExpiry(n.expiry, year)}`,
        expiries: [n.expiry],
        distancePct: dist(be),
      });
    }
  }
  return out.sort((a, b) => b.price - a.price);
}

/** `+3.4%` / `−1.2%`; one decimal, the line's title changes only that often. */
export function fmtDistance(pct: number | null): string {
  if (pct == null || !Number.isFinite(pct)) return "";
  const r = Math.round(pct * 10) / 10;
  return `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r).toFixed(1)}%`;
}
