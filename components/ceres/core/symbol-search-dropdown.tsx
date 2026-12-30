"use client";

/**
 * The list under a symbol box: RECENT while it is empty, the search's rows while
 * typing. One look for MKT and OPT; state in `hooks/useSymbolSearchBox.ts`.
 * Sits in a `relative` parent. Rows are `data-frame`: the marked row is its fill,
 * which the app-wide text-only button rule would strip.
 */

import { Loader2 } from "lucide-react";
import { type MouseEvent, type ReactNode, useEffect, useRef } from "react";
import type { SymbolSearchBox } from "../hooks/useSymbolSearchBox";
import { type SymbolSearchItem, displayName, displaySymbol } from "../lib/symbol-display";

const HEAD =
  "flex items-center justify-between px-2 py-0.5 border-b border-bb-border bg-bb-surface text-[8px] text-bb-text-sec";

function Row({
  item,
  name,
  marked,
  right,
  onEnter,
  onPick,
}: {
  item: SymbolSearchItem;
  name: string;
  marked: boolean;
  right: ReactNode;
  onEnter: () => void;
  onPick: (e: MouseEvent) => void;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (marked) ref.current?.scrollIntoView({ block: "nearest" });
  }, [marked]);
  return (
    <button
      ref={ref}
      type="button"
      data-frame
      data-marked={marked || undefined}
      className={`w-full text-left px-2 py-1 text-[10px] flex items-center gap-2 border-b border-bb-border text-bb-text ${marked ? "bg-bb-selected" : ""}`}
      onMouseEnter={onEnter}
      onMouseDown={onPick}
    >
      <span
        className="font-bold font-mono min-w-16 max-w-[50%] truncate shrink-0 text-bb-accent"
        title={item.symbol}
      >
        {displaySymbol(item)}
      </span>
      <span className="truncate flex-1">{name}</span>
      <span className="ml-auto shrink-0 text-[9px] text-bb-text-sec">{right}</span>
    </button>
  );
}

export function SymbolSearchDropdown({
  search,
  onPick,
  enterRow = null,
  rowNote,
  leftOutNote,
  onClearRecent,
  className = "max-w-full",
}: {
  search: SymbolSearchBox;
  onPick: (item: SymbolSearchItem, e: MouseEvent) => void;
  /** Row that Enter opens while none is picked — marked like a picked one. */
  enterRow?: number | null;
  /** Said beside a row in place of its exchange. */
  rowNote?: (item: SymbolSearchItem) => string | null;
  /** Said when rows were found but every one was left out. */
  leftOutNote?: string;
  /** Shows CLR in the RECENT head. */
  onClearRecent?: () => void;
  /** Width limit; default = no wider than the parent. */
  className?: string;
}) {
  const { input, query, rows, recent, loading, index, setIndex, leftOut } = search;
  if (!search.open) return null;
  const typing = input.length > 0;
  const empty = typing && !loading && rows.length === 0 && (leftOut > 0 || query.length > 0);
  if (!(typing ? rows.length > 0 || loading || empty : recent.length > 0)) return null;
  const marked = index >= 0 ? index : typing ? (enterRow ?? -1) : -1;

  return (
    <div
      // Keeps the box focused while the list's scrollbar is dragged.
      onMouseDown={(e) => e.preventDefault()}
      className={`absolute top-full left-0 z-50 w-80 ${className} border border-t-0 border-bb-border-mid bg-bb-surface-deep shadow-xl font-mono`}
    >
      {!typing && (
        <>
          <div className={HEAD}>
            <span className="font-bold tracking-widest">RECENT</span>
            {onClearRecent && (
              <button type="button" className="hover:opacity-70" onMouseDown={onClearRecent}>
                CLR
              </button>
            )}
          </div>
          <div>
            {recent.map((r, i) => {
              const item = { symbol: r.symbol, shortname: r.name };
              return (
                <Row
                  key={r.symbol}
                  item={{ symbol: r.symbol }}
                  name={r.name !== r.symbol ? r.name : ""}
                  marked={marked === i}
                  right={rowNote?.(item) ?? "↩"}
                  onEnter={() => setIndex(i)}
                  onPick={(e) => onPick(item, e)}
                />
              );
            })}
          </div>
        </>
      )}

      {typing && loading && rows.length === 0 && (
        <div className="px-2 py-2 flex items-center gap-1.5 text-[10px] text-bb-text-sec">
          <Loader2 className="h-3 w-3 animate-spin" />
          SEARCHING...
        </div>
      )}

      {empty && (
        <div className="px-2 py-2 text-[10px] text-bb-text-sec">
          {leftOut > 0 && leftOutNote ? leftOutNote : `NO RESULTS FOR "${query}"`}
        </div>
      )}

      {typing && rows.length > 0 && (
        <>
          <div className={HEAD}>
            <span className="font-bold tracking-widest">RESULTS ({rows.length})</span>
          </div>
          <div className="max-h-48 overflow-y-auto">
            {rows.map((item, i) => (
              <Row
                key={item.symbol}
                item={item}
                name={displayName(item)}
                marked={marked === i}
                right={rowNote?.(item) ?? item.exchDisp}
                onEnter={() => setIndex(i)}
                onPick={(e) => onPick(item, e)}
              />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
