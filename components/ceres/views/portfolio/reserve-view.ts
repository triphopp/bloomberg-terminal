// The jar the loan instalments are paid from (PORT → CASH → Reserve): how the page reads
// the server's answer (backend/cash_reserve.py). No amount of the reserve is worked out here.

import type { components } from "@/lib/api-types.gen";
import { displaySymbol } from "../../lib/symbol-display.ts";

export type Reserve = components["schemas"]["ReserveOut"];
export type ReserveMove = Reserve["moves"][number];
export type ReserveProfit = Reserve["profits"][number];

/** Parts of a profit offered for the jar, in percent. */
export const PARTS = [10, 25, 50, 100] as const;

/** A part of a profit in baht, never a satang more than it. */
export const partOf = (profit: number, percent: number): number =>
  Math.floor(Math.round(profit * 100) * (percent / 100) + 1e-6) / 100;

/** What the jar is enough for, in words; null when nothing has to be paid. */
export function enoughFor(r: Pick<Reserve, "covers" | "payments">): string | null {
  if (!r.payments) return null;
  if (r.covers >= r.payments)
    return r.payments === 1 ? "enough for the payment" : `enough for all ${r.payments} payments`;
  if (!r.covers) return "not enough for the next payment";
  return `enough for ${r.covers} of the next ${r.payments} payments`;
}

/** How full the jar is in whole percent, 100 only when it is; null = nothing is needed. */
export function percentFull(r: Pick<Reserve, "needed" | "set_aside">): number | null {
  if (r.needed <= 0) return null;
  return Math.min(100, Math.max(0, Math.floor((r.set_aside / r.needed) * 100)));
}

/** A share of the book as the page names it. */
export const shareName = (symbol: string): string => displaySymbol({ symbol });

/** A part of the jar: cash (id "") or one share. */
export interface Layer {
  id: string;
  name: string;
  amount: number;
  /** Which colour: the place keeps it while others empty. */
  colour: number;
}

type Kept = Pick<Reserve, "in_cash" | "holdings"> & {
  moves: readonly Pick<ReserveMove, "held_in" | "kind">[];
};

/** The shares in the order they were first put in — the order a payment takes them. */
const sharesUsed = (r: Kept): string[] => [
  ...new Set(r.moves.filter((m) => m.kind === "SET_ASIDE" && m.held_in).map((m) => m.held_in)),
];

/** What the jar is kept in, the bottom layer first; from the third share on as one. */
export function jarLayers(r: Kept): Layer[] {
  const inShare = new Map(r.holdings.map((h) => [h.symbol, h.amount]));
  const used = sharesUsed(r);
  const amounts = (symbols: string[]) => symbols.reduce((t, s) => t + (inShare.get(s) ?? 0), 0);
  return [
    { id: "", name: "Cash", amount: r.in_cash, colour: 0 },
    ...used
      .slice(0, 2)
      .map((s, i) => ({ id: s, name: shareName(s), amount: amounts([s]), colour: i + 1 })),
    {
      id: "others",
      name: used.slice(2).map(shareName).join(", "),
      amount: amounts(used.slice(2)),
      colour: 3,
    },
  ].filter((l) => l.amount > 0);
}

/** What has to be sold before the jar can pay this much; null = its cash is enough. */
export function sellFirst(r: Kept, amount: number): { name: string; amount: number }[] | null {
  let rest = Math.round((amount - r.in_cash) * 100);
  const out: { name: string; amount: number }[] = [];
  for (const symbol of sharesUsed(r)) {
    const held = Math.round((r.holdings.find((h) => h.symbol === symbol)?.amount ?? 0) * 100);
    const part = Math.min(rest, held);
    if (part > 0) out.push({ name: shareName(symbol), amount: part / 100 });
    rest -= Math.max(part, 0);
  }
  return out.length ? out : null;
}

/** The part of one share that is in the jar, over every account of the book. */
export interface KeptPart {
  amount: number;
  /** Of what is held, whole percent, at least 1. */
  percent: number;
  units: number;
  unitsLeft: number;
}

export function keptParts(r: Pick<Reserve, "holdings">): Map<string, KeptPart> {
  return new Map(
    r.holdings
      .filter((h) => h.amount > 0)
      .map((h) => {
        const share = h.units / (h.units + h.units_left || 1);
        return [
          h.symbol,
          {
            amount: h.amount,
            percent: Math.max(1, Math.round(share * 100)),
            units: h.units,
            unitsLeft: h.units_left,
          },
        ];
      })
  );
}

/** Units of a sale that would come out of the part in the jar. */
export const soldFromJar = (kept: KeptPart, sold: number): number =>
  Math.max(0, Math.min(kept.units, sold - kept.unitsLeft));
