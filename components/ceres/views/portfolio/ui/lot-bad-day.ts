import type { components } from "@/lib/api-types.gen";

export type LotCvar = components["schemas"]["RiskLineLot"];

/** What the risk line says about the option lots, for the rows of POSITIONS. */
export interface BadDay {
  /** The close the figures stand on. */
  date: string;
  /** The book's own CVaR95, fraction of NAV. */
  book: number | null;
  /** By the lot's id. */
  lots: Record<string, LotCvar>;
}

const share = (v: number) => `${(v * 100).toFixed(2)}%`;

/** The hover text of a lot's CVaR95. `ofValue` = the loss ÷ what the lot is worth now. */
export function badDayText(
  lot: LotCvar | undefined,
  day: BadDay | undefined,
  { bought, ofValue }: { bought: boolean; ofValue: number | null }
): string {
  if (!day) return "Being worked out, or the risk line did not answer";
  if (lot?.cvar == null)
    return `No figure: not held at the close of ${day.date}, or it could not be priced`;
  const out = [
    `This lot by itself, one day: the average loss of its worst 5% of days, priced again on each of the last 250 — ${share(lot.cvar)} of NAV${bought && ofValue != null ? `, ${share(ofValue)} of its value` : ""}.`,
  ];
  if (lot.part != null) {
    const ofBook = day.book && lot.part > 0 ? `, ${share(lot.part / day.book)} of its CVaR95` : "";
    out.push(
      lot.part >= 0
        ? `On the whole book's bad days it loses ${share(lot.part)} of NAV${ofBook}.`
        : `On the whole book's bad days it makes ${share(-lot.part)} of NAV: it hedges.`
    );
  }
  out.push(
    bought
      ? "Not the most it can lose: held to expiry, that is all of its value."
      : "Not the most it can lose: a sold option can lose far more over several days.",
    `Lots do not add up. Close of ${day.date}.`
  );
  return out.join("\n");
}
