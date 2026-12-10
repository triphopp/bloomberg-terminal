"use client";

/**
 * stock-view → one line under the price: the symbol's Polymarket perpetual, when it has one.
 *
 * Mark vs index, 24h change, funding (per hour and a year; "resting" when it sits on the
 * category's default rate — then it says nothing about who pays whom), open interest,
 * how many accounts are long vs short, and a 72h funding sparkline. Context for a
 * market that trades around the clock — never a signal or a trade.
 *
 * Hidden when the symbol has no perp. When the perp's index price is far from this
 * page's price the name matched another asset (crypto tickers collide on Yahoo), so
 * the numbers are withheld and the strip says so.
 */

import { perpMatchesPrice, usePerp } from "../../hooks/usePerps";
import { fmtPriceStd, numberFormat } from "../../lib/number-format";
import type { ceresColors } from "../../lib/theme-config";

const AMT = numberFormat(2, 2);
const QTY = numberFormat(0, 7);
const INT = numberFormat(0, 0);

function signed(n: number | null | undefined, digits = 2): string {
  if (n == null || !Number.isFinite(n)) return "—";
  return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
}

function timeOf(ms: number | null | undefined): string {
  if (!ms) return "";
  return new Date(ms).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" });
}

function Sparkline({ values, color, zero }: { values: number[]; color: string; zero: string }) {
  if (values.length < 2) return null;
  const w = 90;
  const h = 16;
  const lo = values.reduce((m, v) => (v < m ? v : m), 0);
  const hi = values.reduce((m, v) => (v > m ? v : m), 0);
  const span = hi - lo || 1;
  const y = (v: number) => h - ((v - lo) / span) * h;
  const pts = values.map(
    (v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${y(v).toFixed(1)}`
  );
  return (
    <svg
      width={w}
      height={h}
      aria-label="funding 72h"
      role="img"
      style={{ verticalAlign: "middle" }}
    >
      <line x1={0} x2={w} y1={y(0)} y2={y(0)} stroke={zero} strokeWidth={0.5} />
      <polyline points={pts.join(" ")} fill="none" stroke={color} strokeWidth={1} />
    </svg>
  );
}

export function PerpStrip({
  symbol,
  pagePrice,
  pageCurrency,
  colors,
}: {
  symbol: string;
  pagePrice: number | null | undefined;
  pageCurrency: string | null | undefined;
  colors: typeof ceresColors.dark;
}) {
  const { data } = usePerp(symbol);
  if (!data?.listed || !data.perp) return null;

  const q = data.quote;
  const dim = { color: colors.textSecondary };
  const label = { ...dim, letterSpacing: "0.08em" };
  const match = perpMatchesPrice(q?.index, pagePrice, pageCurrency);
  const head = (
    <span
      style={{ color: colors.accent }}
      title={`${data.source} ${data.perp.symbol} · ${data.perp.category} · up to ${data.perp.max_leverage ?? "?"}x · trades 24/7`}
    >
      {data.perp_symbol ?? `PERP ${data.perp.display_symbol}`}
    </span>
  );

  if (!q) {
    return (
      <div className="flex items-center gap-3 text-xs font-mono py-1.5 mb-2" style={dim}>
        {head}
        <span>no quote from {data.source} right now</span>
      </div>
    );
  }

  if (match === false) {
    return (
      <div className="flex items-center gap-3 text-xs font-mono py-1.5 mb-2" style={dim}>
        {head}
        <span>
          index {fmtPriceStd(q.index)} vs this page {fmtPriceStd(pagePrice)} — same name, probably
          another asset; not shown
        </span>
      </div>
    );
  }

  const rate = q.funding_rate;
  const payer =
    rate == null || q.funding_at_baseline
      ? null
      : rate > 0
        ? "longs pay"
        : rate < 0
          ? "shorts pay"
          : null;
  const history = (data.funding_history ?? [])
    .map((r) => r.rate)
    .filter((v): v is number => v != null);
  const longs = q.long_count ?? 0;
  const shorts = q.short_count ?? 0;
  const longShare = longs + shorts > 0 ? (longs / (longs + shorts)) * 100 : null;
  const dayChg = data.day?.change_pct;
  const dayColor = dayChg == null ? colors.text : dayChg >= 0 ? colors.positive : colors.negative;

  return (
    <div
      className="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs font-mono py-1.5 mb-2"
      style={{ color: colors.text }}
      aria-label="Polymarket perpetual"
    >
      {head}
      <span title="mark price in USD (pUSD); index = the price the venue tracks">
        <span style={label}>MARK </span>${fmtPriceStd(q.mark)}
        <span style={dim}>
          {" "}
          idx ${fmtPriceStd(q.index)} ({signed(q.basis_pct, 2)})
        </span>
      </span>
      <span>
        <span style={label}>24H </span>
        <span style={{ color: dayColor }}>{signed(dayChg, 2)}</span>
      </span>
      <span title={`per ${data.perp.funding_interval}; next ${timeOf(q.next_funding)}`}>
        <span style={label}>FUNDING </span>
        {rate == null ? "—" : `${(rate * 100).toFixed(5)}%/${data.perp.funding_interval}`}
        <span style={dim}> ≈ {signed(q.funding_apr_pct, 2)}/yr</span>
        {q.funding_at_baseline ? (
          <span style={dim} title="the category's default rate — says nothing about who pays whom">
            {" "}
            · resting rate
          </span>
        ) : payer ? (
          <span style={dim}> · {payer}</span>
        ) : null}
      </span>
      {history.length > 1 && (
        <span title="funding, last 72h">
          <Sparkline values={history} color={colors.accent} zero={colors.border} />
        </span>
      )}
      <span title="open interest, in units of the underlying and in USD at mark">
        <span style={label}>OI </span>
        {q.open_interest == null ? "—" : QTY.format(q.open_interest)}
        {q.open_interest_usd != null && (
          <span style={dim}> ≈ ${AMT.format(q.open_interest_usd)}</span>
        )}
      </span>
      <span title="accounts holding a long / a short position — a count of accounts, not of size">
        <span style={label}>ACCTS </span>L {INT.format(longs)} / S {INT.format(shorts)}
        {longShare != null && <span style={dim}> ({longShare.toFixed(0)}% long)</span>}
      </span>
      {data.day?.volume_usd != null && (
        <span title="traded value over the last 24h, from hourly bars">
          <span style={label}>VOL 24H </span>${AMT.format(data.day.volume_usd)}
        </span>
      )}
      <span style={dim}>
        {data.source} · {timeOf(q.as_of)}
      </span>
    </div>
  );
}
