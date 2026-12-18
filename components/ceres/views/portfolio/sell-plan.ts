// Which lots a sale is filled from. The whole order goes to `/sell-lots` in one
// request, so it is booked completely or not at all.

export interface SellLine {
  trade_id: string;
  /** 0 = the whole lot. */
  sell_volume: number;
  /** What the lot held on screen: the server refuses the order when it no
   *  longer does, so sending it again can never sell twice. */
  held_volume: number;
}

/** Below this a remainder is float noise, not shares (the backend's own step). */
const EPS = 1e-8;

/** Lots in the order given, each used up before the next; null = sell everything. */
export function sellPlan(
  lots: readonly { id: string; volume: number }[],
  volume: number | null
): SellLine[] {
  const out: SellLine[] = [];
  let left = volume ?? Number.POSITIVE_INFINITY;
  for (const lot of lots) {
    if (left <= EPS) break;
    const take = Math.min(left, lot.volume);
    out.push({
      trade_id: lot.id,
      sell_volume: take >= lot.volume - EPS ? 0 : take,
      held_volume: lot.volume,
    });
    left -= take;
  }
  return out;
}
