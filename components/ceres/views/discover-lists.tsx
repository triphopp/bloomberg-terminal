"use client";

/**
 * FREQ / ACTIVE — the two feeds that share the MKT left panel with WATCHLIST.
 *
 * Both use the MARKET MONITOR grammar (one mono line, sizes from lib/tick-grammar, SYM · LAST · CHG ·
 * one extra column) so switching tabs never changes how a row is read.
 *
 * - FREQ   the 30 symbols opened most often from a search box
 *          (`lib/search-stats.ts` → `/api/search-stats/*`, SQLite `search_hits`)
 * - ACTIVE today's most-traded US stocks by share volume
 *          (`/api/most-active`, Yahoo `most_actives` screener)
 * - RS     one market's shares ranked by relative strength against that market (US = S&P 500
 *          vs SPY, TH = SET vs TDEX; never mixed), computed once per session after the close (`/api/rs/*`, backend/rs_rating.py) — momentum as
 *          context, sortable by one rule at a time, never a score or a buy call
 */

import { useQuery } from "@tanstack/react-query";
import { memo, useCallback, useEffect, useMemo, useState } from "react";
import {
  type SessionQuote,
  extendedSessionMove,
  sessionConfig,
  staleMoveStyle,
} from "../core/market-session";
import { useWatchlistQuotes } from "../hooks/useWatchlistData";
import { apiGet, apiSend, errorText } from "../lib/api";
import { fmtPriceStd } from "../lib/number-format";
import {
  RS_MARKETS,
  RS_SORTS,
  type RsListOut,
  type RsMarket,
  type RsSort,
  type RsStatusOut,
  fallMark,
  fallNote,
  rsCell,
  rsHeadline,
  rsTooltip,
  rsTrend,
} from "../lib/rs-rating";
import { SEARCH_HIT_EVENT } from "../lib/search-stats";
import { displaySymbol } from "../lib/symbol-display";
import type { ceresColors } from "../lib/theme-config";
import { TICK_HEAD, TICK_NOTE, TICK_TABLE } from "../lib/tick-grammar";

type Colors = typeof ceresColors.dark;

const CELL = "pl-1 pr-0.5 py-0 text-right whitespace-nowrap tabular-nums";
const UP = "#00FF00";
const DOWN = "#FF0000";

const fmtPrice = fmtPriceStd;

function fmtPct(n: number) {
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function fmtVol(n: number | null | undefined) {
  if (n == null) return "—";
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(0)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)}K`;
  return n.toFixed(0);
}

function Head({ extra, colors }: { extra: string; colors: Colors }) {
  return (
    <thead>
      <tr className={TICK_HEAD} style={{ background: "#050505", color: colors.textSecondary }}>
        <th className="px-1 py-0 text-left">SYM</th>
        <th className="px-1 py-0 text-right">LAST</th>
        <th className="px-1 py-0 text-right">CHG</th>
        <th className="px-1 py-0 text-right">{extra}</th>
      </tr>
    </thead>
  );
}

function Notice({ text, colors, warn }: { text: string; colors: Colors; warn?: boolean }) {
  return (
    <div className={`px-1 ${TICK_NOTE}`} style={{ color: warn ? "#facc15" : colors.textSecondary }}>
      {text}
    </div>
  );
}

const FeedRow = memo(function FeedRow({
  symbol,
  label,
  price,
  pct,
  dim,
  extra,
  extraColor,
  title,
  colors,
  onOpen,
  onForget,
  ext,
}: {
  symbol: string;
  /** what the SYM cell shows when it is not the symbol itself (PTT for PTT.BK) */
  label?: string;
  price: number | null | undefined;
  pct: number | null | undefined;
  /** dim the move — it belongs to a session that has already ended */
  dim?: number;
  extra: string;
  extraColor?: string;
  title: string;
  colors: Colors;
  onOpen: (symbol: string) => void;
  onForget?: (symbol: string) => void;
  /** quote carrying pre/post fields */
  ext?: SessionQuote | null;
}) {
  // PRE/AH: the extended print takes over LAST/CHG, same as the WATCHLIST LIST
  // view — two extra columns squeezed SYM to 2 letters in a narrow panel. The
  // regular close moves to the tooltip; a P/A mark says which price this is.
  const move = extendedSessionMove(ext);
  const moveColor = move ? sessionConfig(ext?.marketState)?.color : undefined;
  const shownPrice = move ? move.price : price;
  const shownPct = move ? move.pct : pct;
  const rowTitle = move
    ? [
        title,
        `${move.label} ${fmtPrice(move.price)}${move.pct != null ? ` ${fmtPct(move.pct)}` : ""} · close ${
          price != null ? fmtPrice(price) : "—"
        }${pct != null ? ` ${fmtPct(pct)}` : ""}`,
      ].join("\n")
    : title;
  return (
    <>
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: click shortcut, like MARKET MONITOR rows */}
      <tr
        className="group cursor-pointer hover:bg-[#111]"
        style={{ borderBottom: "1px solid #111" }}
        title={rowTitle}
        onClick={() => onOpen(symbol)}
      >
        <td
          className="px-1 py-0 text-left font-bold truncate max-w-0 w-full min-w-[5ch]"
          style={{ color: colors.accent }}
        >
          {label ?? symbol}
        </td>
        <td className={CELL} style={{ color: colors.text }}>
          {shownPrice != null ? fmtPrice(shownPrice) : "—"}
          {move && (
            <sup className="text-[7px] ml-px font-bold" style={{ color: moveColor }}>
              {move.short.charAt(0)}
            </sup>
          )}
        </td>
        <td
          className={CELL}
          style={{
            color: shownPct == null ? colors.textSecondary : shownPct >= 0 ? UP : DOWN,
            // the extended move is live — only a past session's regular move dims
            opacity: move ? undefined : dim,
          }}
        >
          {shownPct != null ? fmtPct(shownPct) : "—"}
        </td>
        <td className={CELL} style={{ color: extraColor ?? colors.textSecondary }}>
          {onForget ? (
            <>
              <span className="group-hover:hidden">{extra}</span>
              <button
                type="button"
                className="hidden group-hover:inline hover:opacity-70"
                style={{ color: "#f87171" }}
                title={`Forget ${symbol}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onForget(symbol);
                }}
              >
                ×
              </button>
            </>
          ) : (
            extra
          )}
        </td>
      </tr>
    </>
  );
});

