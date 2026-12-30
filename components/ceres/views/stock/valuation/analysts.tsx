"use client";

/** ANALYSTS — price targets and ratings, as Yahoo collects them. Opinions of people who sell
 *  research: shown with how far apart they are, never as a verdict of ours. */

import { LedgerRow } from "../../portfolio/ui/Section";
import { day, fmtPerShare, pctOf } from "../format";
import {
  type Column,
  PICTURE_AND_FIGURES,
  Part,
  type TabProps,
  Table,
  toneOf,
  useStockPart,
} from "../pieces";
import type { AnalystPayload, RecommendationRow, UpgradeDowngrade } from "../yahoo-rows";

/** Yahoo sends 0 for "no target given". */
const target = (n: number | null | undefined) => (n != null && n > 0 ? n : null);

const ACTIONS: Record<string, string> = {
  up: "upgraded",
  down: "downgraded",
  init: "started",
  main: "kept",
  reit: "repeated",
};

const RATINGS: { key: keyof Omit<RecommendationRow, "period">; label: string }[] = [
  { key: "strongBuy", label: "Strong buy" },
  { key: "buy", label: "Buy" },
  { key: "hold", label: "Hold" },
  { key: "sell", label: "Sell" },
  { key: "strongSell", label: "Strong sell" },
];

export function Analysts({ symbol, currency, colors }: TabProps) {
  const query = useStockPart<AnalystPayload>("analyst", symbol);
  const columns: Column<UpgradeDowngrade>[] = [
    { head: "DATE", left: true, cell: (u) => day(u.date), tone: () => "whitespace-nowrap" },
    { head: "FIRM", left: true, cell: (u) => u.firm ?? "—" },
    {
      head: "RATING",
      left: true,
      cell: (u) => u.toGrade || "—",
    },
    {
      head: "",
      left: true,
      cell: (u) => ACTIONS[u.action ?? ""] ?? u.action ?? "",
      tone: (u) =>
        toneOf(u.action === "up" ? 1 : u.action === "down" ? -1 : 0) || "text-bb-text-sec",
    },
    { head: "TARGET", cell: (u) => fmtPerShare(target(u.currentPriceTarget), currency) },
    {
      head: "BEFORE",
      cell: (u) => fmtPerShare(target(u.priorPriceTarget), currency),
      tone: () => "text-bb-text-sec",
    },
  ];
  return (
    <Part
      what="The analysts' targets"
      query={query}
      empty={{
        when: (d) =>
          !target(d.priceTargets?.mean) &&
          !d.recommendations?.length &&
          !d.upgradesDowngrades?.length,
        say: `No analyst covers ${symbol} on Yahoo.`,
      }}
    >
      {({ priceTargets, recommendations = [], upgradesDowngrades = [] }) => {
        const price = priceTargets?.current;
        const now = recommendations[0];
        const all = now ? RATINGS.reduce((n, r) => n + (now[r.key] ?? 0), 0) : 0;
        return (
          <div className={PICTURE_AND_FIGURES}>
            <div className="min-w-0">
              {upgradesDowngrades.length > 0 ? (
                <Table
                  scroll
                  rows={upgradesDowngrades}
                  columns={columns}
                  id={(u, i) => `${u.date}${u.firm}${i}`}
                />
              ) : (
                <p className="py-6 text-[11px] text-bb-text-sec">
                  No single firm's rating changes on record for {symbol}.
                </p>
              )}
            </div>
            <div>
              {target(priceTargets?.mean) && (
                <>
                  <p className="pb-1 text-[9px] font-bold tracking-widest text-bb-text-sec">
                    PRICE TARGETS <span className="font-normal">against the price</span>
                  </p>
                  {(["high", "mean", "median", "low"] as const).map((k) => {
                    const t = target(priceTargets?.[k]);
                    const gap = t && price ? t / price - 1 : null;
                    return (
                      <LedgerRow
                        key={k}
                        colors={colors}
                        label={
                          { high: "Highest", mean: "Average", median: "Middle", low: "Lowest" }[k]
                        }
                        value={
                          <>
                            {fmtPerShare(t, currency)}
                            <span className={`ml-2 inline-block w-14 ${toneOf(gap)}`}>
                              {pctOf(gap, 1, true)}
                            </span>
                          </>
                        }
                      />
                    );
                  })}
                  <LedgerRow
                    colors={colors}
                    rule
                    label="Price"
                    value={
                      <>
                        {fmtPerShare(price, currency)}
                        <span className="ml-2 inline-block w-14" />
                      </>
                    }
                  />
                </>
              )}
              {now && all > 0 && (
                <>
                  <p className="pb-1 pt-4 text-[9px] font-bold tracking-widest text-bb-text-sec">
                    RATINGS <span className="font-normal">{all} analysts this month</span>
                  </p>
                  {RATINGS.map((r) => (
                    <LedgerRow
                      key={r.key}
                      colors={colors}
                      label={r.label}
                      value={
                        <>
                          {now[r.key] ?? 0}
                          <span className="ml-2 inline-block w-14 text-bb-text-sec">
                            {pctOf((now[r.key] ?? 0) / all, 0)}
                          </span>
                        </>
                      }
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
