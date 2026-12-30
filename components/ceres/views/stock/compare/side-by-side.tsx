"use client";

/** The company beside the ones the user picked, any market, a column each; the group's middle last. */

import { Fragment, type KeyboardEvent, useRef } from "react";
import { SymbolSearchDropdown } from "../../../core/symbol-search-dropdown";
import { useSymbolSearchBox } from "../../../hooks/useSymbolSearchBox";
import { rowForTyped } from "../../../lib/option-search";
import { type SymbolSearchItem, displaySymbol } from "../../../lib/symbol-display";
import { Part } from "../pieces";
import { Letter } from "./ratings";
import { type Peers, bestOf, figure } from "./read";
import { MOST, useCompared } from "./use-peers";

/** A company, by its spelling: no index, future, pair, coin or perpetual. */
const isShare = (item: SymbolSearchItem) => !/[\^=:]|-USD$|\.PERP$/i.test(item.symbol);

export function AddCompany({ onAdd }: { onAdd: (symbol: string) => void }) {
  const search = useSymbolSearchBox(isShare);
  const ref = useRef<HTMLInputElement>(null);
  const enterRow = rowForTyped(search.input, search.rows);
  const add = (item: SymbolSearchItem) => {
    onAdd(item.symbol.toUpperCase());
    search.reset();
    ref.current?.focus();
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (search.onArrow(e)) return;
    if (e.key === "Escape") {
      e.stopPropagation();
      search.reset();
      ref.current?.blur();
    } else if (e.key === "Enter") {
      const row = search.picked() ?? (enterRow == null ? null : search.rows[enterRow]);
      if (row) add(row);
      else if (search.input.trim()) add({ symbol: search.input.trim() });
    }
  };
  return (
    <div className="relative">
      <input
        ref={ref}
        aria-label="Add a company to compare"
        placeholder="+ ADD A COMPANY"
        value={search.input}
        onChange={(e) => {
          search.setInput(e.target.value.toUpperCase());
          search.setOpen(true);
        }}
        onFocus={() => search.setOpen(true)}
        onBlur={search.close}
        onKeyDown={onKeyDown}
        spellCheck={false}
        autoComplete="off"
        className="w-40 border-b border-bb-border-mid bg-transparent text-[11px] text-bb-text outline-none placeholder:text-bb-text-sec"
      />
      <SymbolSearchDropdown
        search={search}
        onPick={(item, e) => {
          e.preventDefault();
          add(item);
        }}
        enterRow={enterRow}
        leftOutNote="FOUND, BUT NOT A COMPANY"
        className="max-w-[80vw]"
      />
    </div>
  );
}