// ── FREQ ──────────────────────────────────────────────────────────────────────

interface SearchStat {
  symbol: string;
  count: number;
  last_at: string;
}

export const FrequentSearchList = memo(function FrequentSearchList({
  colors,
  onSymbolClick,
}: {
  colors: Colors;
  onSymbolClick: (symbol: string) => void;
}) {
  const { data, isLoading, refetch, error } = useQuery<{ items: SearchStat[]; error?: string }>({
    queryKey: ["search-stats-top", 30],
    queryFn: () => apiGet("/api/search-stats/top?limit=30"),
    staleTime: 30_000,
  });
  // A search anywhere in the terminal bumps a count — refresh right away.
  useEffect(() => {
    const onHit = () => refetch();
    window.addEventListener(SEARCH_HIT_EVENT, onHit);
    return () => window.removeEventListener(SEARCH_HIT_EVENT, onHit);
  }, [refetch]);

  const items = data?.items ?? [];
  const symbols = useMemo(() => items.map((i) => i.symbol), [items]);
  const { quotes } = useWatchlistQuotes(symbols);

  const forget = useCallback(
    (symbol: string) => {
      fetch(`/api/search-stats/${encodeURIComponent(symbol)}`, { method: "DELETE" })
        .then(() => refetch())
        .catch(() => {});
    },
    [refetch]
  );

  if (data?.error) return <Notice text={data.error} colors={colors} warn />;
  if (!data && error) return <Notice text={errorText(error) ?? "error"} colors={colors} warn />;
  if (isLoading) return <Notice text="loading…" colors={colors} />;
  if (items.length === 0)
    return (
      <Notice
        text="no searches yet — symbols you open from a search box land here"
        colors={colors}
      />
    );

  return (
    <table className={TICK_TABLE} style={{ borderCollapse: "collapse" }}>
      <Head extra="HITS" colors={colors} />
      <tbody>
        {items.map((it) => {
          const q = quotes[it.symbol];
          const stale = q ? staleMoveStyle(q) : null;
          return (
            <FeedRow
              key={it.symbol}
              symbol={it.symbol}
              price={q?.regularMarketPrice}
              pct={q?.regularMarketChangePercent}
              dim={stale?.opacity}
              extra={`${it.count}`}
              title={[
                q?.shortName ?? it.symbol,
                `searched ${it.count}× · last ${it.last_at} UTC`,
                stale?.title,
              ]
                .filter(Boolean)
                .join("\n")}
              colors={colors}
              onOpen={onSymbolClick}
              onForget={forget}
              ext={q}
            />
          );
        })}
      </tbody>
    </table>
  );
});

// ── ACTIVE ────────────────────────────────────────────────────────────────────

