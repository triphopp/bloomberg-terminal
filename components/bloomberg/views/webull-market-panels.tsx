"use client";

/**
 * STRUCTURE → BRDTH and FLOW: two readings Webull already computes.
 *
 *   BRDTH  every US sector — how many names are up and down, the sector's move —
 *          and the same counted over the whole market. One request for all of it.
 *   FLOW   the symbol on the MKT chart: traded value in and out per day, split by
 *          order size. Webull does not say where it draws the size lines, so it
 *          is shown as context and nothing is concluded from it.
 *
 * Both need the access token DEPTH asks for; neither asks for one itself.
 */

import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { isDepthSymbol } from "../lib/depth-book";
import { numberFormat } from "../lib/number-format";
import { SCROLLBAR_THIN } from "../lib/style-constants";
import type { bloombergColors } from "../lib/theme-config";

type Colors = typeof bloombergColors.dark;

const UP = "#00C853";
const DOWN = "#FF3B30";
const ACCENT = "#FF9800";

const fmtCount = (n: number) => numberFormat(0, 0).format(n);
const fmtPct = (ratio: number | null, digits = 2) =>
  ratio == null ? "—" : `${ratio > 0 ? "+" : ""}${(ratio * 100).toFixed(digits)}%`;
const fmtShare = (share: number | null) => (share == null ? "—" : `${(share * 100).toFixed(0)}%`);
/** Millions of dollars, signed — the column header carries the unit. */
const fmtMillions = (n: number) => `${n > 0 ? "+" : ""}${numberFormat(2, 2).format(n / 1e6)}`;
const fmtDollars = (n: number) => `$${numberFormat(2, 2).format(n)}`;
const tone = (n: number | null, colors: Colors) =>
  n == null || n === 0 ? colors.textSecondary : n > 0 ? UP : DOWN;

class PanelError extends Error {
  code: string;
  constructor(message: string, code: string) {
    super(message);
    this.code = code;
  }
}

async function read<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}));
  if (res.ok) return body as T;
  const detail = body?.detail;
  throw new PanelError(
    detail?.message ?? (typeof detail === "string" ? detail : body?.error) ?? `HTTP ${res.status}`,
    detail?.code ?? "upstream"
  );
}

/** Webull's gateway failing on and off is asked again soon; a refusal is not. */
const again = (error: PanelError | null, ok: number) =>
  !error ? ok : error.code === "blip" || error.code === "upstream" ? 10_000 : (false as const);

function Notice({
  title,
  children,
  colors,
  compact,
}: {
  title: string;
  children?: ReactNode;
  colors: Colors;
  compact: boolean;
}) {
  return (
    <div
      className={`flex flex-col gap-1 font-mono ${compact ? "p-2 text-[8px]" : "p-4 text-[11px]"}`}
      style={{ color: colors.textSecondary, lineHeight: 1.5 }}
    >
      <span className="font-bold" style={{ color: ACCENT }}>
        {title}
      </span>
      {children}
    </div>
  );
}

function refusal(error: PanelError, colors: Colors, compact: boolean) {
  const token = error.code === "token_missing" || error.code === "token_pending";
  return (
    <Notice
      title={
        error.code === "keys"
          ? "WEBULL KEYS NOT SET"
          : token
            ? "WEBULL ACCESS TOKEN NEEDED"
            : error.code === "subscription"
              ? "NOT SUBSCRIBED"
              : error.code === "empty"
                ? "NO DATA"
                : "WEBULL ERROR"
      }
      colors={colors}
      compact={compact}
    >
      <span>{error.message}</span>
      {token && <span>Open DEPTH to request one — this panel never sends the SMS itself.</span>}
    </Notice>
  );
}

const Spinner = () => (
  <div className="flex items-center justify-center h-full">
    <Loader2 className="h-3 w-3 animate-spin" style={{ color: ACCENT }} />
  </div>
);

// ── BRDTH ─────────────────────────────────────────────────────────────────────

