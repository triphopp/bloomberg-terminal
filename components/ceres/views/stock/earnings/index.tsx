"use client";

/** EARNINGS — when the company reports next, what is expected, how past reports compared, and
 *  what management said about the quarters ahead. */

import { useState } from "react";
import { isUsListing } from "../../../hooks/useCompanyOutlook";
import { Card, Kpi } from "../../portfolio/ui/Section";
import { epsNames, inCents, withGaap } from "../eps";
import { day, estimatePeriod, fmtBig, fmtPerShare, pct, pctOf, wholeUnit } from "../format";
import { CompanyOutlookPanel } from "../lazy-tabs";
import { Choices, type Column, Part, type TabProps, Table, toneOf, useStockPart } from "../pieces";
import { periodLabel } from "../statements";
import { useEps } from "../use-eps";
import type { EarningsDate, EstimateRow, EstimatesPayload } from "../yahoo-rows";
import { type EarningsDates, daysUntil, splitDates } from "./dates";

type Sub = "estimates" | "history" | "outlook";

const SUBS: readonly (readonly [string, Sub])[] = [
  ["ESTIMATES", "estimates"],
  ["PAST REPORTS", "history"],
];
const US_SUBS: typeof SUBS = [...SUBS, ["OUTLOOK FROM FILINGS", "outlook"]];

const HOUR = 3_600_000;

export function EarningsTab(props: TabProps) {
  const { symbol, colors } = props;
  const us = isUsListing(symbol);
  const [sub, setSub] = useState<Sub>("estimates");
  const shown = sub === "outlook" && !us ? "estimates" : sub;
  return (
    <div className="flex flex-col gap-7">
      <NextReport {...props} />
      <Card
        colors={colors}
        title="EARNINGS"
        tabs={<Choices tabs options={us ? US_SUBS : SUBS} value={shown} onChange={setSub} />}
      >
        {shown === "estimates" && <Estimates {...props} />}
        {shown === "history" && <PastReports {...props} />}
        {shown === "outlook" && <CompanyOutlookPanel symbol={symbol} colors={colors} />}
      </Card>
    </div>
  );
}

const num = (row: EstimateRow | undefined, key: string): number | null => {
  const v = row?.[key];
  return typeof v === "number" ? v : null;
};
const currencyOf = (row: EstimateRow | undefined, fallback: string | null) =>
  typeof row?.currency === "string" ? row.currency : wholeUnit(fallback);

/** The next report and what analysts expect of it; nothing while no date is known. */
export function NextReport({ symbol, currency, books, colors }: TabProps) {
  const dates = useStockPart<EarningsDates>("earnings-calendar", symbol, HOUR).data;
  const estimates = useStockPart<EstimatesPayload>("estimates", symbol).data;
  const names = epsNames(useEps(symbol).data);
  const next = splitDates(dates?.earningsDates ?? [], new Date()).next;
  if (!next) return null;
  const eps = estimates?.earningsEstimate?.find((r) => r.period === "0q");
  const revenue = estimates?.revenueEstimate?.find((r) => r.period === "0q");
  const days = daysUntil(next.date, new Date());
  const analysts = num(eps, "numberOfAnalysts");
  return (
    <Card colors={colors} title="NEXT REPORT">
      <div className="grid grid-cols-2 gap-x-8 gap-y-2 md:grid-cols-4">
        <Kpi
          colors={colors}
          label="DATE"
          value={day(next.date)}
          sub={days === 0 ? "today" : days === 1 ? "tomorrow" : `in ${days} days · may move`}
        />
        <Kpi
          colors={colors}
          label={`EPS EXPECTED${names.street}`}
          value={fmtPerShare(num(eps, "avg") ?? next.epsEstimate, currencyOf(eps, currency))}
          sub={
            num(eps, "yearAgoEps") != null
              ? `a year ago ${fmtPerShare(num(eps, "yearAgoEps"), currencyOf(eps, currency))}`
              : undefined
          }
        />
        <Kpi
          colors={colors}
          label="REVENUE EXPECTED"
          value={fmtBig(num(revenue, "avg"), currencyOf(revenue, books))}
          sub={
            num(revenue, "growth") != null
              ? `${pctOf(num(revenue, "growth"), 1, true)} on a year ago`
              : undefined
          }
        />
        <Kpi
          colors={colors}
          label="ANALYSTS"
          value={analysts ?? "—"}
          sub={
            analysts === 1
              ? "one opinion, not a consensus"
              : num(eps, "low") != null
                ? `EPS ${fmtPerShare(num(eps, "low"))} to ${fmtPerShare(num(eps, "high"))}`
                : undefined
          }
        />
      </div>
    </Card>
  );
}

