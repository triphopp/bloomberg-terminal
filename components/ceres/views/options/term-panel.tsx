"use client";

/**
 * OPT → TERM STRUCTURE · EXPECTED MOVE.
 *
 * Reads `/api/options/{symbol}/surface` (Yahoo IV per contract, first ten
 * expiries) through `lib/options-term.ts`. Clicking an expiry moves the IV
 * smile and the workbench below to it — one expiry for the whole page.
 */

import { RefreshCw } from "lucide-react";
import { useMemo } from "react";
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
import { useOptionsSurface } from "../../hooks/useStockData";
import { fmtPriceStd } from "../../lib/number-format";
import { type SurfacePoint, type TermRow, termShape, termStructure } from "../../lib/options-term";
import { type ChainOrigin, asOfDay } from "../../lib/saved-chain";
import { SCROLLBAR_THIN_LIGHTER } from "../../lib/style-constants";
import { listedStrikes } from "../../lib/surface-columns";
import type { ceresColors } from "../../lib/theme-config";
import { SavedChainTag } from "./saved-chain-tag";

type Colors = typeof ceresColors.dark;

interface SurfacePayload extends Partial<ChainOrigin> {
  symbol: string;
  spot: number;
  surface: SurfacePoint[];
  expirations: string[];
}

const ATM_COLOR = "#FF9800";
const PUT_COLOR = "#FF6B6B";
const CALL_COLOR = "#4CC9F0";