interface ActiveItem extends SessionQuote {
  symbol: string;
  name: string | null;
  price: number | null;
  pctChange: number | null;
  volume: number | null;
  avgVolume: number | null;
  rvol: number | null;
  marketState: string | null;
  time: number | null;
}

export const MostActiveList = memo(function MostActiveList({
  colors,
  onSymbolClick,
}: {
  colors: Colors;
  onSymbolClick: (symbol: string) => void;
}) {
  const { data, isLoading, error } = useQuery<{
    items: ActiveItem[];
    asOf?: number;
    error?: string;
  }>({
    queryKey: ["most-active", 30],
    queryFn: () => apiGet("/api/most-active?count=30"),
    staleTime: 60_000,
    refetchInterval: 120_000,
  });
  const items = data?.items ?? [];

  if (data?.error) return <Notice text={data.error} colors={colors} warn />;
  if (!data && error) return <Notice text={errorText(error) ?? "error"} colors={colors} warn />;
  if (isLoading) return <Notice text="loading…" colors={colors} />;
  if (items.length === 0) return <Notice text="no data" colors={colors} />;

  // Before the open the screener still ranks the previous session.
  const session = items[0]?.marketState;
  const lastTrade = items[0]?.time ? new Date(items[0].time * 1000) : null;
  const prevSession = session != null && session !== "REGULAR";

  return (
    <>
      <Notice
        text={`US · SHARE VOLUME${
          prevSession && lastTrade
            ? ` · session of ${lastTrade.toLocaleDateString("en-US", {
                month: "short",
                day: "numeric",
                timeZone: "America/New_York",
              })}`
            : " · today"
        }`}
        colors={colors}
      />
      <table className={TICK_TABLE} style={{ borderCollapse: "collapse" }}>
        <Head extra="VOL" colors={colors} />
        <tbody>
          {items.map((it) => (
            <FeedRow
              key={it.symbol}
              symbol={it.symbol}
              price={it.price}
              pct={it.pctChange}
              dim={prevSession ? 0.55 : undefined}
              extra={fmtVol(it.volume)}
              // rvol ≥ 2 = unusual participation, worth a look
              extraColor={it.rvol != null && it.rvol >= 2 ? "#ff9900" : undefined}
              title={[
                it.name ?? it.symbol,
                `volume ${fmtVol(it.volume)} · 3M avg ${fmtVol(it.avgVolume)}${
                  it.rvol != null ? ` · RVOL ${it.rvol.toFixed(2)}×` : ""
                }`,
              ].join("\n")}
              colors={colors}
              onOpen={onSymbolClick}
              ext={it}
            />
          ))}
        </tbody>
      </table>
    </>
  );
});

// ── RS ────────────────────────────────────────────────────────────────────────

const LS_RS = "bloomberg_mkt_rs_view";
const RS_LIMIT = 100;

interface RsView {
  sort: RsSort;
  market: RsMarket;
  /** TH only: list the names that trade enough (every S&P 500 member does) */
  liquid: boolean;
}

function readRsView(): RsView {
  const fallback: RsView = { sort: "rs", market: "US", liquid: true };
  if (typeof window === "undefined") return fallback;
  try {
    const v = JSON.parse(localStorage.getItem(LS_RS) ?? "null");
    if (v && RS_SORTS.some((s) => s.key === v.sort))
      return { sort: v.sort, market: v.market === "TH" ? "TH" : "US", liquid: v.liquid !== false };
  } catch {
    /* ignore */
  }
  return fallback;
}

