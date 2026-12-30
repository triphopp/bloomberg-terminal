"use client";

/**
 * OPT — options analysis for one underlying (Shift+O, nav key 8, `options(SYM)`).
 *
 * The STRUCTURE → IV panel on MKT is a 350px glance; this is the room for it:
 *   top    IV SMILE (the same model and panel, full size) │ TERM · MOVE / CONE · 45D / GEX /
 *          0DTE · 30–45D / TAPE · HEDGE CHECK
 *   bottom the options workbench (CHAIN · STRATEGIES · BUILDER · GREEKS · VOL SURFACE)
 * One expiry drives all three: picking it in any of them moves the others.
 *
 * The symbol is `optionsSymbolAtom` (kept across reloads). Shift+O from MKT or a
 * stock page hands it the symbol on screen first.
 *
 * Not on the quote stream: while the US regular session is open the page
 * re-reads the chains every 5 min and the term surface every 10 (the backend's
 * cache for each, `lib/options-live.ts`); shut, it reads once and waits for ↻.
 * The header says which, and how old the data is.
 *
 * Yahoo blanks option quotes for much of the time the US market is shut (the Thai
 * morning). DATA = AUTO then shows the last saved session, marked SAVED · date; the
 * menu opens any of the ~20 sessions kept (`lib/saved-chain.ts`), and then nothing
 * live is mixed in: no live SPOT, no re-read, days counted from that day.
 */

import { useAtom, useAtomValue, useSetAtom } from "jotai";
import { RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useOpenPortOptions } from "../../alerts/useOpenPortOptions";
import { useAskContext } from "../../ask";
import {
  currentViewAtom,
  isDarkModeAtom,
  marketSearchSymbolAtom,
  optionsSymbolAtom,
} from "../../atoms";
import { useOpenOptionLots } from "../../chart/OptionLevels";
import { useIvSmile } from "../../hooks/useIvSmile";
import { useSavedSessions, useStockQuote } from "../../hooks/useStockData";
import { optionsUnderlying } from "../../lib/index-proxy";
import { fmtPriceStd } from "../../lib/number-format";
import { openLotsOn } from "../../lib/option-levels";
import {
  OPT_REFRESH_MS,
  fmtDataAge,
  liveInterval,
  usRegularSessionOpen,
} from "../../lib/options-live";
import { SAVED_AUTO, isPickedDay, savedChoices } from "../../lib/saved-chain";
import { ceresColors } from "../../lib/theme-config";
import { IvSmilePanel } from "../iv-smile-panel";
import { type ChainFocus, OptionsTab } from "../options-tab";
import { ConePanel, useConeRows } from "./cone-panel";
import { DtePanel } from "./dte-panel";
import { GexPanel } from "./gex-panel";
import { PanelTabs } from "./opt-controls";
import { SavedChainTag } from "./saved-chain-tag";
import { SPLIT_V, SplitDivider, useSplitShare } from "./split-divider";
import { TapePanel } from "./tape-panel";
import { TermPanel, useTermStructure } from "./term-panel";
import { UnderlyingBox } from "./underlying-box";

const ACCENT = "#FF9800";
type RightPane = "term" | "cone" | "gex" | "dte" | "tape";
const RIGHT_PANES: readonly RightPane[] = ["term", "cone", "gex", "dte", "tape"];
const RIGHT_TABS: readonly (readonly [RightPane, string])[] = [
  ["term", "TERM · MOVE"],
  ["cone", "CONE · 45D"],
  ["gex", "GEX · DEALER Γ"],
  ["dte", "0DTE · 30–45D"],
  ["tape", "TAPE · HEDGE CHECK"],
];
const LS_RIGHT = "bloomberg_opt_right";
const LIVE_COLOR = "#4CAF50";

