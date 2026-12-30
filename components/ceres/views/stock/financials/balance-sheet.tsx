"use client";

import { useState } from "react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtBig, pctOf, times } from "../format";
import { Choices, Part, type TabProps, Table, chartLook, useStockPart } from "../pieces";
import { type PeriodMode, periodLabel } from "../statements";
import type { BalanceRow } from "../yahoo-rows";

type Sheets = Partial<Record<PeriodMode, BalanceRow[]>>;

const num = (row: BalanceRow, key: string): number | null => {
  const v = row[key];
  return typeof v === "number" ? v : null;
};
const over = (a: number | null, b: number | null) => (a != null && b ? a / b : null);

const money = (key: string) => (r: BalanceRow, books: string | null) => fmtBig(num(r, key), books);

const NET_DEBT = "Total debt less cash and short-term investments, as on RATIOS";
/** Not Yahoo's own line: that one leaves short-term investments out and is mostly empty. */
function netDebt(r: BalanceRow): number | null {
  const debt = num(r, "totalDebt");
  const cash = num(r, "cash");
  return debt == null || cash == null ? null : debt - cash - (num(r, "shortTermInvestments") ?? 0);
}

const LINES: {
  label: string;
  title?: string;
  of: (r: BalanceRow, books: string | null) => string;
}[] = [
  { label: "Total assets", of: money("totalAssets") },
  { label: "Total liabilities", of: money("totalLiabilities") },
  { label: "Shareholders' equity", of: money("stockholdersEquity") },
  { label: "Cash", of: money("cash") },
  { label: "Short-term investments", of: money("shortTermInvestments") },
  { label: "Total debt", of: money("totalDebt") },
  { label: "Net debt", title: NET_DEBT, of: (r, books) => fmtBig(netDebt(r), books) },
  { label: "Current assets", of: money("currentAssets") },
  { label: "Current liabilities", of: money("currentLiabilities") },
  {
    label: "Current ratio",
    of: (r) => times(over(num(r, "currentAssets"), num(r, "currentLiabilities"))),
  },
  {
    label: "Liabilities ÷ assets",
    of: (r) => pctOf(over(num(r, "totalLiabilities"), num(r, "totalAssets")), 1),
  },
];

export function BalanceSheet({ symbol, books, colors }: TabProps) {
  const query = useStockPart<Sheets>("balance-sheet", symbol);
  const [mode, setMode] = useState<PeriodMode>("quarterly");
  return (
    <Part
      what="The balance sheet"
      query={query}
      empty={{
        when: (d) => !d.annual?.length && !d.quarterly?.length,
        say: `No balance sheet for ${symbol}.`,
      }}
    >
      {(data) => {
        // Oldest first, as the income table beside it.
        // Yahoo's first quarter is often a date with nothing under it.
        const rows = (data[mode] ?? [])
          .filter((r) => r.totalAssets != null)
          .sort((a, b) => (a.endDate ?? "").localeCompare(b.endDate ?? ""));
        const look = chartLook(colors);
        const series = [
          { key: "assets", label: "Assets", fill: colors.accentBlue },
          { key: "liabilities", label: "Liabilities", fill: colors.negativeAlt },
          { key: "equity", label: "Equity", fill: colors.positiveAlt },
        ];
        return (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex gap-3 text-[9px] text-bb-text-sec">
                {series.map((s) => (
                  <span key={s.key}>
                    <svg width={8} height={8} className="mr-1 inline-block" aria-hidden="true">
                      <rect width={8} height={8} fill={s.fill} />
                    </svg>
                    {s.label}
                  </span>
                ))}
              </div>
              <Choices
                options={[
                  ["QUARTERS", "quarterly"],
                  ["YEARS", "annual"],
                ]}
                value={mode}
                onChange={setMode}
              />
            </div>
            <ResponsiveContainer width="100%" height={190}>
              <BarChart
                data={rows.map((r) => ({
                  label: periodLabel(r.endDate ?? "", mode),
                  assets: r.totalAssets,
                  liabilities: r.totalLiabilities,
                  equity: r.stockholdersEquity,
                }))}
                margin={{ top: 5, right: 5, left: 0, bottom: 0 }}
              >
                <XAxis dataKey="label" tick={look.tick} tickLine={false} axisLine={false} />
                <YAxis
                  tick={look.tick}
                  tickLine={false}
                  axisLine={false}
                  width={64}
                  tickFormatter={(v: number) => fmtBig(v, books)}
                />
                <Tooltip
                  {...look.tooltip}
                  formatter={(v: number, name: string) => [fmtBig(v, books), name]}
                />
                {series.map((s) => (
                  <Bar
                    key={s.key}
                    dataKey={s.key}
                    name={s.label}
                    fill={s.fill}
                    isAnimationActive={false}
                    maxBarSize={28}
                  />
                ))}
              </BarChart>
            </ResponsiveContainer>
            <Table
              rows={LINES.filter((l) => rows.some((r) => l.of(r, books) !== "—"))}
              id={(l) => l.label}
              columns={[
                {
                  head: "",
                  left: true,
                  cell: (l) => <span title={l.title}>{l.label}</span>,
                  tone: () => "text-bb-text-sec",
                },
                ...rows.map((r) => ({
                  head: periodLabel(r.endDate ?? "", mode),
                  cell: (l: (typeof LINES)[number]) => l.of(r, books),
                })),
              ]}
            />
          </div>
        );
      }}
    </Part>
  );
}
