"use client";

/** Every company of the group, sorted by any figure; the company on screen and the middle stay on top. */

import { type ReactNode, useMemo, useState } from "react";
import { displaySymbol } from "../../../lib/symbol-display";
import { Choices } from "../pieces";
import { Letter } from "./ratings";
import { type Company, type Peers, figure, sorted } from "./read";

const FIRST = 60;
/** Further down than this it is off the first screen, and is said on top too. */
const IN_SIGHT = 15;
const RATINGS = "RATINGS";

interface Column {
  key: string;
  label: string;
  says: string;
  /** The good end is the low one: sorted from there first. */
  low: boolean;
  of: (c: Company) => number | null | undefined;
  show: (c: Company) => ReactNode;
  middle: ReactNode;
}

export function AllCompanies({
  data,
  peers,
  onAdd,
  onOpen,
}: {
  data: Peers;
  peers: readonly string[];
  onAdd: (symbol: string) => void;
  onOpen: (symbol: string) => void;
}) {
  const { measures, companies, standing, symbol } = data;
  const groups = [RATINGS, ...new Set(measures.map((m) => m.group))].filter((g) => g !== "SIZE");
  const [group, setGroup] = useState(groups[0]);
  const [by, setBy] = useState({ key: measures[0].key, up: false });
  const [whole, setWhole] = useState(false);
  const own = companies.find((c) => c.symbol === symbol);
  const figures = measures.map<Column>((m, i) => ({
    key: m.key,
    label: m.label,
    says: m.says,
    low: m.better === "low",
    of: (c) => c.values[i],
    show: (c) => figure(m, c.values[i], c),
    middle: figure(m, standing[i].middle, own),
  }));
  const rated = data.factors.map<Column>((f, i) => ({
    key: f.key,
    label: f.label,
    says: f.says,
    low: false,
    of: (c) => c.ratings[i],
    show: (c) => <Letter score={c.ratings[i]} />,
    middle: "",
  }));
  const columns = [
    figures[0],
    ...(group === RATINGS
      ? rated
      : figures.filter((_, i) => i > 0 && measures[i].group === group && standing[i].n > 0)),
  ];
  const rows = useMemo(() => {
    const rating = data.factors.findIndex((f) => f.key === by.key);
    const index = measures.findIndex((m) => m.key === by.key);
    return sorted(companies, (c) => (rating >= 0 ? c.ratings[rating] : c.values[index]), by.up);
  }, [companies, data.factors, measures, by]);
  const nth = rows.findIndex((c) => c.symbol === symbol) + 1;
  const shown = whole ? rows : rows.slice(0, FIRST);

  const sortBy = ({ key, low }: Column) =>
    // The good end first: the lowest P/E, the highest margin.
    setBy((was) => ({ key, up: was.key === key ? !was.up : low }));

  const line = (c: Company, n: number, where = "") => (
    <tr
      key={where + c.symbol}
      className={`border-b border-bb-border/60 ${c.symbol === symbol ? "bg-bb-selected" : ""}`}
    >
      <td className="py-1 pr-2 text-right text-[9px] text-bb-text-sec">{n}</td>
      <td className="max-w-[260px] py-1 pr-3">
        <span className="flex items-baseline gap-2">
          <button
            type="button"
            disabled={c.symbol === symbol}
            onClick={() => onOpen(c.symbol)}
            title={c.symbol === symbol ? undefined : `Open ${c.name}`}
            className={`font-bold ${c.symbol === symbol ? "text-bb-accent" : "text-bb-text"}`}
          >
            {displaySymbol(c)}
          </button>
          <span className="truncate text-[10px] text-bb-text-sec">{c.name}</span>
        </span>
      </td>
      {columns.map((col) => (
        <td key={col.key} className="whitespace-nowrap py-1 pl-4 text-right">
          {col.show(c)}
        </td>
      ))}
      <td className="py-1 pl-3 text-right">
        {c.symbol !== symbol && !peers.includes(c.symbol) && (
          <button
            type="button"
            title={`Set ${c.symbol} beside ${symbol}`}
            aria-label={`Set ${c.symbol} beside ${symbol}`}
            onClick={() => onAdd(c.symbol)}
            className="text-bb-text-sec"
          >
            +
          </button>
        )}
      </td>
    </tr>
  );

  return (
    <div className="flex flex-col gap-3">
      <Choices options={groups.map((g) => [g, g] as const)} value={group} onChange={setGroup} />
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[11px]">
          <thead>
            <tr className="border-b border-bb-border-mid align-bottom text-[9px] text-bb-text-sec">
              <th />
              <th className="py-1 text-left font-normal">{companies.length} COMPANIES</th>
              {columns.map((col) => (
                <th
                  key={col.key}
                  aria-sort={by.key === col.key ? (by.up ? "ascending" : "descending") : undefined}
                  className="py-1 pl-4 text-right font-normal"
                >
                  <button
                    type="button"
                    aria-pressed={by.key === col.key}
                    title={col.says || undefined}
                    onClick={() => sortBy(col)}
                    className={by.key === col.key ? "text-bb-accent" : ""}
                  >
                    {col.label}
                    {by.key === col.key ? (by.up ? " ▲" : " ▼") : ""}
                  </button>
                </th>
              ))}
              <th />
            </tr>
          </thead>
          <tbody>
            <tr className="border-b border-bb-border/60 text-bb-text-sec">
              <td />
              <td className="py-1">The middle company</td>
              {columns.map((col) => (
                <td key={col.key} className="whitespace-nowrap py-1 pl-4 text-right">
                  {col.middle}
                </td>
              ))}
              <td />
            </tr>
            {own && nth > IN_SIGHT && line(own, nth, "top ")}
            {shown.map((c, i) => line(c, i + 1))}
          </tbody>
        </table>
      </div>
      {rows.length > FIRST && (
        <button
          type="button"
          aria-expanded={whole}
          onClick={() => setWhole((v) => !v)}
          className="self-start text-[10px] text-bb-accent"
        >
          {whole ? `FIRST ${FIRST} ONLY` : `ALL ${rows.length} ›`}
        </button>
      )}
    </div>
  );
}
