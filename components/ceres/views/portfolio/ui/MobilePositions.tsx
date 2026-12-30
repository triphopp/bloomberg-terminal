"use client";
/**
 * PORT → POSITIONS on a phone (< 768px, 2026-12-18): the book as a list, not a
 * table. One row per symbol (lots merged, as the table does), two lines:
 *
 *   SYMBOL ×lots TH                +฿1,234.00
 *   1,000 @ ฿65.25 · D +0.21%          +3.21%
 *
 * A tap opens the row's actions (CHART · CARD · THESIS · EDIT · SELL) as a 40px
 * bar under it — the table's hover buttons, which a finger could not hit.
 * Account and sub-port headers are slim, sticky and fold on a tap. Every figure
 * is computed by OpenPositionsTab with the table's own formulas; this file only
 * lays them out. Colours: the theme's `bb-*` tokens (PORT is always dark).
 */
import { ChevronDown, ChevronRight, Loader2, RefreshCw } from "lucide-react";
import { useState } from "react";
import { fmtX } from "../../../lib/option-leverage";
import { signedAmt } from "../book-day";
import { fmtAmt } from "../helpers";
import type { BookTotals } from "../queries";
import type { OptionLot } from "../tabs/OptionsTab";
import { toneClass } from "./MobilePort";

export type MobileActionTone = "sec" | "accent" | "down" | "thesis";

export interface MobileAction {
  id: string;
  label: string;
  tone: MobileActionTone;
  run: () => void;
}

export interface MobileRow {
  key: string;
  symbol: string;
  lots: number;
  /** Percent of it kept in the reserve for loan payments; null = none. */
  reserved: number | null;
  qty: string;
  /** Last price, formatted with its currency symbol; null = no quote. */
  last: string | null;
  pnl: number | null;
  pct: number | null;
  dayPct: number | null;
  /** Its market is shut while others trade — stepped back, never hidden. */
  dimmed: boolean;
  actions: MobileAction[];
}

export interface MobileDay {
  label: string;
  pct: number;
  pnl: number;
}

export interface MobileSection {
  key: string;
  /** null = the account has one sub-port (or none): no header of its own. */
  label: string | null;
  color: string;
  pnl: number;
  day: MobileDay | null;
  collapsed: boolean;
  onToggle: () => void;
  rows: MobileRow[];
}

export interface MobileGroup {
  key: string;
  name: string;
  color: string;
  count: number;
  mv: number;
  pnl: number;
  day: MobileDay | null;
  collapsed: boolean;
  onToggle: () => void;
  sections: MobileSection[];
}

const ACTION_TONE: Record<MobileActionTone, string> = {
  sec: "text-bb-text-sec",
  accent: "text-bb-accent",
  down: "text-bb-down-soft",
  thesis: "text-violet-400",
};

