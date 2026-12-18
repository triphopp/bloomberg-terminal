"use client";

/**
 * OPT → 0DTE · 30–45D: what the expiries 0–1 days out carry against those 30–45
 * days out (`/api/options/{symbol}/dte-buckets`, engine `backend/analytics/dte_buckets.py`,
 * the same OI snapshot GEX reads).
 *
 *   IV          per expiry: ATM IV, 25Δ skew (C − P), ±1σ to expiry
 *   GEX · OI    net (dealers long calls / short puts — an assumption), gross, share of
 *               every expiry ≤ 60 days, zero-gamma, walls, profile of both groups
 *   VOLUME      gamma traded today, gross only — 0DTE is mostly opened and closed within
 *               the day, so OI misses it; volume is not a position, so it has no net
 *
 * "Does it move the price" is the tape's question: the button under the profile opens
 * TAPE · HEDGE CHECK with days grouped by either group's sign. Context, never a trade.
 */

import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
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
import { fmtPriceStd, numberFormat } from "../../lib/number-format";
import { SAVED_AUTO } from "../../lib/saved-chain";
import { SCROLLBAR_THIN_LIGHTER } from "../../lib/style-constants";
import type { ceresColors } from "../../lib/theme-config";
import { type TapeGexBy, setTapeGexBy } from "./tape-panel";

type Colors = typeof ceresColors.dark;

interface ExpiryStats {
  expiry: string;
  dte: number;
  days: number;
  atmIv: number | null;
  call25: number | null;
  put25: number | null;
  skew25: number | null;
  move: number | null;
  movePct: number | null;
  oi: number;
  volume: number;
  contracts: number;
  quoted: number;
}

interface OiGex {
  net: number;
  gross: number;
  callGex: number;
  putGex: number;
  share: number | null;
  zeroGamma: number | null;
  callWall: number | null;
  putWall: number | null;
  contracts: number;
  profile: { spot: number; netGex: number }[];
}

interface VolumeGex {
  gross: number;
  callGamma: number;
  putGamma: number;
  share: number | null;
  callWall: number | null;
  putWall: number | null;
  contracts: number;
}

interface Bucket {
  id: "0-1" | "30-45";
  label: string;
  minDte: number;
  maxDte: number;
  listed: boolean;
  expired: boolean;
  expiries: ExpiryStats[];
  oi: OiGex;
  volume: VolumeGex;
}

export interface DtePayload {
  symbol: string;
  available: boolean;
  reason?: string;
  spot?: number;
  oiAsOf?: string;
  capturedAt?: string;
  live?: boolean;
  quotedShare?: number | null;
  convention?: string;
  allGross?: number;
  allMaxDte?: number;
  buckets?: Bucket[];
  notes?: string[];
}

const POS = "#26A69A";
const NEG = "#EF5350";
const ACCENT = "#FF9800";
/** One colour per group, the same in the table heads and the profile. */
const GROUP_COLOR: Record<Bucket["id"], string> = { "0-1": "#4CC9F0", "30-45": "#DC88EF" };

