/**
 * RECENT of the symbol boxes: the last symbols opened from MKT or OPT, newest first,
 * one list for both. The key is the one MKT has always written.
 */

export interface RecentSymbol {
  symbol: string;
  name: string;
}

const KEY = "bloomberg_chart_recent";
const MOST = 8;

export function withRecent(list: readonly RecentSymbol[], add: RecentSymbol): RecentSymbol[] {
  return [add, ...list.filter((r) => r.symbol !== add.symbol)].slice(0, MOST);
}

export function readRecent(): RecentSymbol[] {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(saved) ? saved : [];
  } catch {
    return [];
  }
}

export function writeRecent(list: readonly RecentSymbol[]): void {
  try {
    if (list.length) localStorage.setItem(KEY, JSON.stringify(list));
    else localStorage.removeItem(KEY);
  } catch {
    /* a full or blocked storage only loses the list */
  }
}
