"use client";

/**
 * OPT → GEX: gamma exposure of the near expiries (`/api/options/{symbol}/gex`,
 * engine `backend/analytics/gex.py`, OI kept from the last US session by
 * `backend/option_oi.py`).
 *
 * Context, not a signal: the sign rests on an assumed dealer side (long calls,
 * short puts) that open interest cannot confirm — the panel says so in its
 * footer, and `gross` is shown beside `net` because it needs no assumption.
 */

import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { fmtPriceStd, numberFormat } from "../../lib/number-format";
import { SCROLLBAR_THIN_LIGHTER } from "../../lib/style-constants";
import { verdict } from "../../lib/tape-check";
import type { bloombergColors } from "../../lib/theme-config";
import { VERDICT_COLOR, useHedgeTest } from "./tape-panel";

type Colors = typeof bloombergColors.dark;

interface StrikeRow {
  strike: number;
  callGex: number;
  putGex: number;
  netGex: number;
  callOi: number;
  putOi: number;
}

export interface GexPayload {
  symbol: string;
  available: boolean;
  reason?: string;
  spot?: number;
  oiAsOf?: string;
  capturedAt?: string;
  /** Share of kept contracts with a two-sided quote at capture (backend retakes < 0.5 every 5 min). */
  quotedShare?: number | null;
  live?: boolean;
  maxDte?: number;
  convention?: string;
  units?: string;
  contracts?: number;
  net?: number;
  gross?: number;
  callGex?: number;
  putGex?: number;
  zeroGamma?: number | null;
  callWall?: number | null;
  putWall?: number | null;
  strikes?: StrikeRow[];
  expiries?: { expiry: string; days: number; netGex: number; gross: number; share: number }[];
  profile?: { spot: number; netGex: number }[];
  notes?: string[];
}

const POS = "#26A69A";
const NEG = "#EF5350";
const ACCENT = "#FF9800";
const DTE_CHOICES = [7, 30, 60] as const;

const M1 = numberFormat(1, 1);
const INT = numberFormat(0, 0);
/** $ → millions, 1 dp; the unit is in the label, never a suffix on the value. */
const mn = (v: number | null | undefined) => {
  if (v == null || !Number.isFinite(v)) return "—";
  const m = v / 1e6;
  return M1.format(Math.abs(m) < 0.05 ? 0 : m); // no "-0.0"
};
const axisMn = (v: number) => {
  const a = Math.abs(v);
  return a >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : a >= 1e6 ? `${(v / 1e6).toFixed(0)}M` : `${v}`;
};

export function useGex(symbol: string | null, enabled: boolean, maxDte: number) {
  return useQuery<GexPayload, Error>({
    queryKey: ["options", "gex", symbol, maxDte],
    queryFn: async ({ signal }) => {
      const res = await fetch(
        `/api/options/gex?symbol=${encodeURIComponent(symbol ?? "")}&maxDte=${maxDte}`,
        { signal }
      );
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `GEX failed (${res.status})`);
      return body as GexPayload;
    },
    enabled: enabled && !!symbol,
    staleTime: 2 * 60_000,
    // During the session the backend re-reads Yahoo at most hourly; a 5-min poll costs nothing then.
    refetchInterval: (q) => (q.state.data?.live ? 5 * 60_000 : false),
    retry: false,
  });
}

/** Chart tooltip with its own colours — recharts' default draws the item text
 *  in the series colour (none for a Cell bar → black on the dark panel). */
function GexTip({
  title,
  rows,
  colors,
}: {
  title: string;
  rows: [label: string, value: string, color?: string][];
  colors: Colors;
}) {
  return (
    <div
      className="px-2 py-1 text-[10px] tabular-nums font-mono"
      style={{ background: "#0a0a0a", border: `1px solid ${colors.border}`, color: colors.text }}
    >
      <div className="font-bold mb-0.5" style={{ color: ACCENT }}>
        {title}
      </div>
      {rows.map(([label, value, color]) => (
        <div key={label} className="flex justify-between gap-3">
          <span style={{ color: colors.textSecondary }}>{label}</span>
          <span style={{ color: color ?? colors.text }}>{value}</span>
        </div>
      ))}
    </div>
  );
}

