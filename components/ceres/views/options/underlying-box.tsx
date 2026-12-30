"use client";

/**
 * OPT's symbol box: shows the underlying on screen, searches like MKT's SYMBOL <GO>
 * while typing (2026-12-27). Only Enter or a row changes the symbol — Esc, or leaving
 * the box half-typed ("MS" of MSFT), puts back what was there.
 */

import { type KeyboardEvent, useRef, useState } from "react";
import { SymbolSearchDropdown } from "../../core/symbol-search-dropdown";
import { useSymbolSearchBox } from "../../hooks/useSymbolSearchBox";
import { canHaveOptions, rowForTyped, standInFor } from "../../lib/option-search";
import { recordSearchHit } from "../../lib/search-stats";
import { type SymbolSearchItem, displayName, displaySymbol } from "../../lib/symbol-display";

const fundNote = (item: SymbolSearchItem) => {
  const fund = standInFor(item.symbol);
  return fund ? `→ ${fund}` : null;
};

export function UnderlyingBox({
  picked,
  onPick,
}: {
  picked: string;
  onPick: (symbol: string) => void;
}) {
  const search = useSymbolSearchBox(canHaveOptions);
  // The box shows the symbol in use until something is typed; an emptied box stays empty.
  const [typing, setTyping] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  const enterRow = rowForTyped(search.input, search.rows);

  const leave = () => {
    setTyping(false);
    search.reset();
  };
  const open = (symbol: string, name: string) => {
    search.addRecent(symbol, name || displaySymbol({ symbol }));
    recordSearchHit(symbol);
    if (symbol !== picked) onPick(symbol);
    leave();
    ref.current?.blur();
  };
  const openRow = (item: SymbolSearchItem) => open(item.symbol, displayName(item));

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (search.onArrow(e)) return;
    if (e.key === "Escape") {
      // Esc leaves the box; it must not also leave the view.
      e.stopPropagation();
      leave();
      ref.current?.blur();
    } else if (e.key === "Enter") {
      const row = search.picked() ?? (enterRow == null ? null : search.rows[enterRow]);
      const text = search.input.trim();
      if (row) openRow(row);
      // Rows were found and none can have options: the list says so, nothing opens.
      else if (text && search.leftOut === 0) open(text, "");
    }
  };

  return (
    <div className="relative">
      <input
        ref={ref}
        aria-label="Underlying symbol"
        title="Type a ticker or a company name"
        value={typing ? search.input : picked}
        onChange={(e) => {
          setTyping(true);
          search.setInput(e.target.value.toUpperCase());
          search.setOpen(true);
        }}
        onFocus={(e) => {
          e.target.select();
          search.setOpen(true);
        }}
        onBlur={leave}
        onKeyDown={onKeyDown}
        spellCheck={false}
        autoComplete="off"
        className="w-24 focus:w-40 transition-[width] bg-transparent outline-none font-bold text-[12px] border-b border-bb-border text-bb-text"
      />
      <SymbolSearchDropdown
        search={search}
        onPick={openRow}
        enterRow={enterRow}
        rowNote={fundNote}
        leftOutNote="FOUND, BUT NONE WITH US-LISTED OPTIONS"
        className="max-w-[calc(100vw-5rem)]"
      />
    </div>
  );
}
