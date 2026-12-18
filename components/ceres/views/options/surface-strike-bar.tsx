"use client";

/**
 * The line above the vol-surface grid: find a strike, then read both sides of it.
 *
 *   K [305 ] ✕ │ Jan 15 '27 · ◀ 305 ▶ +9.9% · +0.95σ │ C 8.20 / 8.45 IV 35.2% Δ +0.31 │ P …
 *
 * Typing a strike gives it a column in every expiry; a click on a cell fills the same line. C and
 * P stand side by side with their quotes, and clicking one opens that side in the chain below.
 */
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { useState } from "react";
import { bsDelta, daysToExpiry } from "../../lib/bs-greeks";
import { type AmericanIvContract, type IvSmileChain, SIDE_COLOR } from "../../lib/iv-smile";
import { fmtPriceStd } from "../../lib/number-format";
import {
  type SideQuote,
  chainStrikes,
  fmtStrike,
  nearestStrike,
  parseStrike,
  stepStrike,
  strikeQuotes,
} from "../../lib/surface-columns";
import type { ceresColors } from "../../lib/theme-config";

export interface SurfacePick {
  expiry: string;
  strike: number;
  side: "call" | "put";
}

export interface SurfaceChain {
  chain: IvSmileChain;
  /** CRR IV per contract; null = the chain's own (Yahoo) IV. */
  contracts: AmericanIvContract[] | null;
}

export function SurfaceStrikeBar({
  pick,
  source,
  spot,
  now,
  movePct,
  expiryLabel,
  pinned,
  twoLines,
  onPin,
  onPick,
  colors,
}: {
  pick: SurfacePick | null;
  /** The picked expiry's chain; null while it loads. Undefined = this page has none to show. */
  source: SurfaceChain | null | undefined;
  spot: number;
  /** The moment of a saved chain; undefined = now. */
  now?: Date;
  /** ±1σ to the picked expiry, percent of spot. */
  movePct: number | null;
  expiryLabel: string;
  pinned: number | null;
  /** Keep room for a second row, so picking a cell does not push the grid down. */
  twoLines: boolean;
  onPin: (strike: number | null) => void;
  onPick: (strike: number, side?: "call" | "put") => void;
  colors: typeof ceresColors.dark;
}) {
  const [draft, setDraft] = useState("");
  const [bad, setBad] = useState(false);
  const sec = { color: colors.textSecondary };
  const ink = { color: colors.text };
  const warn = { color: colors.accent };
  const inputStyle = { color: bad ? colors.negative : colors.text, borderColor: colors.border };

  const strikes = source ? chainStrikes(source.chain) : [];
  // The contract shown is a listed one: a ▼ cell stands at 282.24, the chain trades 282.5.
  const strike = pick ? (nearestStrike(strikes, pick.strike) ?? pick.strike) : null;
  const quotes =
    source && strike != null ? strikeQuotes(source.chain, strike, source.contracts) : null;
  const pct = strike != null && spot > 0 ? (strike / spot - 1) * 100 : null;
  const signed = (v: number, dp: number) => `${v >= 0 ? "+" : ""}${v.toFixed(dp)}`;

  const step = (direction: 1 | -1) => {
    const next = strike != null ? stepStrike(strikes, strike, direction) : null;
    if (next != null) onPick(next, pick?.side); // the side being read stays, also across spot
  };

  const sideText = (side: "call" | "put", q: SideQuote | null) => {
    if (!pick || strike == null) return null;
    const itm = side === "call" ? strike < spot : strike > spot;
    const delta =
      q?.ivPct != null
        ? bsDelta(
            spot,
            strike,
            Math.max(0.003, daysToExpiry(pick.expiry, now) / 365),
            0.05,
            q.ivPct / 100,
            side
          )
        : null;
    const active = pick.side === side;
    const tone = { color: SIDE_COLOR[side], fontWeight: 700 };
    const body = { color: active ? colors.text : colors.textSecondary };
    return (
      <button
        key={side}
        type="button"
        aria-pressed={active}
        title={`${side === "call" ? "Call" : "Put"} ${fmtStrike(strike)} — bid / ask, IV, Black-Scholes delta, OI ${q?.openInterest?.toLocaleString() ?? "—"}. Click: open this side in the chain below`}
        className="whitespace-nowrap hover:opacity-70"
        style={body}
        onClick={() => onPick(strike, side)}
      >
        <span style={tone}>
          {active ? "▶" : ""}
          {side === "call" ? "CALL" : "PUT"}
        </span>{" "}
        {itm ? "ITM" : "OTM"}{" "}
        {!q ? (
          "not listed"
        ) : q.bid == null || q.ask == null ? (
          "no quote"
        ) : (
          <>
            <b>
              {fmtPriceStd(q.bid)} / {fmtPriceStd(q.ask)}
            </b>
            {q.ivPct != null && ` · IV ${q.ivPct.toFixed(1)}%`}
            {delta != null && ` · Δ ${signed(delta, 2)}`}
          </>
        )}
      </button>
    );
  };

  return (
    <div
      className={`flex flex-wrap items-center content-start gap-x-4 gap-y-0.5 shrink-0 mb-1 text-[11px] tabular-nums ${twoLines ? "min-h-[36px]" : ""}`}
    >
      <form
        className="flex items-center gap-1"
        onSubmit={(e) => {
          e.preventDefault();
          const k = parseStrike(draft);
          setBad(k == null);
          if (k != null) onPin(k);
        }}
      >
        <label className="flex items-center gap-1" style={sec}>
          FIND K
          <input
            aria-label="Find a strike on the vol surface"
            title="Type a strike and press Enter: it gets a column of its own in every expiry"
            inputMode="decimal"
            placeholder={spot > 0 ? fmtStrike(Math.round(spot)) : "strike"}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              setBad(false);
            }}
            className="w-14 bg-transparent outline-none border-b font-bold"
            style={inputStyle}
          />
        </label>
        {pinned != null && (
          <button
            type="button"
            aria-label="Remove the typed strike's column"
            className="hover:opacity-70"
            style={sec}
            onClick={() => {
              setDraft("");
              onPin(null);
            }}
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </form>
      {source !== undefined &&
        (pick && strike != null ? (
          <>
            <span className="flex items-center gap-1 whitespace-nowrap" style={sec}>
              {expiryLabel}
              <button
                type="button"
                aria-label="Next strike down"
                disabled={stepStrike(strikes, strike, -1) == null}
                className="hover:opacity-70 disabled:opacity-30"
                onClick={() => step(-1)}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <b style={ink}>K {fmtStrike(strike)}</b>
              <button
                type="button"
                aria-label="Next strike up"
                disabled={stepStrike(strikes, strike, 1) == null}
                className="hover:opacity-70 disabled:opacity-30"
                onClick={() => step(1)}
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
              {pinned != null &&
                pinned === pick.strike &&
                pinned !== strike &&
                strikes.length > 0 && <span style={warn}>{fmtStrike(pinned)} not listed ·</span>}
              {pct != null && `${signed(pct, 1)}%`}
              {pct != null && movePct != null && movePct > 0 && ` · ${signed(pct / movePct, 2)}σ`}
            </span>
            {quotes ? (
              <>
                {sideText("call", quotes.call)}
                {sideText("put", quotes.put)}
              </>
            ) : (
              <span style={sec}>loading quotes…</span>
            )}
          </>
        ) : (
          <span style={sec}>click a cell for its CALL and PUT quotes</span>
        ))}
    </div>
  );
}
