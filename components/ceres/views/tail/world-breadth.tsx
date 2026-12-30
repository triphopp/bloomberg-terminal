"use client";

/**
 * STOCK MARKETS THAT ARE FALLING — 42 countries, one vote each (2026-12-28).
 *
 * One unit on the whole panel: a number of markets. The count in each market's own
 * currency leads, because that is what "the market is falling" means to people there; the
 * dollar count stands under it, because the two part when the dollar moves. It is our own
 * count and context only: no line to cross, no signal, not in the risk level.
 */

import type { components } from "@/lib/api-types.gen";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { apiGet, errorText } from "../../lib/api";
import { dayMonth, dollarLine, monthMarks, spreadLabels, yearLine } from "../../lib/world-breadth";
import { Card } from "../portfolio/ui/Section";
import { Sub, Waiting, colors } from "./ui";

type Schemas = components["schemas"];
type Breadth = Schemas["WorldBreadth"];

const TITLE = "STOCK MARKETS THAT ARE FALLING";
const HEIGHT = 96; // = h-24

export function useWorldBreadth() {
  return useQuery<Schemas["WorldBreadthOut"]>({
    queryKey: ["world-breadth"],
    queryFn: ({ signal }) => apiGet("/api/world-breadth", signal),
    staleTime: 10 * 60_000,
    // The first pull runs behind the answer: ask again until it is in.
    refetchInterval: (q) => (q.state.data?.pending ? 3000 : 30 * 60_000),
  });
}

const STATES = [
  {
    key: "down",
    word: "Falling",
    rule: "below both averages",
    fill: "bg-bb-down-soft",
    mark: "fill-bb-down-soft",
  },
  {
    key: "mixed",
    word: "Mixed",
    rule: "between the two",
    fill: "bg-bb-text-dim",
    mark: "fill-bb-text-dim",
  },
  {
    key: "up",
    word: "Rising",
    rule: "above both averages",
    fill: "bg-bb-up-soft",
    mark: "fill-bb-up-soft",
  },
] as const;

function CountBar({ b }: { b: Breadth }) {
  const named = (key: string) =>
    b.markets
      .filter((m) => m.local === key)
      .map((m) => m.name)
      .join(", ");
  const spoken = STATES.map((s) => `${s.word} ${b.local[s.key]}`).join(", ");
  return (
    <div className="font-mono text-[10px]">
      <svg className="block h-[10px] w-full" role="img" aria-label={spoken}>
        {STATES.map((s, i) => {
          const before = STATES.slice(0, i).reduce((sum, p) => sum + b.local[p.key], 0);
          return (
            <rect
              key={s.key}
              x={`${(before / b.total) * 100}%`}
              width={`${(b.local[s.key] / b.total) * 100}%`}
              height="100%"
              className={`${s.mark} stroke-bb-bg`}
              strokeWidth={2}
            >
              <title>{`${s.word}, ${s.rule}: ${named(s.key)}`}</title>
            </rect>
          );
        })}
      </svg>
      <div className="flex flex-wrap gap-x-4 pt-1.5">
        {STATES.map((s) => (
          <span key={s.key} title={named(s.key)}>
            <span className={`mr-1.5 inline-block h-[7px] w-[7px] ${s.fill}`} />
            {s.word} <b>{b.local[s.key]}</b>
          </span>
        ))}
      </div>
      {b.local.down > 0 && (
        <p className="pt-2 leading-relaxed text-bb-text-sec">Falling: {named("down")}</p>
      )}
    </div>
  );
}

