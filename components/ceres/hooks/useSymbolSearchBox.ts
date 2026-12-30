"use client";

/**
 * The state behind a symbol box with a list under it — MKT's SYMBOL <GO> and OPT's
 * underlying (2026-12-27). The box itself and what opening a symbol does stay with the
 * view; the list is `core/symbol-search-dropdown.tsx`.
 */

import { type KeyboardEvent, useCallback, useEffect, useMemo, useState } from "react";
import { type RecentSymbol, readRecent, withRecent, writeRecent } from "../lib/recent-symbols";
import type { SymbolSearchItem } from "../lib/symbol-display";
import { useStockSearch } from "./useStockData";

export interface SymbolSearchBox {
  input: string;
  setInput: (text: string) => void;
  /** `input` once typing pauses — the text the full answer is for. */
  query: string;
  open: boolean;
  setOpen: (open: boolean) => void;
  /** Row picked with ↑ ↓ or the mouse, −1 = none. */
  index: number;
  setIndex: (index: number) => void;
  rows: SymbolSearchItem[];
  /** Rows found but left out by `accept`. */
  leftOut: number;
  loading: boolean;
  recent: RecentSymbol[];
  addRecent: (symbol: string, name: string) => void;
  clearRecent: () => void;
  /** Shut the list; the text stays. */
  close: () => void;
  /** Shut the list and empty the box. */
  reset: () => void;
  /** ↑ ↓ move in the list. True when the key was one of them. */
  onArrow: (e: KeyboardEvent) => boolean;
  /** The row or recent symbol picked with ↑ ↓ or the mouse. */
  picked: () => SymbolSearchItem | null;
}

/** `accept` must keep its identity between renders (a module function). */
export function useSymbolSearchBox(accept?: (item: SymbolSearchItem) => boolean): SymbolSearchBox {
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(-1);
  const [allRecent, setRecent] = useState<RecentSymbol[]>(() =>
    typeof window === "undefined" ? [] : readRecent()
  );

  useEffect(() => {
    setIndex(-1);
    if (input.length >= 1) {
      const t = setTimeout(() => setQuery(input), 300);
      return () => clearTimeout(t);
    }
    setQuery("");
  }, [input]);

  const { data, isLoading } = useStockSearch(query, input);
  const found = data as SymbolSearchItem[] | undefined;
  const rows = useMemo(() => {
    const all = input ? (found ?? []) : [];
    return accept ? all.filter(accept) : all;
  }, [found, input, accept]);
  const recent = useMemo(
    () => (accept ? allRecent.filter(accept) : allRecent),
    [allRecent, accept]
  );

  const addRecent = useCallback((symbol: string, name: string) => {
    setRecent((prev) => {
      const next = withRecent(prev, { symbol, name });
      writeRecent(next);
      return next;
    });
  }, []);
  const clearRecent = useCallback(() => {
    setRecent([]);
    writeRecent([]);
  }, []);
  const close = useCallback(() => {
    setOpen(false);
    setIndex(-1);
  }, []);
  const reset = useCallback(() => {
    setInput("");
    setQuery("");
    setOpen(false);
    setIndex(-1);
  }, []);

  const count = input ? rows.length : recent.length;
  const onArrow = (e: KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return false;
    e.preventDefault();
    setIndex((i) => (e.key === "ArrowDown" ? Math.min(i + 1, count - 1) : Math.max(i - 1, -1)));
    return true;
  };
  const picked = () => {
    if (index < 0) return null;
    if (input) return rows[index] ?? null;
    const r = recent[index];
    return r ? { symbol: r.symbol, shortname: r.name } : null;
  };

  return {
    input,
    setInput,
    query,
    open,
    setOpen,
    index,
    setIndex,
    rows,
    leftOut: input ? (found?.length ?? 0) - rows.length : 0,
    loading: isLoading,
    recent,
    addRecent,
    clearRecent,
    close,
    reset,
    onArrow,
    picked,
  };
}
