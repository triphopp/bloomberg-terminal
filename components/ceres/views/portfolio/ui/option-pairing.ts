/**
 * Where an option lot is shown on PORT → POSITIONS (2026-12-24): under the stock
 * it stands on when the same account holds that stock, else in rows above the
 * accounts. Placement only — every figure comes from the book engine
 * (backend/book_core.py). Pure; tests: `npm run test:views`.
 */

interface StockRow {
  rowKey: string;
  account_id: string;
  symbol: string;
  yf_symbol?: string | null;
}

interface UnderlyingLot {
  account_id: string;
  underlying: string;
}

/** The provider symbol in upper case: the key the engine nets a holding by. */
export function exposureKey(row: { symbol: string; yf_symbol?: string | null }): string {
  return (row.yf_symbol || row.symbol).trim().toUpperCase();
}

/**
 * Cut the lots into those with their stock in the same account (`paired`, by the
 * stock's rowKey) and the rest (`alone`). Each lot lands in exactly one place: an
 * account holding the stock in two sub-ports has two rows, and the first takes it,
 * because an option carries no sub-port.
 */
export function pairOptions<L extends UnderlyingLot>(
  rows: StockRow[],
  lots: L[]
): { paired: Map<string, L[]>; alone: L[] } {
  const rowOf = new Map<string, string>();
  for (const r of rows) {
    const key = `${r.account_id}::${exposureKey(r)}`;
    if (!rowOf.has(key)) rowOf.set(key, r.rowKey);
  }
  const paired = new Map<string, L[]>();
  const alone: L[] = [];
  for (const lot of lots) {
    const row = rowOf.get(`${lot.account_id}::${lot.underlying.trim().toUpperCase()}`);
    if (row == null) {
      alone.push(lot);
      continue;
    }
    const held = paired.get(row);
    if (held) held.push(lot);
    else paired.set(row, [lot]);
  }
  return { paired, alone };
}

/** The symbol the book leans on most, long or short: its stock and options netted
 *  by the engine. null with nothing held. */
export function heaviest<E extends { net: number }>(exposure: E[] | undefined): E | null {
  let top: E | null = null;
  for (const e of exposure ?? []) {
    if (!top || Math.abs(e.net) > Math.abs(top.net)) top = e;
  }
  return top;
}
