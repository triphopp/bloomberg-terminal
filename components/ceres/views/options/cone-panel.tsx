"use client";

/**
 * OPT → CONE · 45D: how wide the options price the move from today out to 45 days, with the
 * last 45 days of closes in front of it on the same axis (`lib/move-cone.ts`).
 *
 * It draws the page's own ±1σ (the term rows, around the header's SPOT), so the cone, the
 * header, TERM · MOVE and the smile's ±SD lines agree on every listed expiry. Ten expiries
 * can stop short of 45 days (daily expiries: SPY, QQQ); only then the surface is read again
 * with `reach`. The closes are a background, not an input. Never a direction or a trade.
 */

import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useStockHistory } from "../../hooks/useStockData";
import {
  CONE_DTE,
  CONE_REACH,
  type ConePoint,
  joinRows,
  moveCone,
  needsReach,
  pastPath,
} from "../../lib/move-cone";
import { fmtPriceStd } from "../../lib/number-format";
import { SD_INSIDE } from "../../lib/options-term";
import { asOfDay } from "../../lib/saved-chain";
import { SCROLLBAR_THIN_LIGHTER } from "../../lib/style-constants";
import type { ceresColors } from "../../lib/theme-config";
import { SavedChainTag } from "./saved-chain-tag";
import { type TermModel, useTermStructure } from "./term-panel";

type Colors = typeof ceresColors.dark;