interface SectorBreadth {
  id: string;
  name: string;
  advanced: number;
  declined: number;
  flat: number;
  net: number;
  /** Up names over the names that moved; null when none did. */
  breadth: number | null;
  change_ratio: number | null;
  volume: number | null;
  market_value: number | null;
}

interface BreadthData {
  sectors: SectorBreadth[];
  total: {
    advanced: number;
    declined: number;
    flat: number;
    net: number;
    breadth: number | null;
    sectors: number;
    sectors_up: number;
    sectors_down: number;
    change_ratio: number | null;
    market_value: number | null;
  };
  stale: boolean;
  stale_reason: string | null;
  source: { retrieved_at: string };
}

const SORTS = [
  { key: "size", label: "SIZE", desc: "Largest sector by market value first" },
  { key: "breadth", label: "BREADTH", desc: "Largest share of rising names first" },
  { key: "move", label: "MOVE", desc: "Largest sector move first" },
] as const;
type Sort = (typeof SORTS)[number]["key"];

const BREADTH_TITLE =
  "Names up as a share of the names that moved. Unchanged names are left out: Webull counts every listing that has not traded today as unchanged.";

export function BreadthPanel({
  enabled,
  colors,
  compact = false,
}: {
  enabled: boolean;
  colors: Colors;
  compact?: boolean;
}) {
  const [sort, setSort] = useState<Sort>("size");
  const query = useQuery<BreadthData, PanelError>({
    queryKey: ["webull", "breadth"],
    queryFn: ({ signal }) => fetch("/api/webull/breadth", { signal }).then((r) => read(r)),
    enabled,
    refetchInterval: (q) => again(q.state.error, 60_000),
    refetchIntervalInBackground: false,
    retry: false,
    staleTime: 30_000,
  });
  const rows = useMemo(() => {
    const list = [...(query.data?.sectors ?? [])];
    if (sort === "breadth") list.sort((a, b) => (b.breadth ?? -1) - (a.breadth ?? -1));
    if (sort === "move") list.sort((a, b) => (b.change_ratio ?? -9) - (a.change_ratio ?? -9));
    return list;
  }, [query.data, sort]);

  const data = query.data;
  if (!data) {
    if (query.error) return refusal(query.error, colors, compact);
    return <Spinner />;
  }
  const { total } = data;
  const text = compact ? "text-[8px]" : "text-[11px]";
  const small = compact ? "text-[7px]" : "text-[10px]";
  const at = new Date(data.source.retrieved_at).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });

  return (
    <div className={`flex flex-col h-full min-h-0 font-mono ${text}`}>
      {/* The whole market in one line */}
      <div
        className={`shrink-0 flex flex-wrap items-center gap-x-2 gap-y-0.5 ${compact ? "px-1 py-1" : "px-3 py-2"}`}
        style={{ borderBottom: `1px solid ${colors.border}`, background: "#080808" }}
      >
        <span style={{ color: UP }}>▲ {fmtCount(total.advanced)}</span>
        <span style={{ color: DOWN }}>▼ {fmtCount(total.declined)}</span>
        <span
          className="font-bold"
          title={BREADTH_TITLE}
          style={{ color: tone(total.breadth == null ? null : total.breadth - 0.5, colors) }}
        >
          {fmtShare(total.breadth)} UP
        </span>
        <span style={{ color: colors.textSecondary }} title="Sectors up · down on the day">
          SECTORS <span style={{ color: UP }}>{total.sectors_up}</span>·
          <span style={{ color: DOWN }}>{total.sectors_down}</span>
        </span>
        <span
          style={{ color: tone(total.change_ratio, colors) }}
          title="Every sector's move weighted by its market value"
        >
          MKT {fmtPct(total.change_ratio)}
        </span>
        <span
          className={`ml-auto ${small}`}
          style={{ color: data.stale ? ACCENT : `${colors.textSecondary}88` }}
          title={
            data.stale
              ? `Webull is not answering (${data.stale_reason}) — this is the last answer it gave`
              : "Webull OpenAPI · sector screener · refreshed every minute"
          }
        >
          {data.stale ? "OLD · " : ""}
          {at}
        </span>
      </div>

      {/* Sort */}
      <div
        className={`shrink-0 flex items-center gap-1 ${compact ? "px-1 py-0.5" : "px-3 py-1"}`}
        style={{ borderBottom: `1px solid ${colors.border}` }}
      >
        <span className={small} style={{ color: colors.textSecondary }}>
          SORT
        </span>
        {SORTS.map(({ key, label, desc }) => (
          <button
            key={key}
            type="button"
            title={desc}
            aria-pressed={sort === key}
            className={`${small} font-bold px-1 leading-4`}
            style={{
              background: sort === key ? "#FF980020" : "transparent",
              color: sort === key ? ACCENT : colors.textSecondary,
            }}
            onClick={() => setSort(key)}
          >
            {label}
          </button>
        ))}
        <span className={`ml-auto ${small}`} style={{ color: `${colors.textSecondary}88` }}>
          ▼ DOWN · UP ▲ · MOVE
        </span>
      </div>

      {/* One row a sector */}
      <div className="flex-1 min-h-0 overflow-y-auto" style={SCROLLBAR_THIN}>
        {rows.map((row) => {
          const moved = row.advanced + row.declined;
          const upShare = moved ? row.advanced / moved : 0;
          return (
            <div
              key={row.id || row.name}
              className={`flex items-center gap-1 ${compact ? "px-1 h-[14px]" : "px-3 h-[22px]"}`}
              title={`${row.name} — up ${row.advanced} · down ${row.declined} · unchanged ${row.flat}`}
              style={{ borderBottom: `1px solid ${colors.border}33` }}
            >
              <span className="truncate" style={{ color: colors.text, flex: "1 1 0", minWidth: 0 }}>
                {row.name}
              </span>
              <span className="text-right tabular-nums" style={{ color: DOWN, width: "3ch" }}>
                {row.declined}
              </span>
              <span
                className="flex overflow-hidden"
                style={{
                  width: compact ? 44 : 120,
                  height: compact ? 5 : 8,
                  background: `${colors.border}66`,
                }}
              >
                {moved > 0 && (
                  <>
                    <span style={{ width: `${(1 - upShare) * 100}%`, background: DOWN }} />
                    <span style={{ width: `${upShare * 100}%`, background: UP }} />
                  </>
                )}
              </span>
              <span className="tabular-nums" style={{ color: UP, width: "3ch" }}>
                {row.advanced}
              </span>
              <span
                className="text-right tabular-nums"
                style={{ color: tone(row.change_ratio, colors), width: "7ch" }}
              >
                {fmtPct(row.change_ratio)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ── FLOW ──────────────────────────────────────────────────────────────────────

const SIZES = ["large", "medium", "small"] as const;
type Size = (typeof SIZES)[number];
interface Leg {
  in: number;
  out: number;
  net: number;
}
type FlowDay = { date: string; in: number; out: number; net: number } & Record<Size, Leg>;

interface FlowData {
  symbol: string;
  days: FlowDay[];
  sum: Record<Size | "net", number>;
  note: string;
  source: { retrieved_at: string };
}

export function FlowPanel({
  symbol,
  enabled,
  colors,
  compact = false,
}: {
  symbol: string | null;
  enabled: boolean;
  colors: Colors;
  compact?: boolean;
}) {
  const supported = isDepthSymbol(symbol);
  const query = useQuery<FlowData, PanelError>({
    queryKey: ["webull", "flow", symbol],
    queryFn: ({ signal }) =>
      fetch(`/api/webull/flow?symbol=${encodeURIComponent(symbol ?? "")}`, { signal }).then((r) =>
        read(r)
      ),
    enabled: enabled && supported,
    refetchInterval: (q) => again(q.state.error, 5 * 60_000),
    refetchIntervalInBackground: false,
    retry: false,
    staleTime: 60_000,
  });

  if (!symbol)
    return (
      <Notice title="NO SYMBOL" colors={colors} compact={compact}>
        <span>Pick a symbol on the MKT chart.</span>
      </Notice>
    );
  if (!supported)
    return (
      <Notice title={`${symbol} — NOT COVERED`} colors={colors} compact={compact}>
        <span>Capital flow covers US stocks and ETFs only.</span>
      </Notice>
    );
  const data = query.data;
  if (!data || data.symbol !== symbol) {
    if (query.error) return refusal(query.error, colors, compact);
    return <Spinner />;
  }

  const days = [...data.days].reverse(); // newest first
  const peak = Math.max(1, ...data.days.flatMap((d) => SIZES.map((s) => Math.abs(d[s].net))));
  const text = compact ? "text-[8px]" : "text-[11px]";
  const small = compact ? "text-[7px]" : "text-[10px]";
  const pad = compact ? "px-1" : "px-3";
  const cell = (leg: Leg, key: string) => (
    <span
      key={key}
      className="relative text-right tabular-nums"
      style={{ flex: "1 1 0", minWidth: 0, color: tone(leg.net, colors) }}
      title={`in ${fmtDollars(leg.in)} · out ${fmtDollars(leg.out)} · net ${fmtDollars(leg.net)}`}
    >
      <span
        className="absolute right-0 bottom-0"
        style={{
          width: `${Math.min(1, Math.abs(leg.net) / peak) * 100}%`,
          height: 2,
          background: leg.net >= 0 ? UP : DOWN,
          opacity: 0.6,
        }}
      />
      {fmtMillions(leg.net)}
    </span>
  );
  const head = (label: string) => (
    <span className="text-right" style={{ flex: "1 1 0", minWidth: 0 }}>
      {label}
    </span>
  );

  return (
    <div className={`flex flex-col h-full min-h-0 font-mono ${text}`}>
      <div
        className={`shrink-0 flex items-center gap-2 ${pad} ${compact ? "py-1" : "py-2"}`}
        style={{ borderBottom: `1px solid ${colors.border}`, background: "#080808" }}
      >
        <span className="font-bold" style={{ color: ACCENT }}>
          {data.symbol}
        </span>
        <span style={{ color: colors.textSecondary }}>NET FLOW BY ORDER SIZE · $ MILLION</span>
      </div>
      <div
        className={`shrink-0 flex items-center gap-1 ${pad} ${small}`}
        style={{ color: colors.textSecondary, borderBottom: `1px solid ${colors.border}` }}
      >
        <span style={{ width: "6ch" }}>DAY</span>
        {head("LARGE")}
        {head("MEDIUM")}
        {head("SMALL")}
        {head("ALL")}
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto" style={SCROLLBAR_THIN}>
        {days.map((day, i) => (
          <div
            key={day.date}
            className={`flex items-center gap-1 ${pad} ${compact ? "h-[16px]" : "h-[24px]"}`}
            style={{ borderBottom: `1px solid ${colors.border}33` }}
          >
            <span
              style={{ width: "6ch", color: i === 0 ? colors.text : colors.textSecondary }}
              title={
                i === 0
                  ? `${day.date} — the latest day, still filling while the session runs`
                  : day.date
              }
            >
              {day.date.slice(5)}
              {i === 0 ? "*" : ""}
            </span>
            {SIZES.map((size) => cell(day[size], size))}
            {cell(day, "all")}
          </div>
        ))}
        <div
          className={`flex items-center gap-1 font-bold ${pad} ${compact ? "h-[16px]" : "h-[24px]"}`}
          style={{ borderTop: `1px solid ${colors.border}` }}
        >
          <span style={{ width: "6ch", color: colors.textSecondary }}>{data.days.length}D</span>
          {[...SIZES, "net" as const].map((key) => (
            <span
              key={key}
              className="text-right tabular-nums"
              style={{ flex: "1 1 0", minWidth: 0, color: tone(data.sum[key], colors) }}
              title={fmtDollars(data.sum[key])}
            >
              {fmtMillions(data.sum[key])}
            </span>
          ))}
        </div>
        <div
          className={`${pad} py-1 ${small}`}
          style={{ color: `${colors.textSecondary}AA`, lineHeight: 1.4 }}
        >
          * latest day, still filling. {data.note}
        </div>
      </div>
    </div>
  );
}
