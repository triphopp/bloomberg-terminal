"use client";

import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { LedgerRow } from "../../portfolio/ui/Section";
import { fmtPerShare, pct, pctOf, wholeUnit } from "../format";
import {
  PICTURE_AND_FIGURES,
  Part,
  type TabProps,
  Table,
  chartLook,
  useStockPart,
} from "../pieces";
import type { DividendsPayload, RatiosPayload } from "../yahoo-rows";

/** A payment can be a fraction of a cent after splits: up to four decimals below 1. */
export function Dividends({ symbol, currency, colors }: TabProps) {
  const query = useStockPart<DividendsPayload>("dividends", symbol);
  const terms = useStockPart<RatiosPayload>("ratios", symbol).data?.dividends;
  return (
    <Part
      what="The dividends"
      query={query}
      empty={{
        when: (d) => !d.dividends?.length && !d.splits?.length,
        say: `${symbol} has paid no dividend and never split.`,
      }}
    >
      {({ dividends = [], splits = [] }) => {
        const look = chartLook(colors);
        return (
          <div className={PICTURE_AND_FIGURES}>
            <div className="flex min-w-0 flex-col gap-4">
              {dividends.length > 0 && (
                <>
                  <ResponsiveContainer width="100%" height={190}>
                    <BarChart
                      data={dividends.slice(-40)}
                      margin={{ top: 5, right: 5, left: 0, bottom: 0 }}
                    >
                      <XAxis
                        dataKey="date"
                        tick={look.tick}
                        tickLine={false}
                        axisLine={false}
                        minTickGap={40}
                      />
                      <YAxis
                        tick={look.tick}
                        tickLine={false}
                        axisLine={false}
                        width={56}
                        tickFormatter={(v: number) => fmtPerShare(v, currency)}
                      />
                      <Tooltip
                        {...look.tooltip}
                        formatter={(v: number) => [fmtPerShare(v, currency), "A share"]}
                      />
                      <Bar
                        dataKey="dividend"
                        fill={colors.accentBlue}
                        isAnimationActive={false}
                        maxBarSize={20}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                  <Table
                    scroll
                    rows={dividends.slice(-20).reverse()}
                    id={(d) => d.date}
                    columns={[
                      { head: "EX-DATE", left: true, cell: (d) => d.date },
                      { head: "A SHARE", cell: (d) => fmtPerShare(d.dividend, currency) },
                    ]}
                  />
                </>
              )}
              {dividends.length === 0 && (
                <p className="py-6 text-[11px] text-bb-text-sec">{symbol} has paid no dividend.</p>
              )}
            </div>
            <div>
              <LedgerRow
                label="Dividend yield"
                value={pct(terms?.dividendYield)}
                colors={colors}
                title="A year of dividends at the current rate ÷ price"
              />
              <LedgerRow
                label="Rate, a year"
                value={fmtPerShare(terms?.dividendRate, wholeUnit(currency))}
                colors={colors}
              />
              <LedgerRow
                label="Payout ratio"
                value={pctOf(terms?.payoutRatio)}
                colors={colors}
                title="Dividends paid ÷ net income"
              />
              <LedgerRow
                label="Yield, 5-year average"
                value={pct(terms?.fiveYearAvgDividendYield)}
                colors={colors}
              />
              <LedgerRow
                label="Payments on record"
                value={dividends.length || "—"}
                colors={colors}
              />
              {splits.length > 0 && (
                <>
                  <p className="pb-1 pt-4 text-[9px] font-bold tracking-widest text-bb-text-sec">
                    SPLITS
                  </p>
                  {[...splits].reverse().map((s) => (
                    <LedgerRow
                      key={s.date}
                      label={s.date}
                      value={`${s.ratio} for 1`}
                      colors={colors}
                    />
                  ))}
                </>
              )}
            </div>
          </div>
        );
      }}
    </Part>
  );
}