const TICKS = [-45, -30, -15, 0, 15, 30, 45];
const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const dayLabel = (iso: string) => `${Number(iso.slice(8))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
const range = (p: ConePoint, i: number) => {
  const l = p.levels[i];
  return l ? `${l.low == null ? "—" : fmtPriceStd(l.low)} – ${fmtPriceStd(l.high)}` : "—";
};

/**
 * The page's term rows, with the expiries they lack out to 45 days while `open`. Asked only
 * when the first ten stop short: each expiry is a Yahoo chain read.
 */
export function useConeRows(
  symbol: string | null,
  term: TermModel,
  open: boolean,
  refetchMs: number | false,
  saved: string
) {
  const short = open && needsReach(term.rows);
  const far = useTermStructure(
    short ? symbol : null,
    term.quotedOnly,
    refetchMs,
    saved,
    CONE_REACH
  );
  // Rows of another moment (one live, one saved) are never joined into one cone.
  const sameChain = (far.origin?.asOf ?? null) === (term.origin?.asOf ?? null);
  return {
    rows: short && sameChain ? joinRows(term.rows, far.rows) : term.rows,
    loading: term.loading || (short && far.loading),
    /** Why the later expiries are missing. */
    error: short ? far.error : null,
  };
}

export type ConeRows = ReturnType<typeof useConeRows>;

export function ConePanel({
  symbol,
  term,
  cone: { rows, loading, error },
  spot,
  colors,
  selectedExpiry,
  onSelectExpiry,
  onShowAll,
}: {
  symbol: string;
  term: TermModel;
  /** The page's ±1σ per expiry (`useConeRows`). */
  cone: ConeRows;
  /** The header's SPOT. */
  spot: number | null;
  colors: Colors;
  selectedExpiry: string | undefined;
  onSelectExpiry: (expiry: string) => void;
  /** Switch the page to ALL IV (the smile's toggle). */
  onShowAll: () => void;
}) {
  const today = asOfDay(term.origin?.asOf) ?? new Date().toISOString().slice(0, 10);
  const cone = moveCone(rows, spot, today);
  const bars = useStockHistory(symbol, "3mo", "1d").data?.quotes;

  if (!cone || loading) {
    const noQuotes = term.noQuotes && !loading;
    return (
      <div className="h-full flex flex-col items-center justify-center gap-2 px-6 text-center font-mono text-[11px] text-bb-text-sec">
        {loading
          ? "Loading the expiries out to 45 days…"
          : noQuotes
            ? "No two-sided quotes on any expiry: the US options market is closed, and Yahoo leaves placeholder IVs."
            : term.error
              ? `Expected move unavailable. ${term.error.message}`
              : "No expiry with an ATM IV, so no expected move."}
        {noQuotes && (
          <button type="button" onClick={onShowAll} className="text-bb-accent hover:opacity-70">
            SHOW ALL IV (Yahoo's last figures — unreliable)
          </button>
        )}
      </div>
    );
  }

  const { end } = cone;
  const last = cone.listed[cone.listed.length - 1];
  const past = pastPath(bars ?? [], cone.spot, today);
  const data = [
    ...past.filter((p) => p.days < 0),
    ...cone.points.map((p) => ({
      days: p.days,
      date: p.date,
      close: p.days === 0 ? cone.spot : undefined,
      sd1: p.levels[0] ? [p.levels[0].low ?? 0, p.levels[0].high] : [cone.spot, cone.spot],
      sd2: p.levels[1] ? [p.levels[1].low ?? 0, p.levels[1].high] : [cone.spot, cone.spot],
      point: p,
    })),
  ];
  const tick = { fill: colors.textSecondary, fontSize: 9 };
  // Price labels where the cone ends; the axis carries the rest.
  const ends = end.levels.flatMap((l) => [
    { key: `+${l.n}σ`, y: l.high },
    ...(l.low == null ? [] : [{ key: `−${l.n}σ`, y: l.low }]),
  ]);
  // Day 45 first: the figure the panel is for, whether or not an expiry falls on it.
  const table = [
    { p: end, expiry: null as string | null },
    ...cone.listed.map((p) => ({ p: p as ConePoint, expiry: p.expiry as string | null })),
  ];
  const how = end.held
    ? "held IV"
    : cone.listed.some((p) => p.days === CONE_DTE)
      ? "listed"
      : "between";

  return (
    <div className="h-full flex flex-col overflow-hidden font-mono text-[11px] text-bb-text">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-2 py-1 shrink-0 border-b border-bb-border whitespace-nowrap tabular-nums">
        <span className="font-bold text-bb-accent">EXPECTED MOVE · {CONE_DTE}D</span>
        <span className="text-bb-text-sec">to {end.date}</span>
        <span title="spot × ATM IV × √(45/365), the page's ±1σ rule">
          <span className="text-bb-text-sec">±1σ </span>
          {fmtPriceStd(end.levels[0].move)} ({end.movePct.toFixed(1)}%)
        </span>
        <span title={`About ${SD_INSIDE[1]} of outcomes inside, if the IV is right`}>
          <span className="text-bb-text-sec">{SD_INSIDE[1]} </span>
          {range(end, 0)}
        </span>
        <span title={`About ${SD_INSIDE[2]} of outcomes inside, if the IV is right`}>
          <span className="text-bb-text-sec">{SD_INSIDE[2]} </span>
          {range(end, 1)}
        </span>
        <SavedChainTag origin={term.origin} />
      </div>

      <div
        className="flex-1 min-h-[130px] px-1"
        role="img"
        aria-label={`Expected move cone of ${symbol}: ±1σ ${range(end, 0)} and ±2σ ${range(end, 1)} in ${CONE_DTE} days`}
      >
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 8, right: 84, bottom: 0, left: 0 }}>
            <CartesianGrid stroke={colors.border} vertical={false} />
            <XAxis
              dataKey="days"
              type="number"
              domain={[-CONE_DTE, CONE_DTE]}
              ticks={TICKS}
              tickFormatter={(d: number) =>
                d === 0 ? "today" : `${d > 0 ? "+" : "−"}${Math.abs(d)}D`
              }
              tick={tick}
              stroke={colors.textDisabled}
            />
            <YAxis
              domain={["auto", "auto"]}
              width={54}
              tickFormatter={(v: number) => fmtPriceStd(v)}
              tick={tick}
              stroke={colors.textDisabled}
            />
            <Tooltip
              cursor={{ stroke: colors.textDimmed }}
              content={({ active, payload }) => {
                const d = active ? (payload?.[0]?.payload as (typeof data)[number]) : null;
                if (!d) return null;
                const p = "point" in d ? d.point : null;
                return (
                  <div className="px-2 py-1 text-[10px] tabular-nums font-mono bg-bb-surface border border-bb-border text-bb-text">
                    <div className="font-bold">
                      {dayLabel(d.date)} · {d.days === 0 ? "today" : `${d.days}D`}
                    </div>
                    {d.close != null && (
                      <div>
                        {d.days === 0 ? "spot" : "close"} {fmtPriceStd(d.close)}
                      </div>
                    )}
                    {p && p.days > 0 && (
                      <>
                        <div>
                          ±1σ {fmtPriceStd(p.levels[0].move)} ({p.movePct.toFixed(1)}%)
                        </div>
                        <div>1σ {range(p, 0)}</div>
                        <div>2σ {range(p, 1)}</div>
                      </>
                    )}
                  </div>
                );
              }}
            />
            <Area
              dataKey="sd2"
              stroke="none"
              fill={colors.accentBlue}
              fillOpacity={0.16}
              activeDot={false}
              isAnimationActive={false}
            />
            <Area
              dataKey="sd1"
              stroke={colors.accentBlue}
              strokeWidth={1.5}
              fill={colors.accentBlue}
              fillOpacity={0.24}
              activeDot={false}
              isAnimationActive={false}
            />
            <ReferenceLine
              segment={[
                { x: 0, y: cone.spot },
                { x: CONE_DTE, y: cone.spot },
              ]}
              stroke={colors.textSecondary}
              strokeDasharray="6 4"
            />
            <Line
              dataKey="close"
              stroke={colors.text}
              strokeWidth={1.5}
              dot={false}
              activeDot={{ r: 3 }}
              isAnimationActive={false}
            />
            {cone.listed
              .filter((p) => p.days <= CONE_DTE)
              .flatMap((p) =>
                [p.levels[0].high, p.levels[0].low].map(
                  (y) =>
                    y != null && (
                      <ReferenceDot
                        key={`${p.expiry}:${y}`}
                        x={p.days}
                        y={y}
                        r={p.expiry === selectedExpiry ? 4 : 2.5}
                        fill={p.expiry === selectedExpiry ? colors.accent : colors.accentBlue}
                        stroke={colors.bg}
                      />
                    )
                )
              )}
            {ends.map((e) => (
              <ReferenceDot
                key={e.key}
                x={CONE_DTE}
                y={e.y}
                r={0}
                label={{
                  value: `${e.key} ${fmtPriceStd(e.y)}`,
                  position: "right",
                  fill: colors.text,
                  fontSize: 9,
                }}
              />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
      </div>

      <div className="shrink-0 max-h-[45%] overflow-auto" style={SCROLLBAR_THIN_LIGHTER}>
        <table className="w-full text-[10px] tabular-nums whitespace-nowrap">
          <thead className="sticky top-0 bg-bb-bg text-bb-text-sec">
            <tr>
              <th className="text-left font-normal px-2 py-0.5">EXPIRY</th>
              <th className="text-right font-normal px-1">DTE</th>
              <th className="text-right font-normal px-1">IV</th>
              <th className="text-right font-normal px-1">±1σ</th>
              <th className="text-right font-normal px-1">1σ RANGE</th>
              <th className="text-right font-normal px-2">2σ RANGE</th>
            </tr>
          </thead>
          <tbody>
            {table.map(({ p, expiry }) => {
              const on = expiry != null && expiry === selectedExpiry;
              return (
                <tr
                  key={expiry ?? "45"}
                  className={expiry ? "hover:bg-bb-hover" : "bg-bb-selected font-bold"}
                >
                  <td className="px-2 py-0.5">
                    {expiry ? (
                      <button
                        type="button"
                        aria-pressed={on}
                        title="Show this expiry in the smile and the workbench"
                        onClick={() => onSelectExpiry(expiry)}
                        className={on ? "text-bb-accent" : "text-bb-text"}
                      >
                        {expiry}
                      </button>
                    ) : (
                      <span title="between = no expiry falls on day 45: read between the two around it">
                        {p.date} · {how}
                      </span>
                    )}
                  </td>
                  <td className="text-right px-1 text-bb-text-sec">{p.days}</td>
                  <td className="text-right px-1">{p.iv == null ? "—" : `${p.iv.toFixed(1)}%`}</td>
                  <td className="text-right px-1">
                    {fmtPriceStd(p.levels[0].move)} · {p.movePct.toFixed(1)}%
                  </td>
                  <td className="text-right px-1">{range(p, 0)}</td>
                  <td className="text-right px-2 text-bb-text-sec">{range(p, 1)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="px-2 py-1 text-[9px] text-bb-text-sec whitespace-normal">
          {end.held && (
            <span className="text-bb-warn">
              No quoted expiry reaches {CONE_DTE} days: past {last?.expiry} its IV is held flat.{" "}
              {error ? `${error.message}. ` : ""}
            </span>
          )}
          Around spot {fmtPriceStd(cone.spot)}, no drift: how wide the options price the move, not
          where it goes. Dots = listed expiries; between them variance is linear in days. An
          earnings day inside the window is already in the IV of the expiries after it.
        </div>
      </div>
    </div>
  );
}
