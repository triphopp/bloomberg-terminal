// ENTRY's symbol lookup: what an answer means, whether the form may be saved on
// it, and which answer still counts. The trade is priced off `resolved_symbol`,
// so an answer for a symbol that is no longer the one typed must never be kept.

export interface ResolveMatch {
  resolved_symbol: string;
  market: string;
  currency: string | null;
  name: string;
  exchange: string;
}

export type ResolveState =
  | { status: "idle" | "loading" }
  | { status: "resolved"; picked: ResolveMatch; matches: ResolveMatch[] }
  | { status: "multi"; matches: ResolveMatch[] }
  /** `unasked`: the lookup did not answer, which is not "there is no such symbol". */
  | { status: "none"; override: boolean; unasked?: boolean };

/** Only the newest request counts: `start()` gives a check that turns false as
 *  soon as another one starts or the form moves on (`cancel()`). */
export class LatestOnly {
  private current = 0;

  start(): () => boolean {
    this.current += 1;
    const mine = this.current;
    return () => mine === this.current;
  }

  cancel(): void {
    this.current += 1;
  }
}

/**
 * The state an answer puts the form in. `fromSlip`: the broker printed the exact
 * ticker, so among several listings (MU · MUY · MUU) the one that IS that ticker
 * is taken. Typed symbols still ask.
 */
export function readMatches(
  matches: ResolveMatch[],
  typed: string,
  fromSlip: boolean
): ResolveState {
  if (matches.length === 0) return { status: "none", override: false };
  if (matches.length === 1) return { status: "resolved", picked: matches[0], matches };
  const exact = fromSlip
    ? matches.filter((m) => m.resolved_symbol.toUpperCase() === typed.trim().toUpperCase())
    : [];
  return exact.length === 1
    ? { status: "resolved", picked: exact[0], matches }
    : { status: "multi", matches };
}

export const LOOKUP_PENDING = "Still looking up the symbol — SAVE again once it shows";

/** Why the trade cannot be saved on this lookup, or null when it can. */
export function lookupRefusal(s: ResolveState): string | null {
  switch (s.status) {
    case "resolved":
      return null;
    case "idle":
    case "loading":
      return LOOKUP_PENDING;
    case "multi":
      return "Symbol found on several markets — pick one before saving";
    case "none":
      return s.override
        ? null
        : "Symbol not found on this account's market — press USE AS TYPED to keep it";
  }
}
