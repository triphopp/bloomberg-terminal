"use client";

/**
 * OVERVIEW — the first look at what is on screen: its chart with the figures that go with a
 * price, then (a company only) the latest quarter, what management guided, a few lines of where it
 * stands in its industry, and the next report.
 */

import type { StockQuote } from "@/lib/market-data-client";
import { useSetAtom } from "jotai";
import { ExternalLink } from "lucide-react";
import { useMemo, useState } from "react";
import { currentViewAtom, marketSearchSymbolAtom } from "../../../atoms";
import { type BarInterval, ChartPanel, type TimePeriod } from "../../../chart";
import { shortMetric, useCompanyOutlook } from "../../../hooks/useCompanyOutlook";
import { useStockHistory } from "../../../hooks/useStockData";
import { Card, Kpi, LedgerRow } from "../../portfolio/ui/Section";
import { AgainstOthers } from "../compare/summary";
import { NextReport } from "../earnings";
import { epsNames, inCents, streetPe } from "../eps";
import { day, fmtBig, fmtPerShare, pct, pctOf, times, yearRisk } from "../format";
import { PerpStrip } from "../perp-strip";
import { PICTURE_AND_FIGURES, type TabProps } from "../pieces";
import { type Period, grossMargin, growth, periodLabel, yearEarlier } from "../statements";
import { useEps } from "../use-eps";
import { usePeriods } from "../use-periods";

type Row = [label: string, value: string, title?: string];

export function OverviewTab({
  quote,
  company,
  onCompare,
  ...props
}: TabProps & { quote: StockQuote; company: boolean; onCompare: () => void }) {
  const { symbol, currency, colors } = props;
  return (
    <div className="flex flex-col gap-7">
      <PerpStrip
        symbol={symbol}
        pagePrice={quote.regularMarketPrice}
        pageCurrency={currency}
        colors={colors}
      />
      <div className={PICTURE_AND_FIGURES}>
        <PriceChart symbol={symbol} colors={colors} />
        <PriceFigures
          quote={quote}
          symbol={symbol}
          company={company}
          currency={currency}
          colors={colors}
        />
      </div>
      {company && <LatestQuarter {...props} />}
      {company && <AgainstOthers symbol={symbol} colors={colors} onMore={onCompare} />}
      {company && <NextReport {...props} />}
    </div>
  );
}

function PriceChart({ symbol, colors }: Pick<TabProps, "symbol" | "colors">) {
  const [frame, setFrame] = useState<{ timePeriod: TimePeriod; barInterval: BarInterval }>({
    timePeriod: "1y",
    barInterval: "1d",
  });
  const setView = useSetAtom(currentViewAtom);
  const setChartSymbol = useSetAtom(marketSearchSymbolAtom);
  return (
    <div className="h-[400px] min-w-0">
      <ChartPanel
        symbol={symbol}
        {...frame}
        onTimeframeChange={setFrame}
        headerRight={
          <button
            type="button"
            title="Open this chart on MKT"
            className="px-1 text-[9px] font-bold tracking-wider"
            style={{ color: colors.accent }}
            onClick={() => {
              setChartSymbol(symbol);
              setView("market");
            }}
          >
            MKT CHART ›
          </button>
        }
      />
    </div>
  );
}