export const RsRankList = memo(function RsRankList({
  colors,
  onSymbolClick,
}: {
  colors: Colors;
  onSymbolClick: (symbol: string) => void;
}) {
  const [view, setView] = useState(readRsView);
  useEffect(() => {
    localStorage.setItem(LS_RS, JSON.stringify(view));
  }, [view]);

  const { market } = view;
  // Every S&P 500 member is liquid; about four in five SET shares are not.
  const liquid = market === "TH" && view.liquid;
  const { data, isLoading, error, refetch } = useQuery<RsListOut>({
    queryKey: ["rs-list", market, view.sort, liquid, RS_LIMIT],
    queryFn: ({ signal }) =>
      apiGet(
        `/api/rs/list?market=${market}&sort=${view.sort}&liquid=${liquid}&limit=${RS_LIMIT}`,
        signal
      ),
    staleTime: 5 * 60_000,
    refetchInterval: 15 * 60_000,
  });
  const empty = !!data && data.session == null;
  const status = useQuery<RsStatusOut>({
    queryKey: ["rs-status", market],
    queryFn: ({ signal }) => apiGet(`/api/rs/status?market=${market}`, signal),
    enabled: empty,
    refetchInterval: (q) => (q.state.data?.running ? 5_000 : 60_000),
  });
  // A run that finishes brings the list in without a click.
  const running = status.data?.running;
  useEffect(() => {
    if (running === false && empty) refetch();
  }, [running, empty, refetch]);

  const items = data?.items ?? [];
  const note = data ? fallNote(data) : null;
  const symbols = useMemo(() => items.map((i) => i.symbol), [items]);
  const { quotes } = useWatchlistQuotes(symbols);

  const runNow = useCallback(() => {
    apiSend(`/api/rs/run?market=${market}`, "POST")
      .then(() => status.refetch())
      .catch(() => {});
  }, [status, market]);

  const toggle = (label: string, title: string, on: boolean, next: Partial<RsView>) => (
    <button
      key={label}
      type="button"
      title={title}
      aria-pressed={on}
      className={on ? "text-bb-accent font-bold" : "text-bb-text-sec hover:text-bb-text"}
      onClick={() => setView((v) => ({ ...v, ...next }))}
    >
      {label}
    </button>
  );
  // The market switch stays on screen whatever the list answers: a market with no file yet
  // must not lock the user out of the other one.
  const markets = (
    <div className={`px-1 flex items-center gap-2 ${TICK_NOTE}`}>
      {RS_MARKETS.map((m) => toggle(m.key, m.title, market === m.key, { market: m.key }))}
      {market === "TH" && (
        <span className="ml-auto">
          {toggle(
            "LIQUID",
            "Only shares with market cap ≥ ฿3bn and ≥ ฿10M traded a day (50 sessions). The percentile is among every ranked SET share either way",
            view.liquid,
            { liquid: !view.liquid }
          )}
        </span>
      )}
    </div>
  );
  const controls = (
    <div className={`px-1 flex items-center gap-2 ${TICK_NOTE}`}>
      {RS_SORTS.map((s) => toggle(s.label, s.title, view.sort === s.key, { sort: s.key }))}
    </div>
  );
  const plain = (text: string, warn = false) => (
    <>
      {markets}
      <Notice text={text} colors={colors} warn={warn} />
    </>
  );

  if (!data && error) return plain(errorText(error) ?? "error", true);
  if (isLoading) return plain("loading…");
  if (empty) {
    const st = status.data;
    const text = st?.running
      ? `computing ${st.expected_session} · ${st.phase ?? ""}${
          st.total
            ? ` ${st.done.toLocaleString("en-US")} / ${st.total.toLocaleString("en-US")}`
            : ""
        }${st.waiting ? ` · ${st.waiting}` : ""}`
      : st?.claim
        ? `${String(st.claim.device)} is computing ${st.expected_session}`
        : (st?.last_error ?? st?.waiting ?? data?.error ?? "no RS session yet");
    return (
      <>
        {markets}
        <Notice text={text} colors={colors} warn={!st?.running && !!st?.last_error} />
        {!st?.running && st?.mode === "auto" && (
          <div className={`px-1 ${TICK_NOTE}`}>
            <button type="button" className="text-bb-accent hover:opacity-70" onClick={runNow}>
              RUN NOW
            </button>
            <span className="text-bb-text-sec">
              {" "}
              · {RS_MARKETS.find((m) => m.key === market)?.runNote}
            </span>
          </div>
        )}
      </>
    );
  }

  return (
    <>
      {markets}
      <Notice text={data ? `${rsHeadline(data)} · momentum, context only` : ""} colors={colors} />
      {controls}
      {note && <Notice text={note} colors={colors} warn={!data?.price_fields} />}
      <table className={`${TICK_TABLE} border-collapse`}>
        <Head extra="RS" colors={colors} />
        <tbody>
          {items.map((it) => {
            const q = quotes[it.symbol];
            const stale = q ? staleMoveStyle(q) : null;
            const trend = rsTrend(it.rs, it.rs_3m);
            const fm = view.sort === "fall" ? fallMark(it, data?.price_fields) : null;
            return (
              <FeedRow
                key={it.symbol}
                symbol={it.symbol}
                label={displaySymbol(it)}
                price={q?.regularMarketPrice ?? it.close}
                pct={q?.regularMarketChangePercent}
                dim={stale?.opacity}
                extra={`${rsCell(it)}${fm?.mark ?? ""}`}
                extraColor={trend === "up" ? UP : trend === "down" ? DOWN : undefined}
                title={[rsTooltip(it, data?.currency), fm?.title, stale?.title]
                  .filter(Boolean)
                  .join("\n")}
                colors={colors}
                onOpen={onSymbolClick}
                ext={q}
              />
            );
          })}
        </tbody>
      </table>
    </>
  );
});
