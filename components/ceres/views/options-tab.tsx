"use client";

import { AlertTriangle, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useOptionTerms, useOptions } from "../hooks/useStockData";
import { errorText } from "../lib/api";
import { bsDelta, bsGamma, bsTheta, bsVega, daysToExpiry } from "../lib/bs-greeks";
import { atmIvPct, atmIvSigma } from "../lib/options-units";
import { type ChainOrigin, asOfDate } from "../lib/saved-chain";
import { listedStrikes } from "../lib/surface-columns";
import type { ceresColors } from "../lib/theme-config";
import { SavedChainTag } from "./options/saved-chain-tag";
import { SviSurfaceHeatmap } from "./options/svi-surface-heatmap";
import { StrategyBuilder } from "./strategy-builder";

// ── Types ──────────────────────────────────────────────────────────────────────

type OptionRow = {
  contractSymbol: string;
  strike: number;
  lastPrice: number;
  bid: number;
  ask: number;
  volume: number;
  openInterest: number;
  impliedVolatility: number; // decimal e.g. 0.25
  inTheMoney: boolean;
  change: number;
  percentChange: number;
};

type Leg = {
  action: "BUY" | "SELL";
  kind: "CALL" | "PUT" | "SHARE";
  strike?: number;
  premium: number; // per-share premium (mid price)
  qty: number;
};

type Strategy = {
  id: string;
  name: string;
  outlook: "BULLISH" | "BEARISH" | "NEUTRAL" | "VOLATILE" | "INCOME";
  legs: Leg[];
  netCost: number; // positive = debit, negative = credit
  maxProfit: number | null; // null = unlimited
  maxLoss: number | null; // null = unlimited
  beLow?: number;
  beHigh?: number;
  notes: string;
};

type SubView = "chain" | "strategies" | "builder" | "greeks" | "surface";
type OutlookFilter = "ALL" | "BULLISH" | "BEARISH" | "NEUTRAL" | "VOLATILE" | "INCOME";

// ── Helpers ───────────────────────────────────────────────────────────────────

function mid(o: OptionRow): number {
  return o.bid > 0 && o.ask > 0 ? (o.bid + o.ask) / 2 : o.lastPrice || 0;
}

function nearest(opts: OptionRow[], targetStrike: number): OptionRow | undefined {
  return opts.reduce<OptionRow | undefined>(
    (best, o) =>
      !best || Math.abs(o.strike - targetStrike) < Math.abs(best.strike - targetStrike) ? o : best,
    undefined
  );
}

function atm(opts: OptionRow[], spot: number): OptionRow | undefined {
  return nearest(opts, spot);
}

function fmt2(v: number | null): string {
  if (v == null) return "N/A";
  return v.toFixed(2);
}

// ── Strategy Scanner ──────────────────────────────────────────────────────────

