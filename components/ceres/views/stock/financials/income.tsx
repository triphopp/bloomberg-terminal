"use client";

import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { LedgerRow } from "../../portfolio/ui/Section";
import { epsNames, inCents } from "../eps";
import { fmtBig, fmtPerShare, pctOf } from "../format";
import {
  Choices,
  PICTURE_AND_FIGURES,
  Part,
  type TabProps,
  Table,
  chartLook,
  toneOf,
} from "../pieces";
import {
  type Period,
  type PeriodMode,
  grossMargin,
  growth,
  lastYear,
  periodLabel,
  yearEarlier,
} from "../statements";
import { useEps } from "../use-eps";
import { usePeriods } from "../use-periods";

type Line = "revenue" | "grossProfit" | "margin" | "netIncome" | "eps" | "fcf";

const LINES: { id: Line; label: string; of: (p: Period) => number | null }[] = [
  { id: "revenue", label: "Revenue", of: (p) => p.revenue },
  { id: "grossProfit", label: "Gross profit", of: (p) => p.grossProfit },
  { id: "margin", label: "Gross margin", of: grossMargin },
  { id: "netIncome", label: "Net income", of: (p) => p.netIncome },
  { id: "eps", label: "EPS", of: (p) => p.eps },
  { id: "fcf", label: "Free cash flow", of: (p) => p.fcf },
];

const write = (line: Line, v: number | null, books: string | null) =>
  line === "margin" ? pctOf(v, 1) : line === "eps" ? fmtPerShare(v, books) : fmtBig(v, books);

export function Income({ symbol, books, colors }: TabProps) {
  const { query } = usePeriods(symbol);
  const { filed } = epsNames(useEps(symbol).data);
  const show = (id: Line, v: number | null) =>
    write(id, id === "eps" && filed ? inCents(v) : v, books);
  const [line, setLine] = useState<Line>("revenue");
  const [mode, setMode] = useState<PeriodMode>("quarterly");
  return (
    <Part
      what="The statements"
      query={query}
      empty={{
        when: (d) => !d.years.length && !d.quarters.length,
        say: `No statements for ${symbol}.`,
      }}
    >
      {({ quarters, years }) => {
        const periods = mode === "annual" ? years : quarters.slice(-8);
        // A line the company does not have (a bank's gross profit) is not offered.
        const lines = LINES.filter((l) => periods.some((p) => l.of(p) != null)).map((l) =>
          l.id === "eps" ? { ...l, label: `${l.label}${filed}` } : l
        );
        const picked = lines.find((l) => l.id === line) ?? LINES[0];
        const last = periods.at(-1);
        const before = last ? yearEarlier(periods, last) : null;
        const look = chartLook(colors);
        return (
          <div className="flex flex-col gap-5">
            <div className={PICTURE_AND_FIGURES}>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center justify-between gap-3 pb-2">
                  <Choices
                    options={lines.map((l) => [l.label.toUpperCase(), l.id] as const)}
                    value={picked.id}
                    onChange={setLine}
                  />
                  <Choices
                    options={[
                      ["QUARTERS", "quarterly"],
                      ["YEARS", "annual"],
                    ]}
                    value={mode}
                    onChange={setMode}
                  />
                </div>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart
                    data={periods.map((p) => ({
                      label: periodLabel(p.end, mode),
                      value: picked.of(p),
                    }))}
                    margin={{ top: 5, right: 5, left: 0, bottom: 0 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke={colors.border} vertical={false} />
                    <XAxis dataKey="label" tick={look.tick} tickLine={false} axisLine={false} />
                    <YAxis
                      tick={look.tick}
                      tickLine={false}
                      axisLine={false}
                      width={64}
                      tickFormatter={(v: number) => write(picked.id, v, books)}
                    />
                    <ReferenceLine y={0} stroke={colors.border} />
                    <Tooltip
                      {...look.tooltip}
                      formatter={(v: number) => [show(picked.id, v), picked.label]}
                    />
                    <Bar dataKey="value" isAnimationActive={false} maxBarSize={56}>
                      {periods.map((p) => (
                        <Cell
                          key={p.end}
                          fill={(picked.of(p) ?? 0) >= 0 ? colors.accentBlue : colors.negativeAlt}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <div>
                {last && (
                  <p className="pb-1 text-[9px] tracking-wider text-bb-text-sec">
                    {periodLabel(last.end, mode).toUpperCase()}
                    {before ? ` · AGAINST ${periodLabel(before.end, mode).toUpperCase()}` : ""}
                  </p>
                )}
                {last &&
                  lines.map((l) => {
                    const now = l.of(last);
                    const then = before ? l.of(before) : null;
                    const move =
                      l.id === "margin"
                        ? now != null && then != null
                          ? now - then
                          : null
                        : growth(now, then);
                    return (
                      <LedgerRow
                        key={l.id}
                        colors={colors}
                        label={l.label}
                        value={
                          <>
                            {show(l.id, now)}
                            <span className={`ml-2 inline-block w-14 ${toneOf(move)}`}>
                              {move == null
                                ? "—"
                                : l.id === "margin"
                                  ? `${move > 0 ? "+" : ""}${(move * 100).toFixed(1)} pt`
                                  : pctOf(move, 1, true)}
                            </span>
                          </>
                        }
                      />
                    );
                  })}
                {(["revenue", "netIncome", "fcf"] as const).map((field, i) => {
                  const year = lastYear(quarters, years, field);
                  if (!year) return null;
                  const name = { revenue: "Revenue", netIncome: "Net income", fcf: "FCF" }[field];
                  return (
                    <LedgerRow
                      key={field}
                      colors={colors}
                      rule={i === 0}
                      label={`${name}, 12 months`}
                      hint={year.label}
                      value={fmtBig(year.value, books)}
                    />
                  );
                })}
              </div>
            </div>
            <Table
              rows={lines}
              id={(l) => l.id}
              columns={[
                { head: "", left: true, cell: (l) => l.label, tone: () => "text-bb-text-sec" },
                ...periods.map((p) => ({
                  head: periodLabel(p.end, mode),
                  cell: (l: (typeof LINES)[number]) => show(l.id, l.of(p)),
                  tone: (l: (typeof LINES)[number]) =>
                    (l.of(p) ?? 0) < 0 ? "text-bb-down-soft" : "",
                })),
              ]}
            />
          </div>
        );
      }}
    </Part>
  );
}
