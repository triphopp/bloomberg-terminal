"use client";

/**
 * PORT → RISK, the top of the page (2026-12-22): six figures that answer
 * "how risky is the book now", drawn as the ANALYTICS strip, and the rows of
 * "what else to look at" that stand under the TRADE GUARD list.
 *
 * Risk, size and the bad day come from the risk line (real NAV of that day) so
 * the strip and the chart below never disagree. /risk/metrics answers the same
 * question by another window, so a percentage of it does not belong here.
 * The 0–100 score was cut — nobody could say what 77 meant.
 *
 * Headings are English and every multiple or % names its base (2026-12-23):
 * "1.50× เงิน" did not say whose money. The line above the figures names the
 * account and its NAV, because the page follows the account picked at the top.
 * With a loan in the book the same figures are said against NET EQUITY too: a loss
 * falls on the user's own money, the lender is owed the same.
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import type { components } from "@/lib/api-types.gen";
import { apiGet, errorText } from "../../../lib/api";
import { daySwing, levelOf } from "../../../lib/risk-line-view";
import type { Colors } from "../helpers";
import { fmtAmt, fmtQty, fundScopeOf, pnlColor } from "../helpers";
import { netEquity } from "../own-money";
import { portfolioQueries } from "../queries";
import { useBorrowed } from "../useBorrowed";
import { postRiskDecision } from "./DecisionJournalPanel";
import type { RebalData, RebalRow } from "./RebalancePanel";
import { LEVEL_CLASS, LEVEL_TEXT } from "./RiskLinePanel";
import { Kpi } from "./Section";
import { reviewChoices } from "./hold-review";

type RiskLine = components["schemas"]["RiskLineOut"];

export interface GuardHead {
  day_pnl_pct: number | null;
  nav_drawdown_pct: number | null;
  size_multiplier: number;
  size_multiplier_why: string[];
}

const signed = (v: number | null | undefined, d = 2) =>
  v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(d)}%`;

/** Which money the page is about: every account together, one account, or the fund. */
function useScopeName(accountId: string): string {
  const { data } = useQuery(portfolioQueries.accounts());
  if (fundScopeOf(accountId)) return "FUND";
  if (!accountId || accountId === "all") return "ALL ACCOUNTS";
  const list = Array.isArray(data) ? (data as { id: string; name: string }[]) : [];
  return `${list.find((a) => a.id === accountId)?.name ?? accountId} ONLY`;
}