function buildStrategies(calls: OptionRow[], puts: OptionRow[], spot: number): Strategy[] {
  const strats: Strategy[] = [];

  const atmCall = atm(calls, spot);
  const atmPut = atm(puts, spot);
  if (!atmCall || !atmPut) return strats;

  // OTM ~5%, Far OTM ~10%
  const otmCall5 = nearest(
    calls.filter((c) => c.strike > spot),
    spot * 1.05
  );
  const otmPut5 = nearest(
    puts.filter((p) => p.strike < spot),
    spot * 0.95
  );
  const otmCall10 = nearest(
    calls.filter((c) => c.strike > spot * 1.07),
    spot * 1.1
  );
  const otmPut10 = nearest(
    puts.filter((p) => p.strike < spot * 0.93),
    spot * 0.9
  );

  // ── 1. Long Call ───────────────────────────────────────────────────────────
  (() => {
    const c = atmCall;
    const cost = c.ask;
    strats.push({
      id: "long-call",
      name: "Long Call",
      outlook: "BULLISH",
      legs: [{ action: "BUY", kind: "CALL", strike: c.strike, premium: mid(c), qty: 1 }],
      netCost: cost,
      maxProfit: null,
      maxLoss: cost,
      beLow: c.strike + cost,
      notes: "Unlimited upside if stock rallies, loss capped at premium paid",
    });
  })();

  // ── 2. Long Put ────────────────────────────────────────────────────────────
  (() => {
    const p = atmPut;
    const cost = p.ask;
    strats.push({
      id: "long-put",
      name: "Long Put",
      outlook: "BEARISH",
      legs: [{ action: "BUY", kind: "PUT", strike: p.strike, premium: mid(p), qty: 1 }],
      netCost: cost,
      maxProfit: p.strike - cost,
      maxLoss: cost,
      beLow: p.strike - cost,
      notes: "Profits as stock falls, max loss is premium paid",
    });
  })();

  // ── 3. Bull Call Spread ────────────────────────────────────────────────────
  if (otmCall5)
    (() => {
      const buy = atmCall;
      const sell = otmCall5;
      const debit = buy.ask - sell.bid;
      const width = sell.strike - buy.strike;
      strats.push({
        id: "bull-call-spread",
        name: "Bull Call Spread",
        outlook: "BULLISH",
        legs: [
          { action: "BUY", kind: "CALL", strike: buy.strike, premium: mid(buy), qty: 1 },
          { action: "SELL", kind: "CALL", strike: sell.strike, premium: mid(sell), qty: 1 },
        ],
        netCost: debit,
        maxProfit: width - debit,
        maxLoss: debit,
        beLow: buy.strike + debit,
        notes: `Capped gain at ${sell.strike.toFixed(2)}, lower cost than outright call`,
      });
    })();

  // ── 4. Bear Put Spread ─────────────────────────────────────────────────────
  if (otmPut5)
    (() => {
      const buy = atmPut;
      const sell = otmPut5;
      const debit = buy.ask - sell.bid;
      const width = buy.strike - sell.strike;
      strats.push({
        id: "bear-put-spread",
        name: "Bear Put Spread",
        outlook: "BEARISH",
        legs: [
          { action: "BUY", kind: "PUT", strike: buy.strike, premium: mid(buy), qty: 1 },
          { action: "SELL", kind: "PUT", strike: sell.strike, premium: mid(sell), qty: 1 },
        ],
        netCost: debit,
        maxProfit: width - debit,
        maxLoss: debit,
        beLow: buy.strike - debit,
        notes: `Profit maximised below ${sell.strike.toFixed(2)}`,
      });
    })();

  // ── 5. Long Straddle ───────────────────────────────────────────────────────
  (() => {
    const cost = atmCall.ask + atmPut.ask;
    const k = atmCall.strike;
    strats.push({
      id: "long-straddle",
      name: "Long Straddle",
      outlook: "VOLATILE",
      legs: [
        { action: "BUY", kind: "CALL", strike: atmCall.strike, premium: mid(atmCall), qty: 1 },
        { action: "BUY", kind: "PUT", strike: atmPut.strike, premium: mid(atmPut), qty: 1 },
      ],
      netCost: cost,
      maxProfit: null,
      maxLoss: cost,
      beLow: k - cost,
      beHigh: k + cost,
      notes: "Profits from large move either direction (earnings play)",
    });
  })();

  // ── 6. Long Strangle ───────────────────────────────────────────────────────
  if (otmCall5 && otmPut5)
    (() => {
      const cost = otmCall5.ask + otmPut5.ask;
      strats.push({
        id: "long-strangle",
        name: "Long Strangle",
        outlook: "VOLATILE",
        legs: [
          { action: "BUY", kind: "CALL", strike: otmCall5.strike, premium: mid(otmCall5), qty: 1 },
          { action: "BUY", kind: "PUT", strike: otmPut5.strike, premium: mid(otmPut5), qty: 1 },
        ],
        netCost: cost,
        maxProfit: null,
        maxLoss: cost,
        beLow: otmPut5.strike - cost,
        beHigh: otmCall5.strike + cost,
        notes: "Cheaper than straddle — needs a bigger move to be profitable",
      });
    })();

  // ── 7. Iron Condor ─────────────────────────────────────────────────────────
  if (otmCall5 && otmPut5 && otmCall10 && otmPut10)
    (() => {
      const credit = otmCall5.bid + otmPut5.bid - otmCall10.ask - otmPut10.ask;
      const callW = otmCall10.strike - otmCall5.strike;
      const putW = otmPut5.strike - otmPut10.strike;
      const risk = Math.max(callW, putW) - Math.max(0, credit);
      strats.push({
        id: "iron-condor",
        name: "Iron Condor",
        outlook: "NEUTRAL",
        legs: [
          { action: "SELL", kind: "CALL", strike: otmCall5.strike, premium: mid(otmCall5), qty: 1 },
          {
            action: "BUY",
            kind: "CALL",
            strike: otmCall10.strike,
            premium: mid(otmCall10),
            qty: 1,
          },
          { action: "SELL", kind: "PUT", strike: otmPut5.strike, premium: mid(otmPut5), qty: 1 },
          { action: "BUY", kind: "PUT", strike: otmPut10.strike, premium: mid(otmPut10), qty: 1 },
        ],
        netCost: -Math.max(0, credit),
        maxProfit: Math.max(0, credit),
        maxLoss: risk,
        beLow: otmPut5.strike - Math.max(0, credit),
        beHigh: otmCall5.strike + Math.max(0, credit),
        notes: `Profit zone: ${otmPut5.strike.toFixed(2)} – ${otmCall5.strike.toFixed(2)}`,
      });
    })();

  // ── 8. Short Straddle (income) ─────────────────────────────────────────────
  (() => {
    const credit = atmCall.bid + atmPut.bid;
    const k = atmCall.strike;
    strats.push({
      id: "short-straddle",
      name: "Short Straddle",
      outlook: "INCOME",
      legs: [
        { action: "SELL", kind: "CALL", strike: atmCall.strike, premium: mid(atmCall), qty: 1 },
        { action: "SELL", kind: "PUT", strike: atmPut.strike, premium: mid(atmPut), qty: 1 },
      ],
      netCost: -credit,
      maxProfit: credit,
      maxLoss: null,
      beLow: k - credit,
      beHigh: k + credit,
      notes: "⚠ Unlimited risk — collect premium if stock stays near ATM",
    });
  })();

  // ── 9. Covered Call ────────────────────────────────────────────────────────
  if (otmCall5)
    (() => {
      const income = otmCall5.bid;
      strats.push({
        id: "covered-call",
        name: "Covered Call",
        outlook: "INCOME",
        legs: [
          { action: "BUY", kind: "SHARE", premium: spot, qty: 100 },
          { action: "SELL", kind: "CALL", strike: otmCall5.strike, premium: mid(otmCall5), qty: 1 },
        ],
        netCost: spot - income,
        maxProfit: otmCall5.strike - spot + income,
        maxLoss: spot - income,
        beLow: spot - income,
        notes: `Reduced cost basis by $${income.toFixed(2)}, capped upside at ${otmCall5.strike.toFixed(2)}`,
      });
    })();

  // ── 10. Cash-Secured Put ───────────────────────────────────────────────────
  if (otmPut5)
    (() => {
      const income = otmPut5.bid;
      strats.push({
        id: "cash-secured-put",
        name: "Cash-Secured Put",
        outlook: "INCOME",
        legs: [
          { action: "SELL", kind: "PUT", strike: otmPut5.strike, premium: mid(otmPut5), qty: 1 },
        ],
        netCost: -income,
        maxProfit: income,
        maxLoss: otmPut5.strike - income,
        beLow: otmPut5.strike - income,
        notes: `Acquire stock at ${otmPut5.strike.toFixed(2)} if assigned, keep premium otherwise`,
      });
    })();

  return strats;
}

// ── Payoff calculation ─────────────────────────────────────────────────────────

function legPnl(leg: Leg, S: number, spot: number): number {
  const dir = leg.action === "BUY" ? 1 : -1;
  if (leg.kind === "SHARE") return dir * (S - spot) * (leg.qty / 100);
  if (leg.kind === "CALL") return dir * (Math.max(S - (leg.strike ?? S), 0) - leg.premium);
  if (leg.kind === "PUT") return dir * (Math.max((leg.strike ?? S) - S, 0) - leg.premium);
  return 0;
}

