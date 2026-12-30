"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { atom, useAtom } from "jotai";
import { useState } from "react";
import { apiGet } from "../../../lib/api";
import type { Compared, Peers } from "./read";

export type Scope = Peers["scope"];

/** The backend keeps a group for half an hour; asking sooner answers the same. */
const STALE = 15 * 60_000;

/** What the user changed in the group of the same business. */
export interface Edit {
  add: string[];
  drop: string[];
}
const UNTOUCHED: Edit = { add: [], drop: [] };

function usePeers(symbol: string, scope: Scope, { add, drop }: Edit) {
  const asked = new URLSearchParams({ scope });
  if (add.length) asked.set("add", add.join(","));
  if (drop.length) asked.set("drop", drop.join(","));
  return useQuery<Peers>({
    queryKey: ["peers", symbol, asked.toString()],
    queryFn: ({ signal }) =>
      apiGet<Peers>(`/api/peers/${encodeURIComponent(symbol)}?${asked}`, signal),
    staleTime: STALE,
    placeholderData: keepPreviousData,
    // Descriptions are read slowly, one by one: the group fills up meanwhile.
    refetchInterval: ({ state }) => {
      const group = state.data?.group;
      return group && group.unread > 0 && !group.resting ? 6_000 : false;
    },
  });
}

// Kept while the page is open, so a company opened from the table is seen the same way.
const scopeAtom = atom<Scope>("business");

/** The group the company is seen in, the same on OVERVIEW and COMPARE. */
export function useGroup(symbol: string) {
  const [scope, setScope] = useAtom(scopeAtom);
  const [edits, setEdit] = useKept<Edit>(GROUPS, symbol, isEdit);
  const edit = (scope === "business" && edits) || UNTOUCHED;
  return { query: usePeers(symbol, scope, edit), scope, setScope, edit, setEdit };
}

export function useCompared(symbols: readonly string[]) {
  return useQuery<Compared>({
    queryKey: ["peers", "named", symbols],
    queryFn: ({ signal }) =>
      apiGet<Compared>(`/api/peers?symbols=${encodeURIComponent(symbols.join(","))}`, signal),
    enabled: symbols.length > 0,
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

const PICKED = "bloomberg_stock_peers";
const GROUPS = "bloomberg_stock_groups";
/** Beside the company itself. */
export const MOST = 8;

const isNames = (x: unknown): x is string[] =>
  Array.isArray(x) && x.every((s) => typeof s === "string");
const isEdit = (x: unknown): x is Edit =>
  x != null && typeof x === "object" && isNames((x as Edit).add) && isNames((x as Edit).drop);

function stored(key: string): Record<string, unknown> {
  if (typeof window === "undefined") return {};
  try {
    const held: unknown = JSON.parse(localStorage.getItem(key) ?? "{}");
    return held && typeof held === "object" ? (held as Record<string, unknown>) : {};
  } catch {
    return {}; // unreadable = nothing chosen yet
  }
}

/** One value per company in this browser; `null` until the user makes one. */
function useKept<T>(key: string, symbol: string, valid: (x: unknown) => x is T) {
  const read = () => {
    const own = stored(key)[symbol];
    return { symbol, value: valid(own) ? own : null };
  };
  const [held, setHeld] = useState(read);
  // Another company on the same page: its own value, not the last one's.
  const now = held.symbol === symbol ? held : read();
  const save = (value: T | null) => {
    setHeld({ symbol, value });
    const { [symbol]: _, ...rest } = stored(key);
    try {
      localStorage.setItem(key, JSON.stringify(value ? { ...rest, [symbol]: value } : rest));
    } catch {
      // Storage full or switched off: the choice holds until the page is left.
    }
  };
  return [now.value, save] as const;
}

/** The companies the user set beside `symbol`; `null` until they choose, and then the likest stand in. */
export function usePicked(symbol: string) {
  const [picked, save] = useKept(PICKED, symbol, isNames);
  return [picked?.slice(0, MOST) ?? null, save] as const;
}