export function GexPanel({
  symbol,
  colors,
  onOpenTape,
}: {
  symbol: string;
  colors: Colors;
  /** Opens OPT → TAPE · HEDGE CHECK (the chip beside the regime). */
  onOpenTape?: () => void;
}) {
  const [maxDte, setMaxDte] = useState<number>(() => {
    if (typeof window === "undefined") return 60;
    const v = Number(localStorage.getItem("bloomberg_opt_gex_dte"));
    return (DTE_CHOICES as readonly number[]).includes(v) ? v : 60;
  });
  const pickDte = (v: number) => {
    setMaxDte(v);
    try {
      localStorage.setItem("bloomberg_opt_gex_dte", String(v));
    } catch {
      /* ignore */
    }
  };
  const q = useGex(symbol, true, maxDte);
  const d = q.data;
  // Whether the stock's tape shows the hedging the sign assumes (TAPE panel).
  const tape = verdict(useHedgeTest(symbol).data);
  const sec = { color: colors.textSecondary };
  const spot = d?.spot ?? null;
  const net = d?.net ?? null;
  const empty = !!d?.available && !d.contracts;
  const regime = net == null || empty ? null : net >= 0 ? "LONG Γ" : "SHORT Γ";
  const pct = (level: number | null | undefined) =>
    level == null || !spot ? "" : ` (${(((level - spot) / spot) * 100).toFixed(1)}%)`;

  return (
    <div
      className="h-full flex flex-col overflow-hidden font-mono text-[11px]"
      style={{ background: "#000" }}
    >
      <div
        className="flex items-center gap-2 px-2 py-1 shrink-0 border-b whitespace-nowrap overflow-hidden"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold" style={{ color: ACCENT }}>
          GAMMA EXPOSURE
        </span>
        {regime && (
          <span
            style={{ color: net != null && net >= 0 ? POS : NEG }}
            title={
              net != null && net >= 0
                ? "Net long gamma under the convention: hedging leans against moves (buy falls, sell rises) — moves tend to be damped"
                : "Net short gamma under the convention: hedging goes with moves (sell falls, buy rises) — moves tend to be amplified"
            }
          >
            {regime}
          </span>
        )}
        {regime && onOpenTape && (
          <button
            type="button"
            onClick={onOpenTape}
            className="hover:opacity-70"
            style={{ color: VERDICT_COLOR[tape.kind] ?? colors.textSecondary }}
            title={`${tape.detail} Click for TAPE · HEDGE CHECK.`}
          >
            {tape.chip}
          </button>
        )}
        <span className="ml-auto" style={sec}>
          ≤
        </span>
        {DTE_CHOICES.map((v) => (
          <button
            key={v}
            type="button"
            aria-pressed={maxDte === v}
            onClick={() => pickDte(v)}
            style={{ color: maxDte === v ? ACCENT : colors.textSecondary }}
            title={`Expiries within ${v} days`}
          >
            {v}D
          </button>
        ))}
        <button
          type="button"
          aria-label="Refresh gamma exposure"
          onClick={() => void q.refetch()}
          className="hover:opacity-70"
        >
          <RefreshCw
            className={`h-3 w-3 ${q.isFetching ? "animate-spin" : ""}`}
            style={{ color: colors.textSecondary }}
          />
        </button>
      </div>

      {q.isPending ? (
        <div className="flex-1 flex items-center justify-center px-4 text-center" style={sec}>
          Loading gamma exposure… (in US hours the first read takes up to a dozen expiries from
          Yahoo)
        </div>
      ) : q.error ? (
        <div className="flex-1 flex items-center justify-center px-4 text-center" style={sec}>
          GEX unavailable. {q.error.message}
        </div>
      ) : !d?.available ? (
        <div className="flex-1 flex items-center justify-center px-6 text-center" style={sec}>
          {d?.reason ?? "No data."}
        </div>
      ) : empty ? (
        <div className="flex-1 flex items-center justify-center px-6 text-center" style={sec}>
          No contract with open interest expires within {maxDte} days in the session of {d.oiAsOf}.
          Pick a longer window.
        </div>
      ) : (
        <div className="flex-1 min-h-0 overflow-y-auto" style={SCROLLBAR_THIN_LIGHTER}>
          {d.quotedShare != null && d.quotedShare < 0.5 && (
            <div
              className="px-2 py-1 text-[10px] border-b"
              style={{ borderColor: colors.border, color: ACCENT }}
            >
              THIN QUOTES — only {(d.quotedShare * 100).toFixed(1)}% of contracts had a bid and an
              ask when this was captured, so the IVs come from a few strikes. Retaken every 5 min
              until half are quoted.
            </div>
          )}
          {/* key levels */}
          <div
            className="flex flex-wrap gap-x-4 gap-y-0.5 px-2 py-1 text-[10px] tabular-nums border-b"
            style={{ borderColor: colors.border }}
          >
            <Level
              label="NET $M/1%"
              value={mn(d.net)}
              color={net != null && net >= 0 ? POS : NEG}
              sec={sec}
            />
            <Level label="GROSS $M/1%" value={mn(d.gross)} sec={sec} colors={colors} />
            <Level
              label="ZERO Γ"
              value={
                d.zeroGamma != null ? `${fmtPriceStd(d.zeroGamma)}${pct(d.zeroGamma)}` : "none ±15%"
              }
              color={ACCENT}
              sec={sec}
            />
            <Level
              label="CALL WALL"
              value={d.callWall != null ? `${fmtPriceStd(d.callWall)}${pct(d.callWall)}` : "—"}
              color={POS}
              sec={sec}
            />
            <Level
              label="PUT WALL"
              value={d.putWall != null ? `${fmtPriceStd(d.putWall)}${pct(d.putWall)}` : "—"}
              color={NEG}
              sec={sec}
            />
            <Level
              label="OI AS OF"
              value={`${d.oiAsOf ?? "—"} · ${d.live ? "LIVE" : "KEPT"}`}
              sec={sec}
              colors={colors}
              title={`Captured ${d.capturedAt} UTC · ${d.contracts} contracts · Yahoo shows OI only in US hours; outside them the last session's reading is used`}
            />
          </div>

          {/* by strike */}
          <div className="px-2 pt-1" style={sec}>
            NET GEX BY STRIKE · $ per 1% move
          </div>
          <div style={{ height: 170 }} role="img" aria-label="Net gamma exposure by strike">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={d.strikes ?? []} margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="#1a1a1a" vertical={false} />
                <XAxis
                  dataKey="strike"
                  type="number"
                  domain={["dataMin", "dataMax"]}
                  tick={{ fill: colors.textSecondary, fontSize: 9 }}
                  stroke="#333"
                  tickFormatter={(v: number) => String(v)}
                />
                <YAxis
                  tick={{ fill: colors.textSecondary, fontSize: 9 }}
                  width={40}
                  stroke="#333"
                  tickFormatter={axisMn}
                />
                <Tooltip
                  cursor={{ fill: "rgba(255,255,255,0.06)" }}
                  isAnimationActive={false}
                  content={({ active, payload }) => {
                    const r = active ? (payload?.[0]?.payload as StrikeRow | undefined) : undefined;
                    if (!r) return null;
                    return (
                      <GexTip
                        colors={colors}
                        title={`STRIKE ${fmtPriceStd(r.strike)}`}
                        rows={[
                          ["NET", `${mn(r.netGex)} $M / 1%`, r.netGex >= 0 ? POS : NEG],
                          ["CALL", `${mn(r.callGex)} $M`, POS],
                          ["PUT", `${mn(r.putGex)} $M`, NEG],
                          ["OI CALL", INT.format(r.callOi)],
                          ["OI PUT", INT.format(r.putOi)],
                        ]}
                      />
                    );
                  }}
                />
                <ReferenceLine y={0} stroke="#444" />
                {spot != null && <ReferenceLine x={spot} stroke="#888" strokeDasharray="2 2" />}
                {d.zeroGamma != null && (
                  <ReferenceLine x={d.zeroGamma} stroke={ACCENT} strokeDasharray="4 2" />
                )}
                <Bar dataKey="netGex" isAnimationActive={false} barSize={4}>
                  {(d.strikes ?? []).map((s) => (
                    <Cell key={s.strike} fill={s.netGex >= 0 ? POS : NEG} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>

          {/* profile */}
          <div className="px-2 pt-1" style={sec}>
            NET GEX IF SPOT MOVED (±15%) · grey = spot · orange = zero Γ
          </div>
          <div
            style={{ height: 130 }}
            role="img"
            aria-label="Net gamma exposure as a function of spot"
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={d.profile ?? []} margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="#1a1a1a" vertical={false} />
                <XAxis
                  dataKey="spot"
                  type="number"
                  domain={["dataMin", "dataMax"]}
                  tick={{ fill: colors.textSecondary, fontSize: 9 }}
                  stroke="#333"
                  tickFormatter={(v: number) => v.toFixed(0)}
                />
                <YAxis
                  tick={{ fill: colors.textSecondary, fontSize: 9 }}
                  width={40}
                  stroke="#333"
                  tickFormatter={axisMn}
                />
                <Tooltip
                  cursor={{ stroke: "#666", strokeDasharray: "2 2" }}
                  isAnimationActive={false}
                  content={({ active, payload }) => {
                    const p = active
                      ? (payload?.[0]?.payload as { spot: number; netGex: number } | undefined)
                      : undefined;
                    if (!p) return null;
                    const vs = spot ? ((p.spot / spot - 1) * 100).toFixed(1) : null;
                    return (
                      <GexTip
                        colors={colors}
                        title={`IF SPOT ${fmtPriceStd(p.spot)}${vs != null ? ` (${Number(vs) > 0 ? "+" : ""}${vs}%)` : ""}`}
                        rows={[["NET", `${mn(p.netGex)} $M / 1%`, p.netGex >= 0 ? POS : NEG]]}
                      />
                    );
                  }}
                />
                <ReferenceLine y={0} stroke="#444" />
                {spot != null && <ReferenceLine x={spot} stroke="#888" strokeDasharray="2 2" />}
                {d.zeroGamma != null && (
                  <ReferenceLine x={d.zeroGamma} stroke={ACCENT} strokeDasharray="4 2" />
                )}
                <Line
                  dataKey="netGex"
                  stroke={ACCENT}
                  dot={false}
                  strokeWidth={1.5}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>

          {/* by expiry */}
          <table className="w-full text-[10px] tabular-nums whitespace-nowrap mt-1">
            <thead>
              <tr style={sec}>
                <th className="text-left font-normal px-2">EXPIRY</th>
                <th className="text-right font-normal px-1">DTE</th>
                <th className="text-right font-normal px-1">NET $M/1%</th>
                <th
                  className="text-right font-normal px-2"
                  title="Share of the chain's gross gamma"
                >
                  SHARE
                </th>
              </tr>
            </thead>
            <tbody>
              {(d.expiries ?? []).map((e) => (
                <tr key={e.expiry}>
                  <td className="px-2" style={{ color: colors.text }}>
                    {e.expiry}
                  </td>
                  <td className="text-right px-1" style={sec}>
                    {e.days.toFixed(1)}
                  </td>
                  <td className="text-right px-1" style={{ color: e.netGex >= 0 ? POS : NEG }}>
                    {mn(e.netGex)}
                  </td>
                  <td className="text-right px-2" style={sec}>
                    {(e.share * 100).toFixed(1)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="px-2 py-1.5 text-[9px] leading-snug space-y-1" style={sec}>
            <p>
              <span style={{ color: colors.text }}>How to read · </span>
              LONG Γ: the hedging this positioning implies buys falls and sells rises — moves tend
              to be damped, price tends to pin near big strikes. SHORT Γ: hedging sells falls and
              buys rises — moves tend to run. ZERO Γ = the spot where that flips. Walls = the
              strikes with the most call / put gamma. Context for how a move may behave — not a
              direction, not a trade.
            </p>
            <p>{d.convention}</p>
            <p>
              OI is the count at the start of the session (OCC, a day old by the close) — 0DTE and
              intraday flow are not in it. Yahoo IV, 15-min delayed.
            </p>
            {(d.notes ?? []).map((n) => (
              <p key={n}>{n}</p>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function Level({
  label,
  value,
  color,
  sec,
  colors,
  title,
}: {
  label: string;
  value: string;
  color?: string;
  sec: { color: string };
  colors?: Colors;
  title?: string;
}) {
  return (
    <span className="whitespace-nowrap" title={title}>
      <span style={sec}>{label} </span>
      <span style={{ color: color ?? colors?.text ?? "#ddd" }}>{value}</span>
    </span>
  );
}