function Estimates({ symbol, currency, books }: TabProps) {
  const query = useStockPart<EstimatesPayload>("estimates", symbol);
  const names = epsNames(useEps(symbol).data);
  // A period nobody covers comes as zeros, not as nothing.
  const some = (rows: EstimateRow[] | undefined, key: string) =>
    (rows ?? []).filter((r) => num(r, key) != null && num(r, "numberOfAnalysts") !== 0);
  /** An EPS estimate of exactly 0 in the history is Yahoo's "none on that day". */
  const then = (head: string, key: string): Column<EstimateRow> => ({
    head,
    cell: (r) => fmtPerShare(num(r, key) || null, currencyOf(r, currency)),
  });
  const period: Column<EstimateRow> = {
    head: "PERIOD",
    left: true,
    cell: (r) => estimatePeriod(r.period),
    tone: () => "text-bb-text-sec",
  };
  const share = (head: string, key: string): Column<EstimateRow> => ({
    head,
    cell: (r) => fmtPerShare(num(r, key), currencyOf(r, currency)),
  });
  const amount = (head: string, key: string): Column<EstimateRow> => ({
    head,
    cell: (r) => fmtBig(num(r, key), currencyOf(r, books)),
  });
  const rate = (head: string, key: string): Column<EstimateRow> => ({
    head,
    cell: (r) => pctOf(num(r, key), 1, true),
    tone: (r) => toneOf(num(r, key)),
  });
  const count = (head: string, key: string): Column<EstimateRow> => ({
    head,
    cell: (r) => num(r, key) ?? "—",
  });
  return (
    <Part
      what="The estimates"
      query={query}
      empty={{
        when: (d) =>
          !some(d.earningsEstimate, "avg").length && !some(d.revenueEstimate, "avg").length,
        say: `No analyst estimates for ${symbol}.`,
      }}
    >
      {(d) => {
        const blocks: { title: string; rows: EstimateRow[]; columns: Column<EstimateRow>[] }[] = [
          {
            title: `EPS${names.street}`,
            rows: some(d.earningsEstimate, "avg"),
            columns: [
              period,
              share("AVERAGE", "avg"),
              share("LOW", "low"),
              share("HIGH", "high"),
              share("YEAR AGO", "yearAgoEps"),
              rate("GROWTH", "growth"),
              count("ANALYSTS", "numberOfAnalysts"),
            ],
          },
          {
            title: "REVENUE",
            rows: some(d.revenueEstimate, "avg"),
            columns: [
              period,
              amount("AVERAGE", "avg"),
              amount("LOW", "low"),
              amount("HIGH", "high"),
              amount("YEAR AGO", "yearAgoRevenue"),
              rate("GROWTH", "growth"),
              count("ANALYSTS", "numberOfAnalysts"),
            ],
          },
          {
            title: "HOW THE EPS ESTIMATE MOVED",
            rows: some(d.epsTrend, "current"),
            columns: [
              period,
              share("NOW", "current"),
              then("7 DAYS AGO", "7daysAgo"),
              then("30 DAYS AGO", "30daysAgo"),
              then("60 DAYS AGO", "60daysAgo"),
              then("90 DAYS AGO", "90daysAgo"),
              {
                head: "IN 90 DAYS",
                cell: (r) => pctOf(moved(r), 1, true),
                tone: (r) => toneOf(moved(r)),
              },
            ],
          },
          {
            title: "EPS GROWTH EXPECTED",
            rows: some(d.growthEstimates, "stockTrend"),
            columns: [period, rate(symbol, "stockTrend"), rate("S&P 500", "indexTrend")],
          },
        ];
        return (
          <div className="grid grid-cols-1 gap-x-12 gap-y-7 xl:grid-cols-2">
            {blocks
              .filter((b) => b.rows.length > 0)
              .map((b) => (
                <div key={b.title} className="min-w-0">
                  <p className="pb-1 text-[9px] font-bold tracking-widest text-bb-text-sec">
                    {b.title}
                  </p>
                  <Table rows={b.rows} columns={b.columns} id={(r, i) => r.period ?? String(i)} />
                </div>
              ))}
          </div>
        );
      }}
    </Part>
  );
}