function PriceFigures({
  quote,
  symbol,
  company,
  currency,
  colors,
}: Pick<TabProps, "symbol" | "currency" | "colors"> & { quote: StockQuote; company: boolean }) {
  const bars = useStockHistory(symbol, "1y", "1d").data?.quotes;
  const risk = useMemo(() => (bars ? yearRisk(bars) : null), [bars]);
  const names = epsNames(useEps(symbol, company).data);
  const low = quote.fiftyTwoWeekLow;
  const high = quote.fiftyTwoWeekHigh;
  const price = quote.regularMarketPrice;
  const place =
    low != null && high != null && high > low && price != null
      ? Math.min(1, Math.max(0, (price - low) / (high - low)))
      : null;
  // A fund has no P/E of its own, an index no market value: a row without a figure is left out.
  const rows: Row[] = [
    ["Market value", fmtBig(quote.marketCap, currency)],
    [`P/E, last 12 months${names.filed}`, times(quote.trailingPE, 1)],
    [
      `P/E, last 12 months${names.street}`,
      times(streetPe(price, names), 1),
      names.why ?? undefined,
    ],
    [`P/E, next year expected${names.street}`, times(quote.forwardPE, 1), names.why ?? undefined],
    ["Dividend yield", pct(quote.dividendYield)],
    ["Beta", quote.beta != null ? quote.beta.toFixed(2) : "—", "Yahoo: 5 years of months"],
    ["Open", fmtPerShare(quote.regularMarketOpen, currency)],
    ["Previous close", fmtPerShare(quote.regularMarketPreviousClose, currency)],
    ["Volume", quote.regularMarketVolume ? fmtBig(quote.regularMarketVolume) : "—"],
    [
      "Volume, 3-month average",
      quote.averageDailyVolume3Month ? fmtBig(quote.averageDailyVolume3Month) : "—",
    ],
  ];
  if (risk) {
    rows.push(
      [
        "Volatility, a year",
        pctOf(risk.volatility, 1),
        "Spread of the last year's daily moves, scaled to a year",
      ],
      [
        "Deepest fall in a year",
        pctOf(risk.maxDrawdown, 1),
        `From the close of ${risk.highDate} to ${risk.lowDate}`,
      ]
    );
  }
  return (
    <div>
      {rows
        .filter(([, value]) => value !== "—")
        .map(([label, value, title]) => (
          <LedgerRow key={label} label={label} value={value} title={title} colors={colors} />
        ))}
      {place != null && (
        <div className="pt-3 text-[9px] text-bb-text-sec">
          <div className="flex justify-between">
            <span>52-WEEK LOW {fmtPerShare(low, currency)}</span>
            <span>HIGH {fmtPerShare(high, currency)}</span>
          </div>
          <svg viewBox="0 0 100 6" preserveAspectRatio="none" className="mt-1 h-1.5 w-full">
            <title>{`${pctOf(place, 0)} of the way from the low to the high`}</title>
            <rect y={2} width={100} height={2} fill={colors.border} />
            <rect x={place * 99} width={1} height={6} fill={colors.accent} />
          </svg>
        </div>
      )}
    </div>
  );
}

function LatestQuarter({ symbol, books, colors }: TabProps) {
  const { quarters } = usePeriods(symbol);
  const filed = epsNames(useEps(symbol).data).filed;
  const outlook = useCompanyOutlook(symbol).data;
  const last = quarters.at(-1);
  if (!last) return null;
  const before = yearEarlier(quarters, last);
  const against = (of: (p: Period) => number | null) => {
    const move = growth(of(last), before && of(before));
    return move == null ? undefined : `${pctOf(move, 1, true)} on a year ago`;
  };
  const margin = grossMargin(last);
  const then = before && grossMargin(before);
  const release = outlook?.release;
  const guided = Object.entries(
    release?.guidance && "metrics" in release.guidance ? release.guidance.metrics : {}
  );
  return (
    <div className={PICTURE_AND_FIGURES}>
      <Card
        colors={colors}
        title={`LATEST QUARTER · TO ${periodLabel(last.end, "quarterly").toUpperCase()}`}
      >
        <div className="grid grid-cols-2 gap-x-8 gap-y-2 sm:grid-cols-3 xl:grid-cols-5">
          <Kpi
            colors={colors}
            label="REVENUE"
            value={fmtBig(last.revenue, books)}
            sub={against((p) => p.revenue)}
          />
          {margin != null && (
            <Kpi
              colors={colors}
              label="GROSS MARGIN"
              value={pctOf(margin, 1)}
              sub={then != null ? `${pctOf(then, 1)} a year ago` : undefined}
            />
          )}
          <Kpi
            colors={colors}
            label="NET INCOME"
            value={fmtBig(last.netIncome, books)}
            sub={against((p) => p.netIncome)}
          />
          <Kpi
            colors={colors}
            label={`EPS${filed}`}
            value={fmtPerShare(filed ? inCents(last.eps) : last.eps, books)}
            sub={against((p) => p.eps)}
          />
          {last.fcf != null && (
            <Kpi
              colors={colors}
              label="FREE CASH FLOW"
              value={fmtBig(last.fcf, books)}
              sub={against((p) => p.fcf)}
            />
          )}
        </div>
      </Card>
      {guided.length > 0 && (
        <Card
          colors={colors}
          title="GUIDANCE"
          right={
            release?.url ? (
              <a
                href={release.url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-1 text-[9px] text-bb-text-sec"
                title="Open the press release"
              >
                filed {day(release.filed)} <ExternalLink className="h-2.5 w-2.5" />
              </a>
            ) : null
          }
        >
          {guided.map(([key, value]) => (
            <LedgerRow
              key={key}
              colors={colors}
              label={GUIDED[key] ?? key.replace(/_/g, " ")}
              value={shortMetric(value ?? "")}
            />
          ))}
        </Card>
      )}
    </div>
  );
}

const GUIDED: Record<string, string> = {
  revenue: "Revenue",
  gross_margin: "Gross margin",
  operating_expenses: "Operating expenses",
  operating_margin: "Operating margin",
  eps: "EPS",
};