function buildPayoff(strat: Strategy, spot: number, nPoints = 100) {
  const lo = spot * 0.6;
  const hi = spot * 1.4;
  const step = (hi - lo) / nPoints;
  return Array.from({ length: nPoints + 1 }, (_, i) => {
    const S = lo + i * step;
    const pnl = strat.legs.reduce((sum, l) => sum + legPnl(l, S, spot), 0);
    return { price: +S.toFixed(2), pnl: +pnl.toFixed(4), label: `$${S.toFixed(0)}` };
  });
}

// ── Black-Scholes Greeks ───────────────────────────────────────────────────────

/** σ for the Greeks when the chain has no ATM IV. */
const FALLBACK_SIGMA = 0.3;

/** `sigma` is a fraction (0.28 = 28%) — the chain's `ivCurrent` unit. */
function buildGreeks(strat: Strategy, spot: number, T: number, sigma: number, r: number) {
  const sig = Math.max(0.01, sigma);
  const nPts = 60;
  const lo = spot * 0.7;
  const hi = spot * 1.3;
  const step = (hi - lo) / nPts;

  return Array.from({ length: nPts + 1 }, (_, i) => {
    const S = lo + i * step;
    let delta = 0;
    let gamma = 0;
    let theta = 0;
    let vega = 0;
    for (const leg of strat.legs) {
      if (leg.kind === "SHARE") {
        delta += (leg.action === "BUY" ? 1 : -1) * (leg.qty / 100);
        continue;
      }
      if (!leg.strike) continue;
      const type = leg.kind.toLowerCase() as "call" | "put";
      const dir = leg.action === "BUY" ? 1 : -1;
      const legSig = sig;
      delta += dir * bsDelta(S, leg.strike, T, r, legSig, type);
      gamma += dir * bsGamma(S, leg.strike, T, r, legSig);
      theta += dir * bsTheta(S, leg.strike, T, r, legSig, type);
      vega += dir * bsVega(S, leg.strike, T, r, legSig);
    }
    return {
      price: +S.toFixed(2),
      label: `$${S.toFixed(0)}`,
      delta: +delta.toFixed(4),
      gamma: +gamma.toFixed(6),
      theta: +theta.toFixed(4),
      vega: +vega.toFixed(4),
    };
  });
}

// ── Small sub-components ───────────────────────────────────────────────────────

function OutlookBadge({ v }: { v: Strategy["outlook"] }) {
  const colors: Record<string, string> = {
    BULLISH: "#16a34a",
    BEARISH: "#dc2626",
    NEUTRAL: "#9ca3af",
    VOLATILE: "#f59e0b",
    INCOME: "#6366f1",
  };
  return (
    <span
      className="text-[9px] font-bold px-1 py-0.5 border"
      style={{ color: colors[v], borderColor: colors[v] }}
    >
      {v}
    </span>
  );
}

function StatCard({
  label,
  value,
  sub,
  col,
  colors,
}: {
  label: string;
  value: string;
  sub?: string;
  col?: string;
  colors: typeof ceresColors.dark;
}) {
  return (
    <div
      className="flex-1 p-2 border text-center min-w-[90px]"
      style={{ borderColor: colors.border }}
    >
      <div className="text-[9px] tracking-wider mb-0.5" style={{ color: colors.textSecondary }}>
        {label}
      </div>
      <div className="text-sm font-bold font-mono" style={{ color: col ?? colors.text }}>
        {value}
      </div>
      {sub && (
        <div className="text-[9px] mt-0.5" style={{ color: colors.textSecondary }}>
          {sub}
        </div>
      )}
    </div>
  );
}

// ── Chain sub-view ─────────────────────────────────────────────────────────────

/** A strike to open in the CHAIN (OPT: a click on the vol-surface heatmap). `nonce` makes the
 *  same strike scroll again when clicked again. */
export interface ChainFocus {
  expiry: string;
  strike: number;
  /** The side picked at that strike — its bid / ask are marked. */
  side: "call" | "put";
  nonce: number;
}