export function SideBySide({
  data,
  peers,
  chosen,
  onAdd,
  onRemove,
  onReset,
  onOpen,
}: {
  data: Peers;
  peers: readonly string[];
  /** The user's own choice; else the nearest in size. */
  chosen: boolean;
  onAdd: (symbol: string) => void;
  onRemove: (symbol: string) => void;
  onReset: () => void;
  onOpen: (symbol: string) => void;
}) {
  const query = useCompared([data.symbol, ...peers]);
  const more = data.nearest.filter((s) => !peers.includes(s));
  const full = peers.length >= MOST;
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-[10px] text-bb-text-sec">
        {full ? <span>{MOST} companies is the most</span> : <AddCompany onAdd={onAdd} />}
        {!full && more.length > 0 && (
          <span className="flex flex-wrap items-center gap-x-3">
            {data.scope === "business" ? "Much alike:" : "Close in size:"}
            {more.map((s) => (
              <button key={s} type="button" className="text-bb-text" onClick={() => onAdd(s)}>
                + {displaySymbol({ symbol: s })}
              </button>
            ))}
          </span>
        )}
        <span className="ml-auto">
          {chosen ? (
            <button type="button" onClick={onReset} title="Back to the companies chosen by the app">
              RESET
            </button>
          ) : (
            `The ${data.scope === "business" ? "most alike" : "nearest in size"}, until you choose`
          )}
        </span>
      </div>
      <Part
        what="The companies"
        query={query}
        empty={{ when: (d) => !d.companies.length, say: "None of these companies has figures" }}
      >
        {({ measures, companies, missing }) => (
          <>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-[11px]">
                <thead>
                  <tr className="border-b border-bb-border-mid align-bottom">
                    <th className="sticky left-0 z-10 bg-bb-bg" />
                    {companies.map((c) => {
                      const own = c.symbol === data.symbol;
                      return (
                        <th key={c.symbol} className="py-1 pl-4 text-right font-normal">
                          <span className="flex items-baseline justify-end gap-2">
                            <button
                              type="button"
                              disabled={own}
                              onClick={() => onOpen(c.symbol)}
                              title={own ? c.name : `Open ${c.name}`}
                              className={`font-bold ${own ? "text-bb-accent" : "text-bb-text"}`}
                            >
                              {displaySymbol(c)}
                            </button>
                            {!own && (
                              <button
                                type="button"
                                onClick={() => onRemove(c.symbol)}
                                aria-label={`Remove ${c.symbol}`}
                                className="text-bb-text-sec"
                              >
                                ✕
                              </button>
                            )}
                          </span>
                          <span className="ml-auto block max-w-[90px] truncate sm:max-w-[130px] text-[9px] text-bb-text-sec">
                            {c.name}
                          </span>
                        </th>
                      );
                    })}
                    <th
                      className="py-1 pl-4 text-right text-[9px] font-normal text-bb-text-sec"
                      title={`The middle company of ${data.group.name}, ${data.group.companies} companies`}
                    >
                      MIDDLE OF
                      <br />
                      {data.group.name.toUpperCase()}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <th className="sticky left-0 z-10 bg-bb-bg pb-0.5 pt-2 text-left text-[9px] font-bold tracking-widest text-bb-text-sec">
                      RATINGS
                    </th>
                  </tr>
                  {data.factors.map((f, i) => (
                    <tr key={f.key} className="border-b border-bb-border/60">
                      <th
                        title={f.says}
                        className="sticky left-0 z-10 bg-bb-bg py-1 pr-3 text-left font-normal text-bb-text-sec"
                      >
                        {f.label}
                      </th>
                      {companies.map((c) => (
                        <td key={c.symbol} className="whitespace-nowrap py-1 pl-4 text-right">
                          <Letter
                            score={data.companies.find((o) => o.symbol === c.symbol)?.ratings[i]}
                          />
                        </td>
                      ))}
                      <td />
                    </tr>
                  ))}
                  {measures.map((m, i) => {
                    const values = companies.map((c) => c.values[i]);
                    if (values.every((v) => v == null)) return null;
                    const best = bestOf(m, values);
                    // The first of its group that is shown carries the group's name.
                    const first = !measures.some(
                      (o, j) =>
                        j < i && o.group === m.group && companies.some((c) => c.values[j] != null)
                    );
                    const middle = data.standing[i];
                    return (
                      <Fragment key={m.key}>
                        {first && (
                          <tr>
                            <th className="sticky left-0 z-10 bg-bb-bg pb-0.5 pt-3 text-left text-[9px] font-bold tracking-widest text-bb-text-sec">
                              {m.group}
                            </th>
                          </tr>
                        )}
                        <tr className="border-b border-bb-border/60">
                          <th
                            title={m.says || undefined}
                            className="sticky left-0 z-10 bg-bb-bg py-1 pr-3 text-left font-normal text-bb-text-sec"
                          >
                            {m.label}
                          </th>
                          {values.map((v, k) => (
                            <td
                              key={companies[k].symbol}
                              className={`whitespace-nowrap py-1 pl-4 text-right ${best.includes(k) ? "font-bold text-bb-up-soft" : ""}`}
                            >
                              {figure(m, v, companies[k])}
                            </td>
                          ))}
                          <td className="whitespace-nowrap py-1 pl-4 text-right text-bb-text-sec">
                            {figure(m, middle?.middle, companies[0])}
                          </td>
                        </tr>
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="text-[9px] text-bb-text-sec">
              Green = the best of the row. Market value is in the currency the share trades in,
              revenue in that of its statements. Ratings are places in the group on screen: a
              company outside it has none.
              {missing.length > 0 && ` No figures for ${missing.join(", ")}.`}
            </p>
          </>
        )}
      </Part>
    </div>
  );
}