export function RiskKpis({
  accountId,
  line,
  guard,
  colors,
}: {
  accountId: string;
  line?: RiskLine;
  guard?: GuardHead;
  colors: Colors;
}) {
  const last = line?.latest;
  const swing = daySwing(last?.sigma);
  const ratio = last?.sigma != null && line?.sigma_median ? last.sigma / line.sigma_median : null;
  const level = levelOf(ratio);
  const usual = daySwing(line?.sigma_median);
  const size = guard?.size_multiplier;
  const scope = useScopeName(accountId);
  const borrowed = useBorrowed(accountId, "THB");
  const own = borrowed && last?.nav != null ? netEquity(last.nav, borrowed.owed) : null;
  /** `v` is said against NAV; this is the same amount against the user's own money. */
  const ofOwn = (v: number, text: (x: number) => string) =>
    own?.times == null ? "" : ` · ${text(v * own.times)} NET EQUITY`;
  return (
    <div className="grid gap-x-6 gap-y-3 grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 pb-3 border-b border-bb-border-mid">
      <div className="col-span-full text-[9px] font-mono text-bb-text-sec">
        <span className="font-bold text-bb-text">{scope}</span>
        {last?.nav != null && (
          <>
            {" · NAV "}
            <span className="font-bold text-bb-text">฿{fmtAmt(last.nav)}</span> ({last.date})
          </>
        )}
        {own && borrowed && (
          <>
            {` · LOANS ฿${fmtAmt(borrowed.owed)} · NET EQUITY `}
            <span className="font-bold text-bb-text">
              {own.equity < 0 ? "−" : ""}฿{fmtAmt(Math.abs(own.equity))}
            </span>
            {own.times == null ? " (owes more than the book)" : ` (NAV = ${own.times.toFixed(2)}×)`}
          </>
        )}
        {" — the base of every figure below"}
      </div>
      <Kpi
        colors={colors}
        label="RISK LEVEL"
        value={
          <span className={level ? LEVEL_CLASS[level] : undefined}>
            {ratio == null ? "—" : `${ratio.toFixed(2)}× USUAL`}
          </span>
        }
        sub={usual == null ? "\u00a0" : `USUAL = ±${usual.toFixed(2)}% a day`}
        title={`${level ? `${LEVEL_TEXT[level]} — ` : ""}DAILY SWING now ÷ your own median of the past year (USUAL)`}
      />
      <Kpi
        colors={colors}
        label="DAILY SWING"
        value={swing == null ? "—" : `±${swing.toFixed(2)}% NAV`}
        sub={
          swing != null && last
            ? `±฿${fmtAmt((swing / 100) * last.nav)} a day${ofOwn(swing, (x) => `±${x.toFixed(2)}%`)}`
            : "\u00a0"
        }
        title="On about 2 days in 3 the book moves no more than this"
      />
      <Kpi
        colors={colors}
        label="BAD DAY · CVaR 95"
        value={last?.cvar_thb == null ? "—" : `−฿${fmtAmt(last.cvar_thb)}`}
        sub={
          last?.cvar == null
            ? "\u00a0"
            : `−${(last.cvar * 100).toFixed(2)}% NAV${
                ofOwn(last.cvar * 100, (x) => `−${x.toFixed(2)}%`) || " · worst 1 day in 20"
              }`
        }
        title={`Average loss of the worst 5% of the last 250 days, holding this book (CVaR 95%)${
          last?.cvar_iv
            ? `\nOptions are priced again on every simulated day, one day of time value included; the worse case is used, now:${
                last.cvar_iv === "HELD" ? " IV held" : " IV moved with the VIX"
              }`
            : ""
        }`}
      />
      <Kpi
        colors={colors}
        label="EXPOSURE"
        value={last?.gross == null ? "—" : `${last.gross.toFixed(2)}× NAV`}
        sub={
          (last?.options_share
            ? `options ${(last.options_share * 100).toFixed(2)}% of EXPOSURE`
            : "no options") +
          (last?.gross == null ? "" : ofOwn(last.gross, (x) => `${x.toFixed(2)}×`))
        }
        title="All positions added up ÷ NAV — an option counts as the shares it moves like (the same delta as POSITIONS), not its premium"
      />
      <Kpi
        colors={colors}
        label="TODAY"
        value={signed(guard?.day_pnl_pct)}
        color={guard?.day_pnl_pct == null ? undefined : pnlColor(guard.day_pnl_pct)}
        sub={`${signed(guard?.nav_drawdown_pct)} from the peak (DD)`}
        title="Prices now against yesterday's close · NAV (money in and out left out) against its one-year peak"
      />
      <Kpi
        colors={colors}
        label="NEW TRADE SIZE"
        value={
          <span
            className={
              size == null || size === 1
                ? undefined
                : size === 0
                  ? "text-bb-down-soft"
                  : "text-bb-warn"
            }
          >
            {size == null ? "—" : `${size}× NORMAL`}
          </span>
        }
        sub={
          [size === 0 ? "no new trades" : "", ...(guard?.size_multiplier_why ?? [])]
            .filter(Boolean)
            .join(" · ") || "no rule limits it"
        }
        title={[
          "Size TRADE GUARD allows for a new trade, against the normal size",
          ...(guard?.size_multiplier_why ?? []),
        ].join("\n")}
      />
    </div>
  );
}

/** The chart's own defaults: 3 months, today's volatility, no expected return. */
const AHEAD = { horizon: 63, n_paths: 20_000 };

