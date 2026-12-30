"use client";

/**
 * RATIOS — the ex RATIOS and KEY METRICS tabs, which showed the same figures twice and twice
 * differently. What the price says of them (P/E, EV/EBITDA …) is VALUATION's.
 */

import { useStockQuote } from "../../../hooks/useStockData";
import { LedgerRow } from "../../portfolio/ui/Section";
import { epsNames } from "../eps";
import { fmtBig, fmtPerShare, pct, pctOf, times, wholeUnit } from "../format";
import { Part, type TabProps, useStockPart } from "../pieces";
import { lastYear } from "../statements";
import { useEps } from "../use-eps";
import { usePeriods } from "../use-periods";
import type { RatiosPayload } from "../yahoo-rows";

/** Yahoo sends 0 for a margin the statement has no line for (a bank's gross margin). */
const margin = (n: number | null | undefined) => pctOf(n === 0 ? null : n);

export function Ratios({ symbol, currency, books, colors }: TabProps) {
  const query = useStockPart<RatiosPayload>("ratios", symbol);
  const quote = useStockQuote(symbol).data;
  const { quarters, years } = usePeriods(symbol);
  const names = epsNames(useEps(symbol).data);
  return (
    <Part
      what="The ratios"
      query={query}
      empty={{
        when: (d) => !d.profitability && !d.leverage,
        say: `No ratios for ${symbol}.`,
      }}
    >
      {({ profitability, leverage, growth, perShare }) => {
        const fcf = lastYear(quarters, years, "fcf");
        const revenue = lastYear(quarters, years, "revenue");
        const debt = leverage?.totalDebt;
        const cash = leverage?.totalCash;
        const groups: { title: string; note?: string; rows: [string, string, string?][] }[] = [
          {
            title: "PROFITABILITY",
            note: "last 12 months",
            rows: [
              ["Gross margin", margin(profitability?.grossMargins)],
              ["Operating margin", pctOf(profitability?.operatingMargins)],
              ["EBITDA margin", margin(profitability?.ebitdaMargins)],
              ["Net margin", pctOf(profitability?.profitMargins)],
              ["Return on equity", pctOf(profitability?.returnOnEquity)],
              ["Return on assets", pctOf(profitability?.returnOnAssets)],
            ],
          },
          {
            title: "GROWTH",
            note: "latest quarter against a year ago",
            rows: [
              ["Revenue", pctOf(growth?.revenueGrowth, 1, true)],
              [`EPS${names.filed}`, pctOf(growth?.earningsGrowth, 1, true)],
              ["Net income", pctOf(growth?.earningsQuarterlyGrowth, 1, true)],
            ],
          },
          {
            title: "CASH FLOW",
            note: fcf?.label,
            rows: [
              ["Free cash flow", fmtBig(fcf?.value, books)],
              [
                "FCF margin",
                fcf && revenue && fcf.label === revenue.label && revenue.value > 0
                  ? pctOf(fcf.value / revenue.value)
                  : "—",
                "Free cash flow ÷ revenue of the same twelve months",
              ],
              ["EBITDA", fmtBig(quote?.ebitda, books)],
            ],
          },
          {
            title: "DEBT AND LIQUIDITY",
            note: "latest quarter",
            rows: [
              ["Total debt", fmtBig(debt, books)],
              ["Cash and short-term investments", fmtBig(cash, books)],
              ["Net debt", debt != null && cash != null ? fmtBig(debt - cash, books) : "—"],
              // Yahoo sends this one as a percent: 14.5 = debt of 14.5% of equity.
              ["Debt ÷ equity", pct(leverage?.debtToEquity, 1)],
              ["Current ratio", times(leverage?.currentRatio)],
              ["Quick ratio", times(leverage?.quickRatio)],
            ],
          },
          {
            title: "PER SHARE",
            rows: [
              [
                `EPS, last 12 months${names.filed}`,
                fmtPerShare(perShare?.trailingEps, wholeUnit(currency)),
              ],
              [
                `EPS, last 12 months${names.street}`,
                fmtPerShare(names.year, wholeUnit(currency)),
                names.why ?? undefined,
              ],
              [
                `EPS, next year expected${names.street}`,
                fmtPerShare(perShare?.forwardEps, wholeUnit(currency)),
                names.why ?? undefined,
              ],
              ["Revenue", fmtPerShare(perShare?.revenuePerShare, books)],
              ["Book value", fmtPerShare(perShare?.bookValue, books)],
              ["Cash", fmtPerShare(leverage?.totalCashPerShare, books)],
              ["Shares outstanding", fmtBig(quote?.sharesOutstanding)],
            ],
          },
        ];
        const shown = groups
          .map((g) => ({ ...g, rows: g.rows.filter(([, value]) => value !== "—") }))
          .filter((g) => g.rows.length > 0);
        return (
          <div className="grid grid-cols-1 gap-x-12 gap-y-7 sm:grid-cols-2 lg:grid-cols-3">
            {shown.map((g) => (
              <div key={g.title}>
                <p className="pb-1 text-[9px] font-bold tracking-widest text-bb-text-sec">
                  {g.title}
                  {g.note && <span className="ml-2 font-normal tracking-normal">{g.note}</span>}
                </p>
                {g.rows.map(([label, value, title]) => (
                  <LedgerRow
                    key={label}
                    label={label}
                    value={value}
                    title={title}
                    colors={colors}
                  />
                ))}
              </div>
            ))}
          </div>
        );
      }}
    </Part>
  );
}
