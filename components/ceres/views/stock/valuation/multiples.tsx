"use client";

/**
 * The multiples of today beside the company's own past. The history is the one the chart's P/E
 * button reads (`backend/valuation_history.py`): each week's price over what was known that week.
 */

import { useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useStockQuote } from "../../../hooks/useStockData";
import { type ValuationData, type ValuationDist, displayCap } from "../../../lib/valuation";
import { LedgerRow } from "../../portfolio/ui/Section";
import { epsNames, streetPe } from "../eps";
import { fmtBig, pct, times } from "../format";
import {
  Choices,
  PICTURE_AND_FIGURES,
  Part,
  type TabProps,
  chartLook,
  useStockPart,
} from "../pieces";
import { useEps } from "../use-eps";
import type { RatiosPayload } from "../yahoo-rows";

type Measure = "pe" | "peg" | "erp" | "fcfYield";
type Week = { time: string } & Partial<Record<Measure, number | null>>;

const MEASURES: Record<Measure, { label: string; says: string; percent?: boolean }> = {
  pe: { label: "P/E", says: "Price ÷ earnings of the last 12 months" },
  peg: { label: "PEG", says: "P/E ÷ how fast 12-month earnings grew, in percent" },
  erp: {
    label: "EARNINGS YIELD − 10Y",
    says: "Earnings ÷ price, less the yield of the 10-year government bond",
    percent: true,
  },
  fcfYield: { label: "FCF YIELD", says: "Free cash flow a share ÷ price", percent: true },
};

const ORDER = Object.keys(MEASURES) as Measure[];
const HOUR = 3_600_000;

function History({
  data,
  street,
  colors,
}: { data: ValuationData; street: string; colors: TabProps["colors"] }) {
  const weeks = data.history as Week[];
  const known = ORDER.filter((m) => weeks.some((w) => w[m] != null));
  const [picked, setPicked] = useState<Measure>("pe");
  const measure = known.includes(picked) ? picked : (known[0] ?? "pe");
  const { says, percent } = MEASURES[measure];
  const dist: ValuationDist | null | undefined =
    data.bands?.[measure] ?? (measure === "pe" ? data.stats : null);
  const write = (v: number) => (percent ? pct(v, 1) : times(v, 1));
  // One early week at 700 times earnings would flatten the rest of the line.
  const cap =
    measure === "pe" || measure === "peg" ? displayCap(measure, dist) : Number.POSITIVE_INFINITY;
  const rows = weeks
    .filter((w) => w[measure] != null)
    .map((w) => ({ time: w.time, value: Math.min(w[measure] as number, cap) }));
  const look = chartLook(colors);
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-2">
        <Choices
          options={known.map((m) => [MEASURES[m].label, m] as const)}
          value={measure}
          onChange={setPicked}
        />
        {rows.length > 0 && (
          <span className="text-[9px] text-bb-text-sec">
            {says}
            {street && measure !== "fcfYield" ? `, ${street}` : ""} · weekly since{" "}
            {rows[0].time.slice(0, 7)}
          </span>
        )}
      </div>
      <ResponsiveContainer width="100%" height={250}>
        <LineChart data={rows} margin={{ top: 5, right: 5, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke={colors.border} vertical={false} />
          <XAxis
            dataKey="time"
            tick={look.tick}
            tickLine={false}
            axisLine={false}
            minTickGap={60}
            tickFormatter={(t: string) => t.slice(0, 7)}
          />
          <YAxis
            tick={look.tick}
            tickLine={false}
            axisLine={false}
            width={56}
            domain={["auto", "auto"]}
            tickFormatter={write}
          />
          <Tooltip
            {...look.tooltip}
            cursor={{ stroke: colors.textDimmed }}
            formatter={(v: number) => [
              v === cap ? `above ${write(cap)}` : write(v),
              MEASURES[measure].label,
            ]}
          />
          {dist &&
            ([dist.p10, dist.median, dist.p90] as const).map((y, i) => (
              <ReferenceLine
                key={["low", "middle", "high"][i]}
                y={y}
                stroke={colors.textSecondary}
                strokeDasharray={i === 1 ? undefined : "4 4"}
                strokeOpacity={0.6}
              />
            ))}
          <Line
            dataKey="value"
            stroke={colors.accent}
            strokeWidth={1.4}
            dot={false}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
      {dist && (
        <p className="pt-1 text-[11px] text-bb-text-sec">
          Now {write(dist.current)}: above {Math.round(dist.currentPct)}% of its own weeks. Middle{" "}
          {write(dist.median)}; eight weeks in ten were between {write(dist.p10)} and{" "}
          {write(dist.p90)} (dashed).
        </p>
      )}
    </div>
  );
}

export function Multiples({ symbol, books, colors }: TabProps) {
  const ratios = useStockPart<RatiosPayload>("ratios", symbol);
  const history = useStockPart<ValuationData>("pe-history", symbol, HOUR);
  const quote = useStockQuote(symbol).data;
  const names = epsNames(useEps(symbol).data);
  const v = ratios.data?.valuation;
  const rows: [string, string, string?][] = [
    [`P/E, last 12 months${names.filed}`, times(v?.trailingPE)],
    ...(names.year == null
      ? []
      : ([
          [
            `P/E, last 12 months${names.street}`,
            times(streetPe(quote?.regularMarketPrice, names)),
            names.why ?? undefined,
          ],
        ] as [string, string, string?][])),
    [`P/E, next year expected${names.street}`, times(v?.forwardPE), names.why ?? undefined],
    ["PEG", times(v?.pegRatio), "Yahoo's: P/E ÷ expected growth of earnings"],
    ["EV ÷ EBITDA", times(v?.enterpriseToEbitda)],
    ["EV ÷ revenue", times(v?.enterpriseToRevenue)],
    ["Price ÷ sales", times(v?.priceToSalesTrailing12Months)],
    ["Price ÷ book", times(v?.priceToBook)],
    ["Enterprise value", fmtBig(quote?.enterpriseValue, books), "Market value plus debt less cash"],
    ["Market value", fmtBig(quote?.marketCap, quote?.currency)],
  ];
  return (
    <div className={PICTURE_AND_FIGURES}>
      <Part
        what="The P/E history"
        query={history}
        empty={{
          when: (d) => !d.history?.length,
          say: "No history: it needs earnings above zero on record.",
        }}
      >
        {(data) => (
          <History data={data} street={names.street.replace(/[ ()]/g, "")} colors={colors} />
        )}
      </Part>
      <div>
        <p className="pb-1 text-[9px] font-bold tracking-widest text-bb-text-sec">TODAY</p>
        {rows.map(([label, value, title]) => (
          <LedgerRow key={label} label={label} value={value} title={title} colors={colors} />
        ))}
      </div>
    </div>
  );
}