const moved = (r: EstimateRow) => {
  const then = num(r, "90daysAgo");
  const now = num(r, "current");
  return then != null && now != null && then > 0 ? now / then - 1 : null;
};

type PastReport = ReturnType<typeof withGaap<EarningsDate>>[number];

function PastReports({ symbol, currency }: TabProps) {
  const query = useStockPart<EarningsDates>("earnings-calendar", symbol, HOUR);
  const eps = useEps(symbol).data;
  const names = epsNames(eps);
  const share = (n: number | null | undefined) => fmtPerShare(n, wholeUnit(currency));
  const cents = (n: number | null | undefined) => share(inCents(n));
  return (
    <Part
      what="The past reports"
      query={query}
      empty={{
        when: (d) => splitDates(d.earningsDates ?? [], new Date()).past.length === 0,
        say: `No past reports on record for ${symbol}.`,
      }}
    >
      {(d) => {
        const past = withGaap(splitDates(d.earningsDates ?? [], new Date()).past, eps);
        const judged = past.filter((e) => e.surprise != null);
        const beats = judged.filter((e) => (e.surprise ?? 0) > 0).length;
        const both = eps?.gaap === "SEC";
        // Where the two never differ a second column would say everything twice.
        const apartEver = both && past.some((e) => e.quarter?.same === false);
        const apart = ({ quarter: q, reportedEPS }: PastReport) =>
          q?.gaap == null || reportedEPS == null || q.same ? null : reportedEPS - q.gaap;
        const filed: Column<PastReport>[] = [
          {
            head: "EPS (GAAP)",
            cell: ({ quarter: q }) =>
              q?.gaap == null ? "—" : `${q.worked ? "≈ " : ""}${cents(q.gaap)}`,
          },
          {
            head: "LEFT OUT",
            cell: (e) => (e.quarter?.same ? "same" : cents(apart(e))),
            tone: (e) => (e.quarter?.same ? "text-bb-text-sec" : ""),
          },
        ];
        const columns: Column<PastReport>[] = [
          {
            head: "REPORTED",
            left: true,
            cell: (e) => day(e.date),
            tone: () => "whitespace-nowrap",
          },
          ...(both
            ? [
                {
                  head: "QUARTER TO",
                  left: true,
                  cell: ({ quarter: q }: PastReport) =>
                    q?.end ? periodLabel(q.end, "quarterly") : "—",
                  tone: () => "text-bb-text-sec",
                },
              ]
            : []),
          { head: "EPS EXPECTED", cell: (e) => share(e.epsEstimate) },
          {
            head: apartEver && eps.basis !== "non-GAAP" ? "EPS (ANALYSTS)" : `EPS${names.street}`,
            cell: (e) => share(e.reportedEPS),
          },
          {
            head: "SURPRISE",
            // A percent already, unlike `surprisePercent` of the estimates payload.
            cell: (e) => pct(e.surprise, 1, true),
            tone: (e) => toneOf(e.surprise),
          },
          ...(apartEver ? filed : []),
        ];
        return (
          <div className={apartEver ? "max-w-[860px]" : "max-w-[640px]"}>
            {judged.length > 0 && (
              <p className="pb-2 text-[11px] text-bb-text-sec">
                Above the estimate {beats} of {judged.length} times.
                {beats * 2 > judged.length &&
                  " Companies guide analysts, so most reports of most companies land above it."}
              </p>
            )}
            {both && names.why && (
              <p className="pb-2 text-[11px] text-bb-text-sec">
                Last 12 months: {cents(eps.year_gaap?.value)} GAAP
                {names.year != null && `, ${cents(names.year)} non-GAAP`}. {names.why}
              </p>
            )}
            <Table scroll rows={past} columns={columns} id={(e) => e.date} />
            {apartEver && (
              <p className="pt-2 text-[9px] text-bb-text-sec">
                GAAP = diluted, from the filings with the SEC, in today's shares. LEFT OUT = costs
                GAAP counts and the other figure does not (below zero: a gain). ≈ = the year less
                nine months, as a company does not file its last quarter by itself: mostly within 3
                cents, further off when its share count moved a lot that year.
              </p>
            )}
            {eps?.gaap === "failed" && (
              <p className="pt-2 text-[9px] text-bb-text-sec">{eps.note}</p>
            )}
          </div>
        );
      }}
    </Part>
  );
}
