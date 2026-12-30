"use client";

/**
 * The parts every tab of the stock page is made of: one read of `/api/stock`, its three
 * answers that are no data (loading · could not be read · nothing there), and one table.
 * Headings, switches and figure rows are PORT's (`portfolio/ui/Section.tsx`).
 */

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { ApiError, apiGet, errorText } from "../../lib/api";
import type { Colors } from "../portfolio/helpers";

export type { Colors };

/** What every tab is given. `currency` = the price's, `books` = the statements' (TSM: USD, TWD). */
export interface TabProps {
  symbol: string;
  currency: string | null;
  books: string | null;
  colors: Colors;
}

/** Heading over a figure beside a picture: text left, its figures in a 300px column right. */
export const PICTURE_AND_FIGURES =
  "grid grid-cols-1 gap-x-10 gap-y-5 lg:grid-cols-[minmax(0,1fr)_300px]";

const MINUTE = 60_000;

/** One part of a company from the backend (`/api/stock?type=…`), kept five minutes or `stale`. */
export function useStockPart<T>(type: string, symbol: string, stale = 5 * MINUTE) {
  return useQuery<T>({
    queryKey: ["stock-part", type, symbol],
    queryFn: ({ signal }) =>
      apiGet<T>(`/api/stock?type=${type}&symbol=${encodeURIComponent(symbol)}`, signal),
    enabled: !!symbol,
    staleTime: stale,
  });
}

/**
 * One choice of a row, text only. `tabs` = the parts of a tab, on its heading line; without it a
 * switch over one picture. PORT's own (`CardTabs`, `Seg`) are set at 8–9px for a denser page.
 */
export function Choices<T extends string>({
  options,
  value,
  onChange,
  tabs = false,
}: {
  options: readonly (readonly [label: string, value: T])[];
  value: T;
  onChange: (v: T) => void;
  tabs?: boolean;
}) {
  return (
    <div className={`flex flex-wrap items-center gap-y-1 ${tabs ? "gap-x-5" : "gap-x-4"}`}>
      {options.map(([label, v]) => (
        <button
          key={v}
          type="button"
          aria-pressed={value === v}
          onClick={() => onChange(v)}
          className={`${tabs ? "text-[11px] font-bold tracking-wider" : "text-[10px]"} ${value === v ? "text-bb-accent" : "text-bb-text-sec"}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-8 text-center text-[11px] text-bb-text-sec">{children}</p>;
}

/**
 * The request's answer, or why there is none. A 404 is an answer ("this company has none");
 * any other failure is said, never drawn as an empty table.
 */
export function Part<T>({
  what,
  query,
  empty,
  children,
}: {
  /** "The balance sheet" — starts the sentence. */
  what: string;
  query: { data: T | undefined; error: unknown; isLoading: boolean };
  /** Said when the data is there and holds nothing; `isEmpty` decides. */
  empty: { when: (data: T) => boolean; say: string };
  children: (data: T) => ReactNode;
}) {
  const { data, error, isLoading } = query;
  if (data !== undefined && !empty.when(data)) return <>{children(data)}</>;
  if (isLoading) return <Empty>Loading…</Empty>;
  if (data === undefined && error && !(error instanceof ApiError && error.status === 404)) {
    return (
      <p role="alert" className="py-8 text-center text-[11px] text-bb-down-soft">
        {what} could not be read — {errorText(error)}
      </p>
    );
  }
  return <Empty>{empty.say}</Empty>;
}

/** Green above zero, red below, plain at zero or nothing. */
export function toneOf(n: number | null | undefined): string {
  return n == null || n === 0 ? "" : n > 0 ? "text-bb-up-soft" : "text-bb-down-soft";
}

export interface Column<T> {
  head: string;
  cell: (row: T) => ReactNode;
  /** Text columns read from the left; figures from the right. */
  left?: boolean;
  /** Classes of the cell (a tone, a width). */
  tone?: (row: T) => string;
}

export function Table<T>({
  rows,
  columns,
  id,
  scroll = false,
}: {
  rows: readonly T[];
  columns: readonly Column<T>[];
  id: (row: T, index: number) => string;
  /** A long list keeps its own height. */
  scroll?: boolean;
}) {
  return (
    <div className={`overflow-x-auto ${scroll ? "max-h-[420px] overflow-y-auto" : ""}`}>
      <table className="w-full border-collapse text-[11px]">
        <thead>
          <tr className="border-b border-bb-border-mid">
            {columns.map((c) => (
              <th
                key={c.head}
                className={`py-1 pr-3 text-[9px] font-normal tracking-wider text-bb-text-sec whitespace-nowrap ${c.left ? "text-left" : "text-right"}`}
              >
                {c.head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={id(row, i)} className="border-b border-bb-border/60">
              {columns.map((c) => (
                <td
                  key={c.head}
                  className={`py-1 pr-3 ${c.left ? "text-left" : "text-right whitespace-nowrap"} ${c.tone?.(row) ?? ""}`}
                >
                  {c.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Recharts takes its colours as values; one place for the tooltip and the axes. */
export function chartLook(colors: Colors) {
  return {
    tick: { fontSize: 10, fill: colors.textSecondary },
    tooltip: {
      contentStyle: {
        backgroundColor: colors.surface,
        borderColor: colors.border,
        color: colors.text,
        fontSize: 11,
        fontFamily: "monospace",
        borderRadius: 0,
      },
      labelStyle: { color: colors.textSecondary },
      // Bars coloured only through <Cell> would write their value in black.
      itemStyle: { color: colors.text },
      cursor: { fill: colors.border, fillOpacity: 0.25 },
    },
  };
}