const pctText = (n: number) => `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;

/** Count, filter, DETAILS and refresh — the one row above the list. */
export function MobileBookBar({
  count,
  filter,
  setFilter,
  detailsOpen,
  setDetailsOpen,
  onRefresh,
  refreshing,
}: {
  count: string;
  filter: string;
  setFilter: (v: string) => void;
  detailsOpen: boolean;
  setDetailsOpen: (v: boolean) => void;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  return (
    <div className="flex h-11 shrink-0 items-center gap-2 border-b border-bb-border bg-bb-surface-deep pl-3 font-mono">
      <span className="shrink-0 text-[11px] text-bb-text-sec">{count}</span>
      <input
        type="search"
        inputMode="search"
        aria-label="Filter by symbol or sector"
        placeholder="filter"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        className="h-8 min-w-0 flex-1 border-b border-bb-border bg-transparent px-1 text-[13px] text-bb-text outline-none placeholder:text-bb-text-dim"
      />
      <button
        type="button"
        aria-pressed={detailsOpen}
        onClick={() => setDetailsOpen(!detailsOpen)}
        className={`flex h-10 shrink-0 items-center px-1 text-[11px] font-bold ${detailsOpen ? "text-bb-accent" : "text-bb-text-sec"}`}
      >
        DETAILS
        {detailsOpen ? (
          <ChevronDown className="ml-0.5 h-3.5 w-3.5" />
        ) : (
          <ChevronRight className="ml-0.5 h-3.5 w-3.5" />
        )}
      </button>
      <button
        type="button"
        onClick={onRefresh}
        disabled={refreshing}
        aria-label="Refresh positions"
        className="flex h-10 w-10 shrink-0 items-center justify-center"
      >
        {refreshing ? (
          <Loader2 className="h-4 w-4 animate-spin text-bb-accent" />
        ) : (
          <RefreshCw className="h-4 w-4 text-bb-text-sec" />
        )}
      </button>
    </div>
  );
}

/** The option book in one tappable line → PORTFOLIO → OPTIONS. USD, as there. */
export function MobileOptionsLine({
  lots,
  leverage,
  onOpen,
}: {
  lots: OptionLot[];
  /** Multiples of NAV from the book engine; null until the cash is known. */
  leverage: BookTotals["leverage"] | undefined;
  onOpen?: () => void;
}) {
  if (lots.length === 0) return null;
  const mv = lots.reduce((a, l) => a + (l.market_value_usd ?? 0), 0);
  const unreal = lots.reduce((a, l) => a + (l.unrealized_pnl_usd ?? 0), 0);
  return (
    <div className="shrink-0 border-b border-bb-border">
      <button
        type="button"
        onClick={onOpen}
        className="flex h-11 w-full items-center gap-2 px-3 text-left font-mono text-[11px] tabular-nums"
      >
        <span className="flex flex-col leading-tight">
          <span className="text-bb-text-sec">
            <span className="font-bold text-bb-accent">OPTIONS</span> {lots.length} open
          </span>
          {leverage && (
            <span className="text-bb-text-sec">
              <span className="text-bb-text">{fmtX(leverage.options)}</span> · TOTAL{" "}
              <span className="font-bold text-bb-text">{fmtX(leverage.total)}</span> NAV
            </span>
          )}
        </span>
        <span className="ml-auto flex flex-col text-right leading-tight">
          <span className="text-bb-text">${fmtAmt(mv)}</span>
          <span className={`font-bold ${toneClass(unreal)}`}>{signedAmt(unreal, "$", fmtAmt)}</span>
        </span>
        <ChevronRight aria-hidden className="h-4 w-4 text-bb-text-sec" />
      </button>
    </div>
  );
}

function DayFigure({ day, sym }: { day: MobileDay | null; sym: string }) {
  if (!day) return null;
  return (
    <span className="text-bb-text-sec">
      {day.label}{" "}
      <span className={`font-bold ${toneClass(day.pnl)}`}>
        {pctText(day.pct)} {signedAmt(day.pnl, sym, fmtAmt)}
      </span>
    </span>
  );
}

export function MobilePositions({ groups, sym }: { groups: MobileGroup[]; sym: string }) {
  // One row open at a time: its actions are the only 40px bar on screen.
  const [openRow, setOpenRow] = useState<string | null>(null);

  return (
    <div className="pb-4 font-mono tabular-nums">
      {groups.map((g) => (
        <section key={g.key} aria-label={g.name}>
          {/* Fill and borders on the wrapper: globals.css strips a button's own. */}
          <div
            className="sticky top-0 z-10 border-b border-l-[3px] border-bb-border bg-bb-surface"
            style={{ borderLeftColor: g.color }}
          >
            <button
              type="button"
              aria-expanded={!g.collapsed}
              onClick={g.onToggle}
              className="grid w-full grid-cols-[1fr_auto] items-center gap-x-3 py-1.5 pr-3 pl-2 text-left"
            >
              <span className="flex min-w-0 items-center gap-1.5">
                {g.collapsed ? (
                  <ChevronRight className="h-4 w-4 shrink-0 text-bb-text-sec" />
                ) : (
                  <ChevronDown className="h-4 w-4 shrink-0 text-bb-text-sec" />
                )}
                <span className="truncate text-[13px] font-bold" style={{ color: g.color }}>
                  {g.name}
                </span>
                <span className="text-[10px] text-bb-text-dim">{g.count}</span>
              </span>
              <span className={`text-right text-[13px] font-bold ${toneClass(g.pnl)}`}>
                {g.pnl === 0 ? "—" : signedAmt(g.pnl, sym, fmtAmt)}
              </span>
              <span className="truncate pl-[22px] text-[10px] text-bb-text-sec">
                MV <span className="text-bb-text">{`${sym}${fmtAmt(g.mv)}`}</span>
              </span>
              <span className="text-right text-[10px]">
                <DayFigure day={g.day} sym={sym} />
              </span>
            </button>
          </div>

          {!g.collapsed &&
            g.sections.map((sec) => (
              <div key={sec.key}>
                {sec.label != null && (
                  <div className="border-b border-bb-border bg-bb-surface-deep">
                    <button
                      type="button"
                      aria-expanded={!sec.collapsed}
                      onClick={sec.onToggle}
                      className="flex h-10 w-full items-center gap-1.5 pr-3 pl-5 text-left text-[11px]"
                    >
                      {sec.collapsed ? (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-bb-text-dim" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-bb-text-dim" />
                      )}
                      <span className="font-bold" style={{ color: sec.color }}>
                        {sec.label}
                      </span>
                      <span className="text-[10px] text-bb-text-dim">{sec.rows.length}</span>
                      <span className="ml-auto text-[10px]">
                        <DayFigure day={sec.day} sym={sym} />
                      </span>
                      <span className={`font-bold ${toneClass(sec.pnl)}`}>
                        {sec.pnl === 0 ? "—" : signedAmt(sec.pnl, sym, fmtAmt)}
                      </span>
                    </button>
                  </div>
                )}
                {!sec.collapsed &&
                  sec.rows.map((r) => {
                    const open = openRow === r.key;
                    return (
                      <div
                        key={r.key}
                        className={`border-b border-bb-border ${r.dimmed && !open ? "opacity-60" : ""} ${open ? "bg-bb-hover" : ""}`}
                      >
                        <button
                          type="button"
                          aria-expanded={open}
                          onClick={() => setOpenRow(open ? null : r.key)}
                          className="grid min-h-[48px] w-full grid-cols-[1fr_auto] items-center gap-x-3 px-3 py-1.5 text-left"
                        >
                          <span className="flex min-w-0 items-baseline gap-1.5">
                            <span className="truncate text-[13px] font-bold text-bb-text">
                              {r.symbol}
                            </span>
                            {r.lots > 1 && (
                              <span className="text-[10px] text-bb-text-dim">×{r.lots}</span>
                            )}
                            {r.reserved != null && (
                              <span className="shrink-0 text-[10px] font-bold text-bb-blue">
                                RSV {r.reserved}%
                              </span>
                            )}
                          </span>
                          <span className={`text-right text-[13px] font-bold ${toneClass(r.pnl)}`}>
                            {r.pnl == null ? "—" : signedAmt(r.pnl, sym, fmtAmt)}
                          </span>
                          <span className="truncate text-[11px] text-bb-text-sec">
                            {r.qty} @ <span className="text-bb-text">{r.last ?? "—"}</span>
                            {r.dayPct != null && (
                              <span className={`ml-2 ${toneClass(r.dayPct)}`}>
                                D {pctText(r.dayPct)}
                              </span>
                            )}
                          </span>
                          <span className={`text-right text-[11px] ${toneClass(r.pct)}`}>
                            {r.pct == null ? "" : pctText(r.pct)}
                          </span>
                        </button>
                        {open && (
                          <div className="flex border-t border-bb-border">
                            {r.actions.map((a) => (
                              <button
                                key={a.id}
                                type="button"
                                onClick={a.run}
                                className={`h-10 min-w-0 flex-1 text-[11px] font-bold ${ACTION_TONE[a.tone]}`}
                              >
                                {a.label}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
              </div>
            ))}
        </section>
      ))}
    </div>
  );
}