function ChainView({
  calls,
  puts,
  spot,
  colors,
  focus,
}: {
  calls: OptionRow[];
  puts: OptionRow[];
  spot: number;
  colors: typeof ceresColors.dark;
  /** Only when it is this chain's expiry. */
  focus?: ChainFocus | null;
}) {
  const all = Array.from(new Set([...calls, ...puts].map((o) => o.strike))).sort((a, b) => a - b);
  // The listed strike nearest the one asked for (a surface column is a % of spot, not a strike).
  const focusStrike =
    focus && all.length
      ? all.reduce((best, k) =>
          Math.abs(k - focus.strike) < Math.abs(best - focus.strike) ? k : best
        )
      : null;
  // Strikes within ±18% of spot — widened to reach a focused strike beyond that (the surface
  // runs to ±40%), with a few strikes past it for context.
  const lo = Math.min(
    spot * 0.82,
    focusStrike != null ? focusStrike * 0.97 : Number.POSITIVE_INFINITY
  );
  const hi = Math.max(spot * 1.18, focusStrike != null ? focusStrike * 1.03 : 0);
  const filtered = all.filter((s) => s >= lo && s <= hi);

  const focusRow = useRef<HTMLTableRowElement | null>(null);
  const scrolledNonce = useRef<number | null>(null);
  useEffect(() => {
    if (!focus || focusStrike == null || scrolledNonce.current === focus.nonce) return;
    const el = focusRow.current;
    if (!el) return;
    scrolledNonce.current = focus.nonce;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focus, focusStrike]);

  const callMap = new Map(calls.map((c) => [c.strike, c]));
  const putMap = new Map(puts.map((p) => [p.strike, p]));

  // Outside US hours Yahoo zeroes bid / ask and leaves placeholder IVs (calls 0%, puts a fixed
  // value) — drawn as numbers they read as a real 0.00 market. A side with no two-sided quote
  // shows "—" for its bid, ask and IV; OI (the last session's count) stays.
  const quoted = (o?: OptionRow) => !!o && o.bid > 0 && o.ask > 0;
  const anyQuoted = filtered.some((k) => quoted(callMap.get(k)) || quoted(putMap.get(k)));

  const th = "text-[9px] font-bold tracking-wider py-1 px-2";
  const td = "text-[11px] font-mono tabular-nums py-0.5 px-2";
  // ITM half of a row: a faint shade, not green / red text (green reads as "up" in a price).
  const ITM_BG = "rgba(255,255,255,0.045)";
  const strikeRule = `1px solid ${colors.border}`;

  /** OI · IV · BID · ASK for calls, mirrored for puts: bid / ask sit beside the strike. */
  const sideCells = (o: OptionRow | undefined, side: "call" | "put", hotStyle?: object) => {
    const q = quoted(o);
    const bg = o?.inTheMoney ? ITM_BG : undefined;
    const dash = <span style={{ color: colors.textDimmed }}>—</span>;
    const bid = (
      <td
        key="bid"
        className={`${td} text-right`}
        style={{ color: colors.text, backgroundColor: bg, ...hotStyle }}
      >
        {q && o ? fmt2(o.bid) : dash}
      </td>
    );
    const ask = (
      <td
        key="ask"
        className={`${td} text-left`}
        style={{ color: colors.text, backgroundColor: bg, ...hotStyle }}
      >
        {q && o ? fmt2(o.ask) : dash}
      </td>
    );
    const iv = (
      <td
        key="iv"
        className={`${td} ${side === "call" ? "text-right" : "text-left"}`}
        style={{ color: colors.textSecondary, backgroundColor: bg }}
      >
        {q && o ? `${(o.impliedVolatility * 100).toFixed(1)}%` : dash}
      </td>
    );
    const oi = (
      <td
        key="oi"
        className={`${td} ${side === "call" ? "text-right" : "text-left"}`}
        style={{ color: colors.textSecondary, backgroundColor: bg }}
      >
        {o ? (o.openInterest ?? 0).toLocaleString() : dash}
      </td>
    );
    return side === "call" ? [oi, iv, bid, ask] : [bid, ask, iv, oi];
  };

  return (
    <div className="overflow-x-auto">
      {!anyQuoted && filtered.length > 0 && (
        <div className="text-[10px] font-mono mb-1" style={{ color: colors.accent }}>
          NO QUOTES — the US market is shut (Yahoo shows no bid / ask then); OI is the last
          session's.
        </div>
      )}
      <table className="mx-auto text-xs border-collapse" style={{ width: "min(100%, 760px)" }}>
        <thead>
          <tr style={{ color: colors.textSecondary }}>
            <th colSpan={4} className={`${th} text-center`} style={{ color: colors.text }}>
              CALLS
            </th>
            <th className={th} style={{ borderLeft: strikeRule, borderRight: strikeRule }} />
            <th colSpan={4} className={`${th} text-center`} style={{ color: colors.text }}>
              PUTS
            </th>
          </tr>
          <tr style={{ color: colors.textSecondary, borderBottom: `1px solid ${colors.border}` }}>
            <th className={`${th} text-right`}>OI</th>
            <th className={`${th} text-right`}>IV</th>
            <th className={`${th} text-right`}>BID</th>
            <th className={`${th} text-left`}>ASK</th>
            <th
              className={`${th} text-center`}
              style={{ color: colors.accent, borderLeft: strikeRule, borderRight: strikeRule }}
            >
              STRIKE
            </th>
            <th className={`${th} text-right`}>BID</th>
            <th className={`${th} text-left`}>ASK</th>
            <th className={`${th} text-left`}>IV</th>
            <th className={`${th} text-left`}>OI</th>
          </tr>
        </thead>
        <tbody>
          {filtered.map((strike) => {
            const c = callMap.get(strike);
            const p = putMap.get(strike);
            const isATM = Math.abs(strike - spot) / spot < 0.015;
            const isFocus = strike === focusStrike;
            const rowBg = isFocus
              ? `${colors.accent}33`
              : isATM
                ? `${colors.accent}1a`
                : "transparent";
            // The focused side's bid / ask: what the surface cell was fitted to.
            const hot = (side: "call" | "put") =>
              isFocus && focus?.side === side
                ? { fontWeight: 700, backgroundColor: `${colors.accent}55`, color: "#fff" }
                : undefined;

            return (
              <tr
                key={strike}
                ref={isFocus ? focusRow : undefined}
                aria-current={isFocus ? "true" : undefined}
                style={{
                  backgroundColor: rowBg,
                  borderBottom: `1px solid ${colors.border}`,
                  outline: isFocus ? `1px solid ${colors.accent}` : undefined,
                  outlineOffset: -1,
                }}
              >
                {sideCells(c, "call", hot("call"))}
                <td
                  className={`${td} text-center font-bold`}
                  style={{
                    borderLeft: strikeRule,
                    borderRight: strikeRule,
                    color: isATM || isFocus ? colors.accent : colors.text,
                  }}
                >
                  {isFocus ? `◆ ${strike}` : isATM ? `▶ ${strike}` : strike}
                </td>
                {sideCells(p, "put", hot("put"))}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="text-[9px] mt-2 text-center" style={{ color: colors.textSecondary }}>
        ▶ = ATM (near spot ${spot.toFixed(2)}) · ◆ = the strike picked on the vol surface (the
        picked side's bid / ask marked) · shaded = in the money · — = no two-sided quote · ±18% of
        spot
      </p>
    </div>
  );
}

// ── Strategies sub-view ────────────────────────────────────────────────────────

function StrategiesView({
  strategies,
  spot,
  expiry,
  ivCurrent,
  rate,
  now,
  colors,
}: {
  strategies: Strategy[];
  spot: number;
  expiry: string;
  /** The short rate, continuous (`useOptionTerms`). */
  rate: number;
  /** The moment of a saved chain; undefined = now. */
  now?: Date;
  /** The chain's ATM IV, a fraction (0.28 = 28%); 0 = none. */
  ivCurrent: number;
  colors: typeof ceresColors.dark;
}) {
  const [filter, setFilter] = useState<OutlookFilter>("ALL");
  const [selected, setSelected] = useState<string>(strategies[0]?.id ?? "");
  const [greekMode, setGreekMode] = useState<"delta" | "gamma" | "theta" | "vega">("delta");

  const T = daysToExpiry(expiry, now) / 365;
  const visible = filter === "ALL" ? strategies : strategies.filter((s) => s.outlook === filter);
  const strat = strategies.find((s) => s.id === selected) ?? visible[0];

  const payoff = useMemo(() => (strat ? buildPayoff(strat, spot) : []), [strat, spot]);
  const sigma = atmIvSigma(ivCurrent, FALLBACK_SIGMA);
  const greeks = useMemo(
    () => (strat ? buildGreeks(strat, spot, T, sigma, rate) : []),
    [strat, spot, T, sigma, rate]
  );

  const outlooks: OutlookFilter[] = ["ALL", "BULLISH", "BEARISH", "NEUTRAL", "VOLATILE", "INCOME"];
  const panel = { backgroundColor: colors.surface, borderColor: colors.border };
  const sec = { color: colors.textSecondary };

  if (!strat)
    return (
      <div className="py-12 text-center text-xs" style={sec}>
        No options data to build strategies
      </div>
    );

  const maxY = Math.max(...payoff.map((d) => Math.abs(d.pnl)));
  const domainY: [number, number] = [-maxY * 1.1, maxY * 1.1];

  return (
    <div className="space-y-3">
      {/* Outlook filter */}
      <div className="flex gap-1 flex-wrap">
        {outlooks.map((o) => (
          <button
            aria-pressed={filter === o}
            key={o}
            type="button"
            onClick={() => setFilter(o)}
            className="px-2 py-0.5 text-[10px] font-bold border"
            style={{
              borderColor: filter === o ? colors.accent : colors.border,
              backgroundColor: filter === o ? colors.accent : "transparent",
              color: filter === o ? "#000" : colors.text,
            }}
          >
            {o}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
        {/* Strategy list */}
        <div className="space-y-2 lg:col-span-1 max-h-[520px] overflow-y-auto pr-1">
          {visible.map((s) => (
            <button
              aria-pressed={selected === s.id}
              key={s.id}
              type="button"
              onClick={() => setSelected(s.id)}
              className="w-full text-left p-3 border hover:opacity-80 transition-opacity"
              style={{
                borderColor: selected === s.id ? colors.accent : colors.border,
                backgroundColor: selected === s.id ? `${colors.accent}18` : colors.surface,
              }}
            >
              <div className="flex items-center justify-between mb-1">
                <span
                  className="text-xs font-bold"
                  style={{ color: selected === s.id ? colors.accent : colors.text }}
                >
                  {s.name}
                </span>
                <OutlookBadge v={s.outlook} />
              </div>
              <div className="flex gap-3 text-[10px]" style={sec}>
                <span>
                  Cost:{" "}
                  <span
                    className="font-mono"
                    style={{ color: s.netCost > 0 ? colors.negative : colors.positive }}
                  >
                    {s.netCost > 0
                      ? `Dr $${s.netCost.toFixed(2)}`
                      : `Cr $${Math.abs(s.netCost).toFixed(2)}`}
                  </span>
                </span>
                <span>
                  Max P:{" "}
                  <span className="font-mono" style={{ color: colors.positive }}>
                    {s.maxProfit == null ? "∞" : `$${s.maxProfit.toFixed(2)}`}
                  </span>
                </span>
              </div>
            </button>
          ))}
        </div>

        {/* Right panel: payoff + Greeks */}
        <div className="lg:col-span-2 space-y-3">
          {/* Strategy detail */}
          <div className="p-3 border" style={panel}>
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-bold tracking-wider" style={{ color: colors.accent }}>
                {strat.name.toUpperCase()}
              </span>
              <OutlookBadge v={strat.outlook} />
            </div>
            {/* Legs */}
            <table className="w-full mb-2 text-[10px]">
              <thead>
                <tr style={{ color: colors.textSecondary }}>
                  <th className="text-left font-normal pb-1">Action</th>
                  <th className="text-left font-normal pb-1">Type</th>
                  <th className="text-right font-normal pb-1">Strike</th>
                  <th className="text-right font-normal pb-1">Premium</th>
                  <th className="text-right font-normal pb-1">Qty</th>
                </tr>
              </thead>
              <tbody>
                {strat.legs.map((l, i) => (
                  <tr
                    key={`${l.action}-${l.kind}-${l.strike}-${i}`}
                    style={{ borderTop: `1px solid ${colors.border}` }}
                  >
                    <td
                      className="py-0.5 font-bold"
                      style={{ color: l.action === "BUY" ? colors.positive : colors.negative }}
                    >
                      {l.action}
                    </td>
                    <td className="py-0.5 font-mono">{l.kind}</td>
                    <td className="py-0.5 font-mono text-right">{l.strike ?? "—"}</td>
                    <td className="py-0.5 font-mono text-right">${l.premium.toFixed(2)}</td>
                    <td className="py-0.5 text-right">{l.qty}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {/* P&L stats */}
            <div className="grid grid-cols-4 gap-2 text-[10px]">
              {[
                {
                  label: "Net Cost",
                  value:
                    strat.netCost > 0
                      ? `Debit $${strat.netCost.toFixed(2)}`
                      : `Credit $${Math.abs(strat.netCost).toFixed(2)}`,
                  col: strat.netCost > 0 ? colors.negative : colors.positive,
                },
                {
                  label: "Max Profit",
                  value: strat.maxProfit == null ? "Unlimited" : `$${strat.maxProfit.toFixed(2)}`,
                  col: colors.positive,
                },
                {
                  label: "Max Loss",
                  value: strat.maxLoss == null ? "Unlimited" : `$${strat.maxLoss.toFixed(2)}`,
                  col: colors.negative,
                },
                {
                  label: "Breakeven",
                  value:
                    strat.beLow != null
                      ? strat.beHigh != null
                        ? `${strat.beLow.toFixed(1)} / ${strat.beHigh.toFixed(1)}`
                        : `$${strat.beLow.toFixed(2)}`
                      : "N/A",
                  col: colors.text,
                },
              ].map(({ label, value, col }) => (
                <div
                  key={label}
                  className="p-1.5 border text-center"
                  style={{ borderColor: colors.border }}
                >
                  <div style={sec} className="text-[8px] tracking-wider mb-0.5">
                    {label}
                  </div>
                  <div className="font-bold font-mono" style={{ color: col, fontSize: 10 }}>
                    {value}
                  </div>
                </div>
              ))}
            </div>
            <p className="text-[9px] mt-2" style={sec}>
              {strat.notes}
            </p>
          </div>

          {/* Payoff diagram */}
          <div className="p-3 border" style={panel}>
            <h4
              className="text-[10px] font-bold tracking-widest mb-2"
              style={{ color: colors.accent }}
            >
              PAYOFF AT EXPIRATION — {expiry}
            </h4>
            <ResponsiveContainer width="100%" height={200}>
              <ComposedChart data={payoff} margin={{ top: 4, right: 8, left: 4, bottom: 4 }}>
                <CartesianGrid strokeDasharray="2 2" stroke={colors.border} />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 8, fill: colors.textSecondary }}
                  tickLine={false}
                  interval={Math.floor(payoff.length / 8)}
                />
                <YAxis
                  tick={{ fontSize: 8, fill: colors.textSecondary }}
                  tickLine={false}
                  axisLine={false}
                  width={44}
                  tickFormatter={(v: number) => `$${v.toFixed(1)}`}
                  domain={domainY}
                />
                <ReferenceLine y={0} stroke={colors.border} strokeWidth={1} />
                {spot && (
                  <ReferenceLine
                    x={`$${spot.toFixed(0)}`}
                    stroke={colors.accent}
                    strokeDasharray="3 2"
                    strokeWidth={1}
                    label={{ value: "Spot", fill: colors.accent, fontSize: 8 }}
                  />
                )}
                {strat.beLow != null && (
                  <ReferenceLine
                    x={`$${strat.beLow.toFixed(0)}`}
                    stroke={colors.textSecondary}
                    strokeDasharray="2 2"
                    strokeWidth={1}
                  />
                )}
                {strat.beHigh != null && (
                  <ReferenceLine
                    x={`$${strat.beHigh.toFixed(0)}`}
                    stroke={colors.textSecondary}
                    strokeDasharray="2 2"
                    strokeWidth={1}
                  />
                )}
                <Tooltip
                  contentStyle={{
                    backgroundColor: colors.surface,
                    borderColor: colors.border,
                    fontSize: 10,
                    fontFamily: "monospace",
                  }}
                  formatter={(v: number) => [`$${v.toFixed(3)}`, "P&L"]}
                />
                <Area
                  type="monotone"
                  dataKey="pnl"
                  stroke="none"
                  fill={colors.positive}
                  fillOpacity={0.25}
                  isAnimationActive={false}
                  // Only fill above zero
                  baseValue={0}
                />
                <Line
                  type="monotone"
                  dataKey="pnl"
                  stroke={colors.accent}
                  strokeWidth={2}
                  dot={false}
                  isAnimationActive={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>

          {/* Greeks */}
          <div className="p-3 border" style={panel}>
            <div className="flex items-center gap-2 mb-2">
              <h4
                className="text-[10px] font-bold tracking-widest"
                style={{ color: colors.accent }}
              >
                GREEKS vs STOCK PRICE
              </h4>
              <div className="flex gap-1 ml-auto">
                {(["delta", "gamma", "theta", "vega"] as const).map((g) => (
                  <button
                    aria-pressed={greekMode === g}
                    key={g}
                    type="button"
                    onClick={() => setGreekMode(g)}
                    className="px-2 py-0.5 text-[10px] border"
                    style={{
                      borderColor: greekMode === g ? colors.accent : colors.border,
                      backgroundColor: greekMode === g ? colors.accent : "transparent",
                      color: greekMode === g ? "#000" : colors.text,
                    }}
                  >
                    {g.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
            <p className="text-[9px] mb-2" style={sec}>
              {greekMode === "delta" &&
                "Δ — Rate of change of option price per $1 move in underlying"}
              {greekMode === "gamma" && "Γ — Rate of change of delta per $1 move in underlying"}
              {greekMode === "theta" && "Θ — Daily time decay (negative = value lost per day)"}
              {greekMode === "vega" && "ν — Value change per 1% increase in implied volatility"}
            </p>
            <ResponsiveContainer width="100%" height={160}>
              <LineChart data={greeks} margin={{ top: 4, right: 8, left: 4, bottom: 4 }}>
                <CartesianGrid strokeDasharray="2 2" stroke={colors.border} />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 8, fill: colors.textSecondary }}
                  tickLine={false}
                  interval={10}
                />
                <YAxis
                  tick={{ fontSize: 8, fill: colors.textSecondary }}
                  tickLine={false}
                  axisLine={false}
                  width={44}
                  tickFormatter={(v: number) => v.toFixed(3)}
                />
                <ReferenceLine y={0} stroke={colors.border} />
                {spot && (
                  <ReferenceLine
                    x={`$${spot.toFixed(0)}`}
                    stroke={colors.accent}
                    strokeDasharray="3 2"
                    strokeWidth={1}
                  />
                )}
                <Tooltip
                  contentStyle={{
                    backgroundColor: colors.surface,
                    borderColor: colors.border,
                    fontSize: 10,
                    fontFamily: "monospace",
                  }}
                  formatter={(v: number) => [v.toFixed(5), greekMode.toUpperCase()]}
                />
                <Line
                  type="monotone"
                  dataKey={greekMode}
                  stroke={colors.accent}
                  strokeWidth={1.5}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
    </div>
  );
}

// ── Greeks standalone sub-view component ──────────────────────────────────────
// (Must be a proper component so hooks are legal)

function GreeksView({
  strategies,
  spot,
  expiry,
  ivCurrent,
  rate,
  now,
  colors,
}: {
  strategies: Strategy[];
  spot: number;
  expiry: string;
  /** The short rate, continuous (`useOptionTerms`). */
  rate: number;
  /** The moment of a saved chain; undefined = now. */
  now?: Date;
  /** The chain's ATM IV, a fraction (0.28 = 28%); 0 = none. */
  ivCurrent: number;
  colors: typeof ceresColors.dark;
}) {
  const [gs, setGs] = useState(strategies[0]?.id ?? "");
  const [gm, setGm] = useState<"delta" | "gamma" | "theta" | "vega">("delta");

  const T = daysToExpiry(expiry, now) / 365;
  const strat = strategies.find((s) => s.id === gs) ?? strategies[0];
  const gData = strat
    ? buildGreeks(strat, spot, T, atmIvSigma(ivCurrent, FALLBACK_SIGMA), rate)
    : [];

  const panel = { backgroundColor: colors.surface, borderColor: colors.border };
  const sec = { color: colors.textSecondary };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2 items-center">
        <span className="text-[9px]" style={sec}>
          Strategy:
        </span>
        <select
          value={gs}
          onChange={(e) => setGs(e.target.value)}
          className="text-[10px] border px-2 py-0.5 font-mono"
          style={{
            borderColor: colors.border,
            backgroundColor: colors.surface,
            color: colors.text,
          }}
        >
          {strategies.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        <span className="text-[9px] ml-2" style={sec}>
          Greek:
        </span>
        <div className="flex gap-1">
          {(["delta", "gamma", "theta", "vega"] as const).map((g) => (
            <button
              aria-pressed={gm === g}
              key={g}
              type="button"
              onClick={() => setGm(g)}
              className="px-2 py-0.5 text-[10px] border"
              style={{
                borderColor: gm === g ? colors.accent : colors.border,
                backgroundColor: gm === g ? colors.accent : "transparent",
                color: gm === g ? "#000" : colors.text,
              }}
            >
              {g.toUpperCase()}
            </button>
          ))}
        </div>
      </div>
      <div className="p-4 border" style={panel}>
        <p className="text-[9px] mb-2" style={sec}>
          {gm === "delta" && "Δ — rate of change of strategy value per $1 in underlying"}
          {gm === "gamma" && "Γ — convexity (how fast delta changes); high gamma = big swings"}
          {gm === "theta" && "Θ — daily time decay; negative = losing value each day"}
          {gm === "vega" && "ν — sensitivity to 1% change in implied volatility"}
        </p>
        <ResponsiveContainer width="100%" height={240}>
          <LineChart data={gData} margin={{ top: 4, right: 8, left: 4, bottom: 4 }}>
            <CartesianGrid strokeDasharray="2 2" stroke={colors.border} />
            <XAxis
              dataKey="label"
              tick={{ fontSize: 8, fill: colors.textSecondary }}
              tickLine={false}
              interval={10}
            />
            <YAxis
              tick={{ fontSize: 8, fill: colors.textSecondary }}
              tickLine={false}
              axisLine={false}
              width={48}
              tickFormatter={(v: number) => v.toFixed(4)}
            />
            <ReferenceLine y={0} stroke={colors.border} />
            <ReferenceLine
              x={`$${spot.toFixed(0)}`}
              stroke={colors.accent}
              strokeDasharray="3 2"
              strokeWidth={1}
            />
            <Tooltip
              contentStyle={{
                backgroundColor: colors.surface,
                borderColor: colors.border,
                fontSize: 10,
                fontFamily: "monospace",
              }}
              formatter={(v: number) => [v.toFixed(5), gm.toUpperCase()]}
            />
            <Line
              type="monotone"
              dataKey={gm}
              stroke={colors.accent}
              strokeWidth={2}
              dot={false}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      {strat && (
        <div className="p-3 border" style={panel}>
          <div
            className="text-[10px] font-bold tracking-wider mb-2"
            style={{ color: colors.accent }}
          >
            STRATEGY: {strat.name.toUpperCase()}
          </div>
          <div className="flex gap-3 flex-wrap text-[10px]">
            {strat.legs.map((l, i) => (
              <span
                key={`${l.action}-${l.kind}-${l.strike}-${i}`}
                style={{ color: l.action === "BUY" ? colors.positive : colors.negative }}
              >
                {l.action} {l.qty}× {l.kind}
                {l.strike ? ` @${l.strike}` : ""}
              </span>
            ))}
          </div>
          <p className="text-[9px] mt-1" style={sec}>
            T = {daysToExpiry(expiry, now).toFixed(0)} days · IV ={" "}
            {atmIvPct(ivCurrent)?.toFixed(1) ?? `— (${FALLBACK_SIGMA * 100} assumed)`}% · r = 5%
          </p>
        </div>
      )}
    </div>
  );
}

// ── Main OptionsTab component ──────────────────────────────────────────────────

export function OptionsTab({
  symbol,
  colors,
  expiry: expiryProp,
  onExpiryChange,
  allExpiries = false,
  refetchMs = false,
  hideSurface = false,
  focus = null,
  saved,
}: {
  symbol: string;
  colors: typeof ceresColors.dark;
  /** Controlled expiry (OPT keeps it in step with the IV smile); omitted = own state. */
  expiry?: string;
  onExpiryChange?: (expiry: string) => void;
  /** Show every expiry pill instead of the first 12 (OPT has the width). */
  allExpiries?: boolean;
  /** Re-read the chain on this interval (OPT, US session only). */
  refetchMs?: number | false;
  /** Drop the VOL SURFACE tab — OPT shows the same heatmap in its IV SMILE panel. */
  hideSurface?: boolean;
  /** Open the CHAIN at this strike (OPT: a vol-surface cell clicked). */
  focus?: ChainFocus | null;
  /** Which chain (lib/saved-chain.ts); default: the last saved session when there are no quotes. */
  saved?: string;
}) {
  const [ownExpiry, setOwnExpiry] = useState<string | undefined>(undefined);
  const selectedExpiry = expiryProp ?? ownExpiry;
  const setSelectedExpiry = (value: string) => {
    setOwnExpiry(value);
    onExpiryChange?.(value);
  };
  const [subView, setSubView] = useState<SubView>("chain");
  // A surface cell picked: show the chain, whatever tab was open.
  // biome-ignore lint/correctness/useExhaustiveDependencies: each new nonce is one request
  useEffect(() => {
    if (focus) setSubView("chain");
  }, [focus?.nonce]);

  const query = useOptions(symbol, selectedExpiry, refetchMs, saved);
  const data = query.data as
    | (Partial<ChainOrigin> & {
        spot: number;
        expiry: string;
        expirations: string[];
        calls: OptionRow[];
        puts: OptionRow[];
        ivCurrent: number;
        pcRatio: number;
        callOI: number;
        putOI: number;
        callVolume: number;
        putVolume: number;
        error?: string;
      })
    | undefined;
  const priced = subView === "strategies" || subView === "builder" || subView === "greeks";
  const terms = useOptionTerms(symbol, priced, saved);
  const rate = terms.data?.rate.continuous;
  const asOf = data?.asOf;
  const now = useMemo(() => asOfDate(asOf), [asOf]);

  // Set expiry once data arrives
  useEffect(() => {
    if (data?.expiry && !selectedExpiry) setOwnExpiry(data.expiry);
  }, [data?.expiry, selectedExpiry]);

  const strategies = useMemo(
    () => (data ? buildStrategies(data.calls, data.puts, data.spot) : []),
    [data]
  );

  const sec = { color: colors.textSecondary };

  if (query.isLoading)
    return (
      <div className="flex items-center justify-center py-24">
        <RefreshCw className="h-5 w-5 animate-spin mr-3" style={{ color: colors.accent }} />
        <span className="text-sm" style={sec}>
          Loading options data for {symbol}…
        </span>
      </div>
    );

  if (query.isError || data?.error)
    return (
      <div className="py-12 text-center space-y-2">
        <AlertTriangle className="h-8 w-8 mx-auto" style={{ color: colors.negative }} />
        <p className="text-sm" style={{ color: colors.negative }}>
          Options data unavailable for {symbol}
        </p>
        <p className="text-xs" style={sec}>
          {data?.error ?? "Options may not trade on this security"}
        </p>
      </div>
    );

  if (!data) return null;

  const subViews: { id: SubView; label: string }[] = [
    { id: "chain", label: "CHAIN" },
    { id: "strategies", label: "STRATEGIES" },
    { id: "builder", label: "BUILDER" },
    { id: "greeks", label: "GREEKS" },
    ...(hideSurface ? [] : [{ id: "surface" as const, label: "VOL SURFACE" }]),
  ];

  return (
    <div className="space-y-3">
      <SavedChainTag origin={data} className="block text-[10px]" />
      {/* Summary stats */}
      <div className="flex flex-wrap gap-2">
        <StatCard label="SPOT" value={`$${data.spot.toFixed(2)}`} colors={colors} />
        <StatCard
          label="ATM IV"
          value={(() => {
            const pct = atmIvPct(data.ivCurrent);
            return pct == null ? "—" : `${pct.toFixed(1)}%`;
          })()}
          colors={colors}
        />
        <StatCard
          label="P/C RATIO"
          value={data.pcRatio.toFixed(2)}
          sub={data.pcRatio > 1 ? "Put-heavy" : "Call-heavy"}
          col={data.pcRatio > 1 ? colors.negative : colors.positive}
          colors={colors}
        />
        <StatCard
          label="CALL OI"
          value={data.callOI.toLocaleString()}
          sub="open interest"
          col={colors.positive}
          colors={colors}
        />
        <StatCard
          label="PUT OI"
          value={data.putOI.toLocaleString()}
          sub="open interest"
          col={colors.negative}
          colors={colors}
        />
        <StatCard
          label="CALL VOL"
          value={(data.callVolume ?? 0).toLocaleString()}
          sub="volume today"
          colors={colors}
        />
        <StatCard
          label="PUT VOL"
          value={(data.putVolume ?? 0).toLocaleString()}
          sub="volume today"
          colors={colors}
        />
      </div>

      {/* Expiry pills */}
      <div className="flex items-center gap-1 flex-wrap">
        <span className="text-[9px] font-bold tracking-wider mr-1" style={sec}>
          EXPIRY:
        </span>
        {(allExpiries ? data.expirations : data.expirations.slice(0, 12)).map((exp) => (
          <button
            aria-pressed={selectedExpiry === exp}
            key={exp}
            type="button"
            onClick={() => setSelectedExpiry(exp)}
            className="px-2 py-0.5 text-[10px] border font-mono"
            style={{
              borderColor: selectedExpiry === exp ? colors.accent : colors.border,
              backgroundColor: selectedExpiry === exp ? `${colors.accent}20` : "transparent",
              color: selectedExpiry === exp ? colors.accent : colors.textSecondary,
            }}
          >
            {exp}
          </button>
        ))}
        {!allExpiries && data.expirations.length > 12 && (
          <span className="text-[9px]" style={sec}>
            +{data.expirations.length - 12} more
          </span>
        )}
      </div>

      {/* Sub-view tabs */}
      <div className="flex gap-1 border-b" style={{ borderColor: colors.border }}>
        {subViews.map(({ id, label }) => (
          <button
            aria-pressed={subView === id}
            key={id}
            type="button"
            onClick={() => setSubView(id)}
            className="px-3 py-1.5 text-[10px] font-bold border-b-2 -mb-px"
            style={{
              borderColor: subView === id ? colors.accent : "transparent",
              color: subView === id ? colors.accent : colors.textSecondary,
            }}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Sub-view content */}
      {subView === "chain" && (
        <ChainView
          calls={data.calls}
          puts={data.puts}
          spot={data.spot}
          colors={colors}
          focus={focus && focus.expiry === data.expiry ? focus : null}
        />
      )}

      {priced && rate == null && (
        <div className="py-12 text-center text-xs" style={sec}>
          {terms.error ? errorText(terms.error) : "Loading the short rate…"}
        </div>
      )}

      {subView === "strategies" && rate != null && (
        <StrategiesView
          strategies={strategies}
          spot={data.spot}
          expiry={data.expiry}
          ivCurrent={data.ivCurrent}
          rate={rate}
          now={now}
          colors={colors}
        />
      )}

      {subView === "builder" && rate != null && (
        <StrategyBuilder
          symbol={symbol}
          chainData={{
            spot: data.spot,
            expiry: data.expiry,
            expirations: data.expirations,
            calls: data.calls,
            puts: data.puts,
            ivCurrent: data.ivCurrent,
          }}
          saved={saved}
          rate={rate}
          now={now}
          colors={colors}
        />
      )}

      {subView === "greeks" && rate != null && (
        <GreeksView
          strategies={strategies}
          spot={data.spot}
          expiry={data.expiry}
          ivCurrent={data.ivCurrent}
          rate={rate}
          now={now}
          colors={colors}
        />
      )}

      {subView === "surface" && !hideSurface && (
        <SviSurfaceHeatmap
          symbol={symbol}
          spot={data.spot}
          saved={saved}
          colors={colors}
          strikes={listedStrikes(
            [...data.calls, ...data.puts].map((o) => ({ expiry: data.expiry, strike: o.strike }))
          )}
        />
      )}
    </div>
  );
}