function YearChart({ b }: { b: Breadth }) {
  const [at, setAt] = useState<number | null>(null);
  const days = b.history;
  const n = days.length;
  if (n < 2) return null;
  const y = (v: number) => HEIGHT * (1 - v / b.total);
  const path = (key: "local" | "usd") =>
    days.map((d, i) => `${i ? "L" : "M"}${i},${y(d[key]).toFixed(1)}`).join("");
  const last = days[n - 1];
  const [localTop, usdTop] = spreadLabels(y(last.local), y(last.usd), 12, HEIGHT);
  const picked = at === null ? null : days[at];
  return (
    <div className="font-mono text-[9px]">
      <Sub
        right={
          picked &&
          `${dayMonth(picked.date)} · ${picked.local} own currency · ${picked.usd} in dollars`
        }
      >
        Markets falling, past year
      </Sub>
      <p className="pb-2 text-[10px]">{yearLine(days)}</p>
      <div className="grid grid-cols-[18px_minmax(0,1fr)_104px] gap-x-1.5">
        <svg className="block h-24 w-full overflow-visible fill-bb-text-sec" aria-hidden="true">
          {[b.total, b.total / 2, 0].map((v) => (
            <text key={v} x="100%" y={y(v)} textAnchor="end" dominantBaseline="central">
              {Math.round(v)}
            </text>
          ))}
        </svg>
        <div
          className="h-24"
          onPointerMove={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            const i = Math.round(((e.clientX - box.left) / box.width) * (n - 1));
            setAt(Math.min(Math.max(i, 0), n - 1));
          }}
          onPointerLeave={() => setAt(null)}
        >
          <svg
            viewBox={`0 0 ${n - 1} ${HEIGHT}`}
            preserveAspectRatio="none"
            className="block h-full w-full overflow-visible"
            role="img"
            aria-label={`Markets falling, past year: now ${last.local} of ${b.total} in their own currency, ${last.usd} in US dollars. ${yearLine(days)}`}
          >
            {[b.total, b.total / 2, 0].map((v) => (
              <line
                key={v}
                x1={0}
                x2={n - 1}
                y1={y(v)}
                y2={y(v)}
                className="stroke-bb-border"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {picked && at !== null && (
              <line
                x1={at}
                x2={at}
                y1={0}
                y2={HEIGHT}
                className="stroke-bb-text-dim"
                vectorEffect="non-scaling-stroke"
              />
            )}
            <path
              d={path("usd")}
              fill="none"
              className="stroke-bb-text-sec"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
            />
            <path
              d={path("local")}
              fill="none"
              className="stroke-bb-blue"
              strokeWidth={2}
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
        </div>
        <svg className="block h-24 w-full overflow-visible" aria-hidden="true">
          <line
            x1={0}
            x2={8}
            y1={localTop}
            y2={localTop}
            className="stroke-bb-blue"
            strokeWidth={2}
          />
          <text x={12} y={localTop} dominantBaseline="central" className="fill-bb-text">
            <tspan className="font-bold">{last.local}</tspan> own currency
          </text>
          <line x1={0} x2={8} y1={usdTop} y2={usdTop} className="stroke-bb-text-sec" />
          <text x={12} y={usdTop} dominantBaseline="central" className="fill-bb-text-sec">
            <tspan className="font-bold">{last.usd}</tspan> in dollars
          </text>
        </svg>
        <span />
        <svg className="block h-[14px] w-full overflow-visible fill-bb-text-sec" aria-hidden="true">
          {monthMarks(days).map((m) => (
            <text key={m.index} x={`${(m.index / (n - 1)) * 100}%`} y={11} textAnchor="middle">
              {m.label}
            </text>
          ))}
        </svg>
      </div>
    </div>
  );
}

const NOTE = (
  <>
    A market is falling when its price is below both its average of the last 50 days and its average
    of the last 200 days, rising when it is above both, mixed when it is between them. Each of the
    42 markets counts once, whatever its size, and is read on one US-listed country fund. Own
    currency = the fund's price divided by the exchange rate. Closed sessions only, dividends left
    out. This is our own count. BofA has a rule of the same kind, on other indices and as a net
    figure (falling minus rising), so its number differs from this one, by 6 to 28 points when
    compared in 2026. It describes prices that have already moved. It is no forecast, and it is not
    counted in the risk level.
  </>
);

export function WorldBreadthPanel() {
  const { data, error } = useWorldBreadth();
  const b = data?.breadth;
  if (!b) {
    const failed = error ? errorText(error) : data && !data.pending ? data.error : null;
    return <Waiting title={TITLE} error={failed} />;
  }
  return (
    <Card
      title={TITLE}
      sub={`our own count, ${b.total} country funds · ${dayMonth(b.as_of)}${
        data.error ? ` · last pull failed (${data.error})` : ""
      }${b.missing.length ? ` · no prices for ${b.missing.join(", ")}` : ""}`}
      note={NOTE}
      colors={colors}
    >
      <div className="grid grid-cols-1 items-start gap-x-10 gap-y-5 lg:grid-cols-2">
        <div>
          <p className="font-mono text-[15px] font-bold leading-tight">
            {b.local.down} of {b.total} stock markets are falling
          </p>
          <p className="pb-3 pt-1 font-mono text-[10px] text-bb-text-sec">
            {dollarLine(b.local.down, b.usd.down)}
          </p>
          <CountBar b={b} />
        </div>
        <YearChart b={b} />
      </div>
    </Card>
  );
}