interface HoldAhead {
  nav: number;
  /** Signed returns, % of NAV (`var95_pct` is the same loss without its sign). */
  final: { p5: number; p50: number };
  p_loss: number;
  note?: string;
}

/** The one line kept from the Monte Carlo page: this book, untouched, in 3 months. */
export function HoldAheadLine({
  accountId,
  currency,
}: { accountId: string; currency: "THB" | "USD" }) {
  const { data, error } = useQuery<HoldAhead>({
    queryKey: ["risk-hold-ahead", accountId, currency],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams({
        horizon: String(AHEAD.horizon),
        n_paths: String(AHEAD.n_paths),
        vol: "current",
        drift_annual_pct: "0",
        base_currency: currency,
      });
      if (accountId !== "all") qs.set("account_id", accountId);
      return apiGet<HoldAhead>(`/api/v2/portfolio/risk/monte-carlo?${qs}`, signal);
    },
    staleTime: 5 * 60_000,
    gcTime: 60 * 60_000,
  });
  const sym = currency === "THB" ? "฿" : "$";
  const at = (p: number, nav: number) =>
    `${signed(p)} NAV (${p >= 0 ? "+" : "−"}${sym}${fmtAmt(Math.abs((nav * p) / 100))})`;
  return (
    <p
      className="-mt-5 text-[10px] font-mono text-bb-text-sec"
      title="Real days drawn from price history, 20,000 paths of 63 trading days, nothing bought or sold on the way, expected return set to 0 — options are priced again on every day of every path. A range of what could happen, not a forecast"
    >
      Held as it is for 3 months{" "}
      {data?.final ? (
        <>
          · median <b className="text-bb-text">{at(data.final.p50, data.nav)}</b> · worst 1 in 20
          starts at <b className="text-bb-text">{at(data.final.p5, data.nav)}</b> · chance of ending
          at a loss <b className="text-bb-text">{data.p_loss.toFixed(0)}%</b>
        </>
      ) : error ? (
        `· could not compute — ${errorText(error)}`
      ) : data ? (
        `· ${data.note ?? "not enough data to simulate"}`
      ) : (
        "· simulating…"
      )}
    </p>
  );
}

export interface TodoMetrics {
  ensemble_signal: "STABLE" | "FAT_TAIL_RISK" | "CORRELATION_RISK";
  last_return_date?: string | null;
  breach_hist: boolean;
  breach_cf: boolean;
  breach_mc: boolean;
}

/** What else to look at, under the TRADE GUARD list: winners grown past their
 *  slice, then what the figures at the foot of the page say (`onDetail`). */
export function RiskTodo({
  accountId,
  metrics: m,
  line,
  rebal,
  failed,
  sym,
  onDetail,
}: {
  accountId: string;
  metrics?: TodoMetrics;
  line?: RiskLine;
  rebal?: RebalData;
  /** The checks that gave no answer: with one of them, an empty list is not "nothing to do". */
  failed: readonly { what: string; error: unknown }[];
  sym: string;
  onDetail: () => void;
}) {
  const trims = rebal?.rows.filter((r) => r.status === "TRIM") ?? [];
  const todo: string[] = [];
  const last = line?.latest;
  const ratio = last?.sigma != null && line?.sigma_median ? last.sigma / line.sigma_median : null;
  if (ratio != null && ratio >= 2)
    todo.push(`Risk is ${ratio.toFixed(2)}× your usual — see what moves the book`);
  if (m && (m.breach_hist || m.breach_cf || m.breach_mc))
    todo.push(
      `The last close${m.last_return_date ? ` (${m.last_return_date})` : ""} fell more than expected — check what is unusual`
    );
  if (m?.ensemble_signal === "CORRELATION_RISK")
    todo.push("Holdings are starting to move together — spreading helps less");
  if (m?.ensemble_signal === "FAT_TAIL_RISK")
    todo.push("Big down days come more often than the average suggests");
  if (!todo.length && !trims.length && !failed.length) return null;
  return (
    <div>
      <h4 className="text-[9px] font-mono text-bb-text-sec pb-1">Also worth a look</h4>
      {failed.map((f) => (
        <div key={f.what} role="alert" className="py-[3px] text-[10px] font-mono text-bb-down-soft">
          Not checked: {f.what} — {errorText(f.error)}
        </div>
      ))}
      {trims.map((r) => (
        <TrimRow key={r.symbol} row={r} accountId={accountId} sym={sym} />
      ))}
      {todo.map((text) => (
        <button
          type="button"
          key={text}
          onClick={onDetail}
          className="flex gap-2 w-full text-left py-[3px] text-[10px] font-mono text-bb-text hover:opacity-80"
        >
          {text}
          <span className="text-bb-accent">↓</span>
        </button>
      ))}
    </div>
  );
}

