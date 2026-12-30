import { atom } from "jotai";

// Watchlist state atoms
export const isWatchlistOpenAtom = atom(false);
export const watchlistsAtom = atom<Array<{ name: string; indices: string[] }>>([]);
export const activeWatchlistAtom = atom<string | null>(null);

// Derived atoms for watchlist operations
export const addWatchlistAtom = atom(
  (get) => get(watchlistsAtom),
  (get, set, newWatchlist: { name: string; indices: string[] }) => {
    set(watchlistsAtom, [...get(watchlistsAtom), newWatchlist]);
    set(activeWatchlistAtom, newWatchlist.name);
  }
);