const pct = (v: number | null, dp = 1) => (v == null ? "—" : `${v.toFixed(dp)}%`);
const vp = (v: number | null) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(1)}`);

/** `quotedOnly` is the IV smile's QUOTED / ALL IV switch — one rule for the page. */
export function useTermStructure(
  symbol: string | null,
  quotedOnly: boolean,
  refetchMs: number | false = false,
  saved?: string,
  /** Read on past the first ten expiries, to the first one this many days out. */
  reach?: number
) {
  const query = useOptionsSurface(symbol, !!symbol, refetchMs, saved, reach);
  const data = query.data as SurfacePayload | undefined;
  const rows = useMemo<TermRow[]>(
    () =>
      data && data.symbol === symbol
        ? termStructure(
            data.surface ?? [],
            data.spot,
            data.expirations ?? [],
            asOfDay(data.asOf),
            quotedOnly
          )
        : [],
    [data, symbol, quotedOnly]
  );
  return {
    rows,
    quotedOnly,
    /** Every contract was dropped for want of a bid and an ask — the market is shut. */
    noQuotes: rows.length > 0 && rows.every((r) => r.n === 0 && r.unquoted > 0),
    shape: useMemo(() => termShape(rows), [rows]),
    spot: data?.symbol === symbol ? data.spot : null,
    origin: data?.symbol === symbol ? data : null,
    /** Every strike these expiries list, quoted or not (the vol surface's columns). */
    strikes: useMemo(
      () => (data && data.symbol === symbol ? listedStrikes(data.surface ?? []) : []),
      [data, symbol]
    ),
    loading: query.isPending && !!symbol,
    fetching: query.isFetching,
    /** ms epoch of the last successful read (0 = none yet). */
    updatedAt: query.dataUpdatedAt,
    error: query.error as Error | null,
    refetch: () => void query.refetch(),
  };
}

export type TermModel = ReturnType<typeof useTermStructure>;

export function TermPanel({
  model,
  colors,
  selectedExpiry,
  onSelectExpiry,
  onShowAll,
}: {
  model: TermModel;
  colors: Colors;
  selectedExpiry: string | undefined;
  onSelectExpiry: (expiry: string) => void;
  /** Switch the page to ALL IV (the smile's toggle). */
  onShowAll: () => void;
}) {
  const { rows, shape, spot, loading, fetching, error } = model;
  const chartRows = rows
    .filter((r) => r.days > 0 && r.atmIv != null)
    .map((r) => ({
      label: `${r.expiry.slice(5)} · ${r.days}D`,
      expiry: r.expiry,
      atm: r.atmIv,
      put90: r.put90,
      call110: r.call110,
    }));
  const selectedLabel = chartRows.find((r) => r.expiry === selectedExpiry)?.label;
  const sec = { color: colors.textSecondary };

  return (
    <div
      className="h-full flex flex-col overflow-hidden font-mono text-[11px]"
      style={{ background: "#000" }}
    >
      <div
        className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-2 py-1 shrink-0 border-b whitespace-nowrap"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold" style={{ color: ATM_COLOR }}>
          TERM STRUCTURE
        </span>
        <span style={sec}>· EXPECTED MOVE</span>
        {shape && (
          <span
            title={`Front ${shape.front.expiry} ATM ${pct(shape.front.atmIv)} vs back ${shape.back.expiry} ATM ${pct(shape.back.atmIv)} (±1 vol pt = FLAT)`}
            style={{
              color:
                shape.shape === "BACKWARDATION"
                  ? colors.negative
                  : shape.shape === "CONTANGO"
                    ? colors.positive
                    : colors.textSecondary,
            }}
          >
            {shape.shape}
          </span>
        )}
        <SavedChainTag origin={model.origin} />
        <span
          className="ml-auto"
          style={sec}
          title="Yahoo's IV per contract, not the CRR/B-76 IV of the smile panel. QUOTED = two-sided quotes only; switch with QUOTED / ALL IV on the smile"
        >
          YF IV · {model.quotedOnly ? "QUOTED" : "ALL"}
        </span>
        <button
          type="button"
          aria-label="Refresh term structure"
          onClick={model.refetch}
          className="hover:opacity-70"
        >
          <RefreshCw
            className={`h-3 w-3 ${fetching ? "animate-spin" : ""}`}
            style={{ color: colors.textSecondary }}
          />
        </button>
      </div>

      {loading ? (
        <div className="flex-1 flex items-center justify-center" style={sec}>
          Loading term structure…
        </div>
      ) : error && !rows.length ? (
        <div className="flex-1 flex items-center justify-center px-4 text-center" style={sec}>
          Term structure unavailable. {error.message}
        </div>
      ) : !rows.length ? (
        <div className="flex-1 flex items-center justify-center" style={sec}>
          No expiries.
        </div>
      ) : model.noQuotes ? (
        <div
          className="flex-1 flex flex-col items-center justify-center gap-2 px-6 text-center"
          style={sec}
        >
          <span>
            No two-sided quotes on any expiry — the US options market is closed (Yahoo zeroes bid
            and ask outside 09:30–16:00 ET and leaves placeholder IVs).
          </span>
          <button
            type="button"
            onClick={onShowAll}
            className="hover:opacity-70"
            style={{ color: ATM_COLOR }}
          >
            SHOW ALL IV (Yahoo's last figures — unreliable)
          </button>
        </div>
      ) : (
        <>
          <div
            className="shrink-0 px-1"
            style={{ height: 150 }}
            role="img"
            aria-label="ATM implied volatility by expiry, with the 90% put and 110% call IV"
          >
            {chartRows.length >= 2 ? (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartRows} margin={{ top: 8, right: 10, bottom: 0, left: 0 }}>
                  <CartesianGrid stroke="#1a1a1a" vertical={false} />
                  <XAxis
                    dataKey="label"
                    tick={{ fill: colors.textSecondary, fontSize: 9 }}
                    interval="preserveStartEnd"
                    stroke="#333"
                  />
                  <YAxis
                    tick={{ fill: colors.textSecondary, fontSize: 9 }}
                    width={36}
                    stroke="#333"
                    domain={["auto", "auto"]}
                    tickFormatter={(v: number) => `${v.toFixed(0)}%`}
                  />
                  <Tooltip
                    contentStyle={{
                      background: "#0a0a0a",
                      border: `1px solid ${colors.border}`,
                      fontSize: 10,
                    }}
                    formatter={(v, name) => [pct(typeof v === "number" ? v : null), String(name)]}
                  />
                  {selectedLabel && (
                    <ReferenceLine x={selectedLabel} stroke="#555" strokeDasharray="2 2" />
                  )}
                  <Line
                    dataKey="put90"
                    name="90% PUT"
                    stroke={PUT_COLOR}
                    strokeDasharray="3 3"
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                  <Line
                    dataKey="call110"
                    name="110% CALL"
                    stroke={CALL_COLOR}
                    strokeDasharray="3 3"
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                  <Line
                    dataKey="atm"
                    name="ATM"
                    stroke={ATM_COLOR}
                    strokeWidth={2}
                    dot={{ r: 2 }}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center" style={sec}>
                Fewer than two expiries with an ATM IV.
              </div>
            )}
          </div>
          <div className="flex-1 min-h-0 overflow-auto" style={SCROLLBAR_THIN_LIGHTER}>
            <table className="w-full text-[10px] tabular-nums whitespace-nowrap">
              <thead className="sticky top-0" style={{ background: "#000" }}>
                <tr style={sec}>
                  <th className="text-left font-normal px-2 py-0.5">EXPIRY</th>
                  <th className="text-right font-normal px-1">DTE</th>
                  <th className="text-right font-normal px-1" style={{ color: ATM_COLOR }}>
                    ATM
                  </th>
                  <th className="text-right font-normal px-1" style={{ color: PUT_COLOR }}>
                    90P
                  </th>
                  <th className="text-right font-normal px-1" style={{ color: CALL_COLOR }}>
                    110C
                  </th>
                  <th
                    className="text-right font-normal px-1"
                    title="90% put IV − 110% call IV, vol points"
                  >
                    SKEW
                  </th>
                  <th
                    className="text-right font-normal px-1"
                    title="±1σ to expiry = spot · ATM IV · √(days/365) — about 68% of outcomes inside if the IV is right"
                  >
                    ±1σ
                  </th>
                  <th className="text-right font-normal px-2">RANGE</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const on = r.expiry === selectedExpiry;
                  return (
                    <tr
                      key={r.expiry}
                      className="hover:bg-[#111]"
                      style={{ background: on ? "#1a1205" : undefined }}
                    >
                      <td className="px-2 py-0.5">
                        <button
                          type="button"
                          aria-pressed={on}
                          title="Show this expiry in the smile and the workbench"
                          onClick={() => onSelectExpiry(r.expiry)}
                          style={{ color: on ? ATM_COLOR : colors.text }}
                        >
                          {r.expiry}
                        </button>
                      </td>
                      <td className="text-right px-1" style={sec}>
                        {r.days}
                      </td>
                      <td className="text-right px-1" style={{ color: ATM_COLOR }}>
                        {pct(r.atmIv)}
                      </td>
                      <td className="text-right px-1">{pct(r.put90)}</td>
                      <td className="text-right px-1">{pct(r.call110)}</td>
                      <td
                        className="text-right px-1"
                        style={{
                          color:
                            r.skew == null
                              ? colors.textSecondary
                              : r.skew > 0
                                ? PUT_COLOR
                                : CALL_COLOR,
                        }}
                      >
                        {vp(r.skew)}
                      </td>
                      <td className="text-right px-1">
                        {r.move == null ? "—" : `${fmtPriceStd(r.move)} · ${pct(r.movePct)}`}
                      </td>
                      <td className="text-right px-2" style={sec}>
                        {r.low == null || r.high == null
                          ? "—"
                          : `${fmtPriceStd(r.low)} – ${fmtPriceStd(r.high)}`}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {spot != null && (
              <div className="px-2 py-1 text-[9px]" style={sec}>
                Spot {fmtPriceStd(spot)} · ATM = IV at moneyness 0 between the bracketing strikes,
                mean of call and put · 90P / 110C = put IV at −10%, call IV at +10% · first 10
                expiries
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