const M1 = numberFormat(1, 1);
const INT = numberFormat(0, 0);
const mn = (v: number | null | undefined) => {
  if (v == null || !Number.isFinite(v)) return "—";
  const m = v / 1e6;
  return M1.format(Math.abs(m) < 0.05 ? 0 : m);
};
const axisMn = (v: number) => {
  const a = Math.abs(v);
  return a >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : a >= 1e6 ? `${(v / 1e6).toFixed(0)}M` : `${v}`;
};
const pct1 = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? "—" : `${(v * 100).toFixed(1)}%`;
const pp = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? "—" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}`;

export function useDteBuckets(symbol: string | null, enabled = true, saved = SAVED_AUTO) {
  return useQuery<DtePayload, Error>({
    queryKey: ["options", "dte-buckets", symbol, saved],
    queryFn: async ({ signal }) => {
      const res = await fetch(
        `/api/options/dte-buckets?symbol=${encodeURIComponent(symbol ?? "")}&saved=${encodeURIComponent(saved)}`,
        {
          signal,
        }
      );
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `DTE groups failed (${res.status})`);
      return body as DtePayload;
    },
    enabled: enabled && !!symbol,
    staleTime: 2 * 60_000,
    // In session the backend re-reads OI at most hourly and volume with it; 5 min costs nothing.
    refetchInterval: (q) => (q.state.data?.live ? 5 * 60_000 : false),
    retry: false,
  });
}

export function DtePanel({
  symbol,
  saved,
  colors,
  onOpenTape,
}: {
  symbol: string;
  /** A day picked on the page (lib/saved-chain.ts). */
  saved?: string;
  colors: Colors;
  /** Opens TAPE · HEDGE CHECK (after the group to test by has been stored). */
  onOpenTape?: () => void;
}) {
  const q = useDteBuckets(symbol, true, saved);
  const d = q.data;
  const sec = { color: colors.textSecondary };
  const spot = d?.spot ?? null;
  const buckets = d?.buckets ?? [];
  const rel = (level: number | null | undefined) =>
    level == null
      ? "—"
      : `${fmtPriceStd(level)}${spot ? ` (${(((level - spot) / spot) * 100).toFixed(1)}%)` : ""}`;

  // One row per spot of the profile grid (same grid for both groups: it depends on spot only).
  const profile = (buckets[0]?.oi.profile ?? []).map((p, i) => {
    const row: Record<string, number> = { spot: p.spot };
    for (const b of buckets) if (b.listed) row[b.id] = b.oi.profile[i]?.netGex ?? 0;
    return row;
  });

  const openTape = (by: TapeGexBy) => {
    setTapeGexBy(by);
    onOpenTape?.();
  };

  return (
    <div
      className="h-full flex flex-col overflow-hidden font-mono text-[11px]"
      style={{ background: "#000" }}
    >
      <div
        className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-2 py-1 shrink-0 border-b whitespace-nowrap"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold" style={{ color: ACCENT }}>
          0–1 DTE vs 30–45 DTE
        </span>
        {d?.available && (
          <span style={sec} title={`Captured ${d.capturedAt} UTC`}>
            OI {d.oiAsOf} · {d.live ? "LIVE" : "KEPT"}
          </span>
        )}
        <button
          type="button"
          aria-label="Refresh DTE groups"
          onClick={() => void q.refetch()}
          className="ml-auto hover:opacity-70"
        >
          <RefreshCw
            className={`h-3 w-3 ${q.isFetching ? "animate-spin" : ""}`}
            style={{ color: colors.textSecondary }}
          />
        </button>
      </div>

      {q.isPending ? (
        <div className="flex-1 flex items-center justify-center px-4 text-center" style={sec}>
          Loading… (in US hours the first read takes up to a dozen expiries from Yahoo)
        </div>
      ) : q.error ? (
        <div className="flex-1 flex items-center justify-center px-4 text-center" style={sec}>
          Unavailable. {q.error.message}
        </div>
      ) : !d?.available ? (
        <div className="flex-1 flex items-center justify-center px-6 text-center" style={sec}>
          {d?.reason ?? "No data."}
        </div>
      ) : (
        <div className="flex-1 min-h-0 overflow-y-auto" style={SCROLLBAR_THIN_LIGHTER}>
          {d.quotedShare != null && d.quotedShare < 0.5 && (
            <div
              className="px-2 py-1 text-[10px] border-b"
              style={{ borderColor: colors.border, color: ACCENT }}
            >
              THIN QUOTES — only {(d.quotedShare * 100).toFixed(1)}% of contracts had a bid and an
              ask when this was captured; IV figures come from a few strikes.
            </div>
          )}

          <table className="w-full text-[10px] tabular-nums whitespace-nowrap">
            <thead>
              <tr>
                <th className="text-left font-normal px-2 py-1" style={sec}>
                  {spot != null ? `SPOT ${fmtPriceStd(spot)}` : ""}
                </th>
                {buckets.map((b) => (
                  <th
                    key={b.id}
                    className="text-right font-bold px-2 py-1"
                    style={{ color: GROUP_COLOR[b.id] }}
                  >
                    {b.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <Section label="IV · per expiry" colors={colors} span={buckets.length} />
              <Row
                label="EXPIRY · DAYS"
                title="Calendar days from the OI session; days = time to 16:00 ET on the expiry date"
                cell={(b) =>
                  b.listed ? (
                    <PerExpiry b={b} f={(e) => `${e.expiry.slice(5)} · ${e.days.toFixed(1)}d`} />
                  ) : (
                    "none listed"
                  )
                }
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="ATM IV"
                title="Median of quoted call and put IV within ±3% of spot, their mean"
                cell={(b) => <PerExpiry b={b} f={(e) => pct1(e.atmIv)} />}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="SKEW 25Δ (vp)"
                title="25-delta call IV − 25-delta put IV, vol points (Black–Scholes delta at each strike's own IV, linear between strikes, no extrapolation). Negative = puts dearer."
                cell={(b) => <PerExpiry b={b} f={(e) => pp(e.skew25)} />}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="±1σ TO EXPIRY"
                title="spot · ATM IV · √(days/365) — about 68% of outcomes inside if the IV is right"
                cell={(b) => (
                  <PerExpiry
                    b={b}
                    f={(e) =>
                      e.move == null ? "—" : `${fmtPriceStd(e.move)} (${pct1(e.movePct)})`
                    }
                  />
                )}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />

              <Section
                label="GEX · open interest · $M per 1%"
                colors={colors}
                span={buckets.length}
              />
              <Row
                label="NET"
                title={d.convention}
                cell={(b) =>
                  b.listed ? (
                    <span style={{ color: b.oi.net >= 0 ? POS : NEG }}>
                      {mn(b.oi.net)} {b.oi.net >= 0 ? "LONG Γ" : "SHORT Γ"}
                    </span>
                  ) : (
                    "—"
                  )
                }
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="GROSS"
                title="Sum of |gamma $| — needs no assumption about who holds what"
                cell={(b) => (b.listed ? mn(b.oi.gross) : "—")}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label={`SHARE OF ≤${d.allMaxDte ?? 60}D`}
                title={`This group's gross ÷ the gross of every expiry within ${d.allMaxDte ?? 60} days (${mn(d.allGross)} $M)`}
                cell={(b) => <ShareBar v={b.oi.share} color={GROUP_COLOR[b.id]} />}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="ZERO Γ"
                cell={(b) =>
                  b.listed ? (b.oi.zeroGamma != null ? rel(b.oi.zeroGamma) : "none ±15%") : "—"
                }
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="CALL WALL"
                cell={(b) => (b.listed ? rel(b.oi.callWall) : "—")}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="PUT WALL"
                cell={(b) => (b.listed ? rel(b.oi.putWall) : "—")}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />

              <Section
                label="Gamma traded today · volume · $M per 1%"
                colors={colors}
                span={buckets.length}
                title="Each traded contract weighted like a contract of OI. Volume is not a position: a contract traded twice counts twice and nothing says who is long — so no net. It shows where gamma changed hands, the part of 0DTE that never reaches OI."
              />
              <Row
                label="GROSS"
                cell={(b) => (b.listed ? mn(b.volume.gross) : "—")}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label={`SHARE OF ≤${d.allMaxDte ?? 60}D`}
                cell={(b) => <ShareBar v={b.volume.share} color={GROUP_COLOR[b.id]} />}
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="CALL · PUT"
                cell={(b) =>
                  b.listed ? (
                    <>
                      <span style={{ color: POS }}>{mn(b.volume.callGamma)}</span>
                      {" · "}
                      <span style={{ color: NEG }}>{mn(b.volume.putGamma)}</span>
                    </>
                  ) : (
                    "—"
                  )
                }
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="MOST TRADED C · P"
                title="The strikes with the most call / put gamma traded today"
                cell={(b) =>
                  b.listed
                    ? `${b.volume.callWall != null ? fmtPriceStd(b.volume.callWall) : "—"} · ${b.volume.putWall != null ? fmtPriceStd(b.volume.putWall) : "—"}`
                    : "—"
                }
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
              <Row
                label="CONTRACTS · OI · VOL"
                cell={(b) =>
                  b.listed
                    ? `${INT.format(b.expiries.reduce((s, e) => s + e.oi, 0))} · ${INT.format(b.expiries.reduce((s, e) => s + e.volume, 0))}`
                    : "—"
                }
                buckets={buckets}
                sec={sec}
                colors={colors}
              />
            </tbody>
          </table>

          {/* profile of both groups */}
          <div className="px-2 pt-2" style={sec}>
            NET GEX (OI) IF SPOT MOVED (±15%) ·{" "}
            {buckets.map((b) => (
              <span key={b.id} style={{ color: GROUP_COLOR[b.id] }}>
                ━ {b.label}{" "}
              </span>
            ))}
            · grey = spot
          </div>
          <div
            style={{ height: 150 }}
            role="img"
            aria-label="Net gamma exposure of each group as spot moves"
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={profile} margin={{ top: 4, right: 10, bottom: 0, left: 0 }}>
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
                  contentStyle={{
                    background: "#0a0a0a",
                    border: `1px solid ${colors.border}`,
                    fontSize: 10,
                  }}
                  labelFormatter={(v) => {
                    const s = Number(v);
                    const vs = spot ? ((s / spot - 1) * 100).toFixed(1) : null;
                    return `IF SPOT ${fmtPriceStd(s)}${vs != null ? ` (${Number(vs) > 0 ? "+" : ""}${vs}%)` : ""}`;
                  }}
                  formatter={(v: number, name: string) => [
                    `${mn(v)} $M / 1%`,
                    buckets.find((b) => b.id === name)?.label ?? name,
                  ]}
                />
                <ReferenceLine y={0} stroke="#444" />
                {spot != null && <ReferenceLine x={spot} stroke="#888" strokeDasharray="2 2" />}
                {buckets
                  .filter((b) => b.listed)
                  .map((b) => (
                    <Line
                      key={b.id}
                      dataKey={b.id}
                      stroke={GROUP_COLOR[b.id]}
                      dot={false}
                      strokeWidth={1.5}
                      isAnimationActive={false}
                    />
                  ))}
              </LineChart>
            </ResponsiveContainer>
          </div>

          {onOpenTape && (
            <div
              className="flex flex-wrap items-center gap-x-3 px-2 py-1.5 text-[10px]"
              style={sec}
            >
              <span>EFFECT ON PRICE → TAPE · HEDGE CHECK, days grouped by</span>
              {buckets.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  onClick={() => openTape(b.id)}
                  className="hover:opacity-70"
                  style={{ color: GROUP_COLOR[b.id] }}
                  title={`Group the recorded days by the sign of the ${b.label} GEX (kept per day since 2026-12-04; 20 days a group before any verdict)`}
                >
                  {b.label} ↗
                </button>
              ))}
            </div>
          )}

          <div className="px-2 py-1.5 text-[9px] leading-snug space-y-1" style={sec}>
            <p>
              <span style={{ color: colors.text }}>How to read · </span>
              Gamma of a contract grows as expiry nears, so per contract the 0–1 DTE group moves
              hedges far more near spot and almost nothing a few % away (a sharp profile); 30–45 DTE
              is spread wider and slower. SHARE says how much of the chain's gamma each group holds.
              A large 0–1 DTE share with NET LONG Γ points to pinning near big strikes into the
              close; SHORT Γ to moves that run. Whether this stock's tape actually behaves so is the
              TAPE check above. Context, not a direction or a trade.
            </p>
            <p>{d.convention}</p>
            {(d.notes ?? []).map((n) => (
              <p key={n}>{n}</p>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function Section({
  label,
  colors,
  span,
  title,
}: {
  label: string;
  colors: Colors;
  span: number;
  title?: string;
}) {
  return (
    <tr>
      <td
        colSpan={span + 1}
        className="px-2 pt-2 pb-0.5 font-bold border-b"
        style={{ color: ACCENT, borderColor: colors.border }}
        title={title}
      >
        {label.toUpperCase()}
      </td>
    </tr>
  );
}

function Row({
  label,
  buckets,
  cell,
  title,
  sec,
  colors,
}: {
  label: string;
  buckets: Bucket[];
  /** The figure of one group. */
  cell: (b: Bucket) => ReactNode;
  title?: string;
  sec: { color: string };
  colors: Colors;
}) {
  return (
    <tr>
      <td className="px-2 py-0.5 align-top" style={sec} title={title}>
        {label}
      </td>
      {buckets.map((b) => (
        <td key={b.id} className="px-2 py-0.5 text-right align-top" style={{ color: colors.text }}>
          {cell(b)}
        </td>
      ))}
    </tr>
  );
}

/** One line per expiry of the group. */
function PerExpiry({ b, f }: { b: Bucket; f: (e: ExpiryStats) => string }) {
  if (!b.listed) return <>—</>;
  return (
    <>
      {b.expiries.map((e) => (
        <div key={e.expiry}>{f(e)}</div>
      ))}
    </>
  );
}

function ShareBar({ v, color }: { v: number | null; color: string }) {
  if (v == null) return <>—</>;
  return (
    <span className="inline-flex items-center gap-1 justify-end">
      <span className="inline-block h-[6px]" style={{ width: 60, background: "#1a1a1a" }}>
        <span
          className="block h-full"
          style={{ width: `${Math.min(100, Math.max(0, v * 100))}%`, background: color }}
        />
      </span>
      {(v * 100).toFixed(1)}%
    </span>
  );
}