/** Wall clock for the session check and the data age; ticks every 30 s. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);
  return now;
}

export function OptionsView() {
  const isDarkMode = useAtomValue(isDarkModeAtom);
  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;
  const [picked, setSymbol] = useAtom(optionsSymbolAtom);
  // An index or future with no chain of its own (^GSPC, ES=F …) is read through
  // the fund that tracks it (SPY) — lib/index-proxy.ts. The field keeps what was
  // typed; everything below runs on `symbol`.
  const { symbol, proxyOf } = picked
    ? optionsUnderlying(picked)
    : { symbol: "", proxyOf: null as string | null };

  // Smile │ right panel split, draggable (split-divider.tsx).
  const [split, setSplit] = useSplitShare();
  const topRow = useRef<HTMLDivElement>(null);
  // Top row ─ workbench split, draggable the same way (horizontal bar).
  const [vsplit, setVsplit] = useSplitShare(SPLIT_V);
  const body = useRef<HTMLDivElement>(null);

  // Right-hand panel: TERM, GEX or TAPE. GEX is fetched only while shown — in US
  // hours its first read takes up to a dozen expiries from Yahoo.
  const [right, setRight] = useState<RightPane>(() => {
    if (typeof window === "undefined") return "term";
    try {
      const saved = localStorage.getItem(LS_RIGHT) as RightPane | null;
      return saved && RIGHT_PANES.includes(saved) ? saved : "term";
    } catch {
      return "term";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(LS_RIGHT, right);
    } catch {
      /* ignore */
    }
  }, [right]);

  const now = useNow();
  // Which chain the page reads: AUTO, or a saved day. Of this symbol only, and not kept
  // across a reload — a page must not open on an old day without being asked to.
  const [day, setDay] = useState<{ symbol: string; saved: string } | null>(null);
  const saved = day?.symbol === symbol ? day.saved : SAVED_AUTO;
  const pickedDay = isPickedDay(saved);
  const sessions = useSavedSessions(symbol || null).data;
  const check = sessions?.liveCheck;
  const live = usRegularSessionOpen(new Date(now)) && !pickedDay;
  const chainMs = liveInterval(live, OPT_REFRESH_MS.chain);
  const smile = useIvSmile(symbol || null, !!symbol, chainMs, saved);
  // A surface cell clicked → the CHAIN below opens at that strike (nonce: the same cell again
  // scrolls again). Cleared with the symbol.
  const [chainFocus, setChainFocus] = useState<ChainFocus | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: symbol and day are the trigger
  useEffect(() => setChainFocus(null), [symbol, saved]);
  const term = useTermStructure(
    symbol || null,
    smile.quotedOnly,
    liveInterval(live, OPT_REFRESH_MS.surface),
    saved
  );
  // CONE open: the expiries past the first ten that it needs join the page's rows, so the header
  // and the smile's σ lines read the same ±1σ for them as the cone does.
  const cone = useConeRows(
    symbol || null,
    term,
    right === "cone",
    liveInterval(live, OPT_REFRESH_MS.surface),
    saved
  );
  const updatedAt = Math.max(term.updatedAt, ...smile.slices.map((s) => s.dataVersion ?? 0));
  const age = fmtDataAge(updatedAt, now);
  const expiry = smile.expiry;
  const row = cone.rows.find((r) => r.expiry === expiry);
  // One ±1σ for the page: the header's, the term table's and the lines on the smile.
  const movePctOf = (value: string) => cone.rows.find((r) => r.expiry === value)?.movePct ?? null;
  // SPOT = the live price (the stock page's quote: stream + poll). The smile, term and
  // ±1σ were computed from the chain, read at its own underlying price minutes ago
  // (backend cache + 5-min poll) — shown beside SPOT when the two differ.
  const chainSpot = smile.slices.find((s) => s.data)?.data?.spot ?? term.spot ?? null;
  const quote = useStockQuote(symbol || null).data;
  const livePx =
    !pickedDay &&
    quote &&
    quote.regularMarketPrice > 0 &&
    String(quote.symbol ?? "").toUpperCase() === symbol
      ? quote.regularMarketPrice
      : null;
  const spot = livePx ?? chainSpot;
  const origin = smile.origin?.saved ? smile.origin : term.origin;
  const chainLag =
    livePx != null &&
    chainSpot != null &&
    chainSpot > 0 &&
    Math.abs(chainSpot / livePx - 1) >= 0.001
      ? chainSpot
      : null;

  useAskContext(
    symbol
      ? {
          symbols: [symbol],
          note: `Options analysis of ${symbol}${expiry ? `, expiry ${expiry}` : ""}${
            origin?.saved ? `, from the saved US session of ${origin.saved.session}` : ""
          }`,
        }
      : null
  );

  const sec = { color: colors.textSecondary };

  // The header leads out: SPOT → its chart on MKT, OPT → the options held on it in PORT.
  const setView = useSetAtom(currentViewAtom);
  const setChartSymbol = useSetAtom(marketSearchSymbolAtom);
  const openChart = (sym: string) => {
    setChartSymbol(sym);
    setView("market");
  };
  const openPortOptions = useOpenPortOptions();
  const held = openLotsOn(useOpenOptionLots().data ?? [], symbol).length;

  return (
    <div className="h-full flex flex-col overflow-hidden font-mono" style={{ background: "#000" }}>
      {/* ── Header: underlying + the expiry's headline numbers ─────────────── */}
      <div
        className="flex flex-wrap items-center gap-x-4 gap-y-1 px-3 py-1.5 shrink-0 border-b text-[11px]"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold tracking-wider" style={{ color: ACCENT }}>
          {held > 0 ? (
            <button
              type="button"
              onClick={openPortOptions}
              className="hover:underline"
              title={`You hold ${held} open option lot${held > 1 ? "s" : ""} on ${symbol} — open PORT → OPTIONS`}
            >
              OPT ›
            </button>
          ) : (
            "OPT"
          )}
        </span>
        <UnderlyingBox picked={picked} onPick={setSymbol} />
        {proxyOf && (
          <span
            className="whitespace-nowrap -ml-2"
            style={sec}
            title={`${proxyOf} has no option chain on Yahoo — showing ${symbol}, the fund that tracks it. Its price, strikes and GEX are the fund's, not the index's.`}
          >
            → <span style={{ color: colors.text, fontWeight: 700 }}>{symbol}</span> PROXY
          </span>
        )}
        {/* SPOT is the fund's price when a fund stands in, so it opens the fund; what was
            typed (gold, an index) has a link of its own. */}
        {proxyOf && (
          <button
            type="button"
            onClick={() => openChart(proxyOf)}
            className="whitespace-nowrap text-bb-text-sec hover:text-bb-text hover:underline"
            title={`Open the chart of ${proxyOf} itself on MKT`}
          >
            CHART {proxyOf} ›
          </button>
        )}
        {symbol ? (
          <button
            type="button"
            onClick={() => openChart(symbol)}
            className="hover:underline"
            title={`Open the chart of ${symbol} on MKT${proxyOf ? ` — this price is ${symbol}'s, not ${proxyOf}'s` : ""}`}
          >
            <Stat
              colors={colors}
              label="SPOT"
              value={`${spot != null && spot > 0 ? fmtPriceStd(spot) : "—"} ›`}
            />
          </button>
        ) : (
          <Stat colors={colors} label="SPOT" value="—" />
        )}
        {chainLag != null && (
          <span
            className="whitespace-nowrap -ml-3"
            style={sec}
            title="The smile, term structure, ±1σ and the chain below were computed from the option chain, read when the underlying was at this price. They catch up on the next chain read (every 5 min while the US market is open, or ↻)."
          >
            · CHAIN @ {fmtPriceStd(chainLag)}
          </span>
        )}
        <Stat
          colors={colors}
          label="EXP"
          value={expiry ? `${expiry} · ${row?.days ?? "—"}D` : "—"}
        />
        <Stat
          colors={colors}
          label="ATM IV"
          value={row?.atmIv != null ? `${row.atmIv.toFixed(1)}%` : "—"}
          color={ACCENT}
        />
        <Stat
          colors={colors}
          label="±1σ"
          value={
            // ATM IV·√(days/365) is a share of price: apply it to the live SPOT, not the
            // surface's underlying price of up to 10 min ago.
            row?.movePct != null && spot != null && spot > 0
              ? `${fmtPriceStd((spot * row.movePct) / 100)} (${row.movePct.toFixed(1)}%)`
              : "—"
          }
        />
        <Stat
          colors={colors}
          label="SKEW 90/110"
          value={row?.skew != null ? `${row.skew > 0 ? "+" : ""}${row.skew.toFixed(1)} vp` : "—"}
        />
        {term.shape && <Stat colors={colors} label="TERM" value={term.shape.shape} />}
        <span
          className="ml-auto whitespace-nowrap"
          title={
            live
              ? "US session open: chains re-read every 5 min, term surface every 10 min (the backend's cache for each). GEX re-reads every 5 min on its own."
              : "US market shut: Yahoo zeroes bid / ask / OI outside 09:30–16:00 ET, so the page does not re-read. ↻ reads now."
          }
        >
          {check?.state === "failed" && (
            <span
              className="text-bb-down"
              title={`The last check of the options pages against Yahoo (${check.session}) found: ${(check.failed ?? []).join(" · ")}`}
            >
              LIVE CHECK FAILED ·{" "}
            </span>
          )}
          {origin?.saved ? (
            <SavedChainTag origin={origin} />
          ) : live ? (
            <span style={{ color: LIVE_COLOR }}>● AUTO 5M</span>
          ) : (
            <span style={sec}>MARKET SHUT · NO AUTO</span>
          )}
          {age && !origin?.saved && <span style={sec}> · DATA {age.toUpperCase()}</span>}
        </span>
        <label
          className="flex items-center gap-1 text-bb-text-sec"
          title={`Which option chain the page reads. AUTO = Yahoo now, or the last saved session when the US market is shut and Yahoo has no quotes. The last ${sessions?.keepSessions ?? 20} US sessions are kept. Live check of this code: ${check ? check.state.replace("_", " ") : "unknown"}${check?.lastVerified ? `, last passed ${check.lastVerified.session}` : ""}.`}
        >
          DATA
          <select
            aria-label="Option chain session"
            value={saved}
            onChange={(e) => setDay({ symbol, saved: e.target.value })}
            className={`bg-transparent cursor-pointer py-0.5 ${pickedDay ? "text-bb-accent" : "text-bb-text"}`}
          >
            {savedChoices(sessions).map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          aria-label="Refresh options data"
          className="hover:opacity-70"
          onClick={() => {
            smile.refresh();
            term.refetch();
          }}
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${smile.fetching || term.fetching ? "animate-spin" : ""}`}
            style={sec}
          />
        </button>
      </div>

      {!symbol ? (
        <div className="flex-1 flex items-center justify-center text-[12px]" style={sec}>
          Type an underlying above (e.g. SPY, INTC).
        </div>
      ) : (
        <div ref={body} className="flex-1 min-h-0 flex flex-col">
          {/* ── Top: smile │ term structure ─────────────────────────────────── */}
          <div
            ref={topRow}
            className="flex shrink-0"
            style={{ height: `${vsplit}%`, minHeight: 160 }}
          >
            <div className="min-w-0 shrink-0" style={{ width: `${split}%` }}>
              <IvSmilePanel
                model={smile}
                colors={colors}
                liveSpot={livePx}
                withSurface
                surfaceRefetchMs={chainMs}
                movePctOf={movePctOf}
                surfaceStrikes={term.strikes}
                onSelectSurfaceCell={(cell) => {
                  // The cell's expiry drives the page; the chain below scrolls to its strike.
                  if (cell.expiry !== expiry) smile.selectExpiry(cell.expiry);
                  if (smile.compare) smile.setCompare(false);
                  setChainFocus((prev) => ({ ...cell, nonce: (prev?.nonce ?? 0) + 1 }));
                }}
              />
            </div>
            <SplitDivider share={split} onChange={setSplit} rowRef={topRow} colors={colors} />
            <div className="flex-1 min-w-0 flex flex-col">
              <PanelTabs tabs={RIGHT_TABS} value={right} onPick={setRight} colors={colors} />
              <div className="flex-1 min-h-0">
                {right === "gex" ? (
                  <GexPanel
                    symbol={symbol}
                    colors={colors}
                    liveSpot={livePx}
                    saved={saved}
                    onOpenTape={() => setRight("tape")}
                  />
                ) : right === "dte" ? (
                  <DtePanel
                    symbol={symbol}
                    saved={saved}
                    colors={colors}
                    onOpenTape={() => setRight("tape")}
                  />
                ) : right === "cone" ? (
                  <ConePanel
                    symbol={symbol}
                    term={term}
                    cone={cone}
                    spot={spot}
                    colors={colors}
                    selectedExpiry={expiry}
                    onSelectExpiry={smile.selectExpiry}
                    onShowAll={() => smile.setQuotedOnly(false)}
                  />
                ) : right === "tape" ? (
                  <TapePanel symbol={symbol} colors={colors} />
                ) : (
                  <TermPanel
                    model={term}
                    colors={colors}
                    selectedExpiry={expiry}
                    onSelectExpiry={smile.selectExpiry}
                    onShowAll={() => smile.setQuotedOnly(false)}
                  />
                )}
              </div>
            </div>
          </div>

          <SplitDivider
            orientation="horizontal"
            share={vsplit}
            onChange={setVsplit}
            rowRef={body}
            colors={colors}
            label="Resize the top panels and the options workbench below"
          />

          {/* ── Bottom: workbench ───────────────────────────────────────────── */}
          <div
            className="flex-1 min-h-0 overflow-y-auto px-3 py-2"
            style={{ background: colors.background }}
          >
            <OptionsTab
              key={`${symbol}:${saved}`}
              symbol={symbol}
              saved={saved}
              colors={colors}
              expiry={expiry}
              onExpiryChange={smile.selectExpiry}
              allExpiries
              refetchMs={chainMs}
              hideSurface
              focus={chainFocus}
            />
          </div>
        </div>
      )}
    </div>
  );
}

function Stat({
  label,
  value,
  color,
  colors,
}: {
  label: string;
  value: string;
  color?: string;
  colors: typeof ceresColors.dark;
}) {
  return (
    <span className="whitespace-nowrap">
      <span style={{ color: colors.textSecondary }}>{label} </span>
      <span className="tabular-nums" style={{ color: color ?? colors.text }}>
        {value}
      </span>
    </span>
  );
}
