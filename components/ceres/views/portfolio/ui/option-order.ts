/** Shared by PORT → POSITIONS (DERIVATIVES) and PORT → OPTIONS. Pure. */

/** Header cells whose column is text (left-aligned); every other column holds
 *  a number and is right-aligned, like its cells. */
export const LEFT_HEADERS = new Set(["Underlying", "Type", ""]);

interface CostOrdered {
  cost_basis_usd: number | null | undefined;
  underlying: string;
  expiry: string;
  strike: number;
}

/** Cost basis (USD) high → low — what was put in, not what it is worth now;
 *  ties by underlying, expiry, strike. */
export function byCostDesc(a: CostOrdered, b: CostOrdered): number {
  return (
    Math.abs(b.cost_basis_usd ?? 0) - Math.abs(a.cost_basis_usd ?? 0) ||
    a.underlying.localeCompare(b.underlying) ||
    a.expiry.localeCompare(b.expiry) ||
    a.strike - b.strike
  );
}