/** A winner past its slice: how much brings it back, or why not now. The reason and
 *  its review date go to the decision journal and quiet the weekly alert until then. */
function TrimRow({ row: r, accountId, sym }: { row: RebalRow; accountId: string; sym: string }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [days, setDays] = useState(14);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    if (!reason.trim() || busy) return;
    setBusy(true);
    setErr(null);
    try {
      await postRiskDecision({
        kind: "REBALANCE",
        decision: "HOLD",
        reason: reason.trim(),
        symbol: r.symbol,
        yf_symbol: r.yf_symbol ?? null,
        account_id: accountId !== "all" ? accountId : null,
        review_days: days,
        // What was declined, as it stood: the reason is read against these.
        snapshot: {
          weight_pct: r.weight_pct,
          target_pct: r.target_pct,
          growth_pct: r.growth_pct,
          sell_shares: r.sell_shares,
          sell_value: r.sell_value,
          est_realized: r.est_realized,
          price: r.price ?? null,
        },
      });
      setOpen(false);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["rebalance"] }),
        qc.invalidateQueries({ queryKey: ["risk-decisions"] }),
      ]);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="py-[3px] text-[10px] font-mono">
      <div className="flex flex-wrap items-baseline gap-x-3" title={r.reasons.join(" · ")}>
        <span className="text-bb-text">
          <b>{r.symbol}</b> winner past its slice
          <span className="text-bb-text-sec">
            {" "}
            · gain {signed(r.growth_pct)} · weight {r.weight_pct.toFixed(2)}% target{" "}
            {r.target_pct.toFixed(2)}% · to sell
          </span>{" "}
          {fmtQty(r.sell_shares)} shares ({sym}
          {fmtAmt(r.sell_value)})
          {r.hold_ended && <span className="text-bb-warn"> · review date passed</span>}
        </span>
        <button
          type="button"
          aria-pressed={open}
          onClick={() => setOpen((v) => !v)}
          className="text-[9px] font-bold text-bb-accent"
          title="Record that you are not selling now, with a reason and a review date — it warns again on that day"
        >
          NOT YET
        </button>
      </div>
      {open && (
        <div className="flex flex-wrap items-baseline gap-3 py-1 text-[9px]">
          <input
            // biome-ignore lint/a11y/noAutofocus: opened by an explicit click
            autoFocus
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void save();
              if (e.key === "Escape") setOpen(false);
            }}
            placeholder="Why not sell now (required)"
            aria-label={`Why not sell ${r.symbol}`}
            className="min-w-[200px] flex-1 border-b border-bb-border bg-transparent px-1 text-bb-text"
          />
          <label className="flex items-baseline gap-1 text-bb-text-sec">
            Review in
            <select
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="text-[9px] text-bb-text"
            >
              {reviewChoices().map((c) => (
                <option key={c.days} value={c.days}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={busy || !reason.trim()}
            onClick={() => void save()}
            className={reason.trim() ? "font-bold text-bb-accent" : "font-bold text-bb-text-dim"}
          >
            SAVE
          </button>
          <button type="button" onClick={() => setOpen(false)} className="text-bb-text-sec">
            CANCEL
          </button>
          {err && <span className="text-bb-down-soft">{err}</span>}
        </div>
      )}
    </div>
  );
}
