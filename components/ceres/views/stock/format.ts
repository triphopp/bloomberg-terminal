/**
 * How the stock page writes its figures. Pure — `__tests__/format.test.ts`.
 *
 * Yahoo mixes two ways of sending a rate, and the page used to multiply both by 100:
 *   - a FRACTION (0.0559 = 5.59%): margins, ROE, payoutRatio, surprisePercent, growth → `pctOf`
 *   - a PERCENT already (0.71 = 0.71%): dividendYield, fiveYearAvgDividendYield,
 *     debtToEquity, regularMarketChangePercent → `pct`
 * NVDA read "Dividend Yield 71.00%" for 0.71 (2026-12-29).
 */

import { fmtPriceStd } from "../../lib/number-format.ts";

const SIGNS: Record<string, string> = {
  USD: "$",
  THB: "฿",
  EUR: "€",
  GBP: "£",
  JPY: "¥",
  HKD: "HK$",
  CNY: "CN¥",
  TWD: "NT$",
  KRW: "₩",
};

const ok = (n: number | null | undefined): n is number => n != null && Number.isFinite(n);

/** "$", "฿", or the code and a space; nothing when the currency is not known — never a guessed $. */
export function currencySign(currency: string | null | undefined): string {
  if (!currency) return "";
  return SIGNS[currency.toUpperCase()] ?? `${currency.toUpperCase()} `;
}

/** A company-size amount: "-$38.02B" (the sign before the currency), "฿1.03T". */
export function fmtBig(n: number | null | undefined, currency?: string | null): string {
  if (!ok(n)) return "—";
  const abs = Math.abs(n);
  const lead = `${n < 0 ? "-" : ""}${currencySign(currency)}`;
  if (abs >= 1e12) return `${lead}${(abs / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${lead}${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${lead}${(abs / 1e6).toFixed(2)}M`;
  return `${lead}${abs.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
}

/**
 * London quotes prices and dividends in pence ("GBp"), while Yahoo gives EPS, the yearly dividend
 * rate and company amounts in pounds. This is the currency of those.
 */
export const wholeUnit = (currency: string | null | undefined) => currency?.toUpperCase();

/** A price or a per-share figure (house rule: at least 2 decimals); "1,230.60p" in pence. */
export function fmtPerShare(n: number | null | undefined, currency?: string | null): string {
  if (!ok(n)) return "—";
  if (currency === "GBp") return `${n < 0 ? "-" : ""}${fmtPriceStd(Math.abs(n))}p`;
  return `${n < 0 ? "-" : ""}${currencySign(currency)}${fmtPriceStd(Math.abs(n))}`;
}

/** A value that is a percent already. */
export function pct(n: number | null | undefined, digits = 2, signed = false): string {
  if (!ok(n)) return "—";
  const text = n.toFixed(digits);
  // Too small to show has no direction: "0.0%", never "-0.0%" or "+0.0%".
  const shown = Number(text);
  return `${signed && shown > 0 ? "+" : ""}${shown === 0 ? text.replace("-", "") : text}%`;
}

/** A fraction shown as a percent. */
export function pctOf(n: number | null | undefined, digits = 2, signed = false): string {
  return ok(n) ? pct(n * 100, digits, signed) : "—";
}

export function times(n: number | null | undefined, digits = 2): string {
  return ok(n) ? `${n.toFixed(digits)}x` : "—";
}

/** "2026-10-31 00:00:00" → "2026-10-31"; anything that is no date stays as sent. */
export function day(value: string | null | undefined): string {
  if (!value) return "—";
  return /^\d{4}-\d{2}-\d{2}/.test(value) ? value.slice(0, 10) : value;
}

const PERIODS: Record<string, string> = {
  "0q": "This quarter",
  "+1q": "Next quarter",
  "0y": "This year",
  "+1y": "Next year",
  "+5y": "Next 5 years, a year",
  "-5y": "Past 5 years, a year",
  LTG: "Long term, a year",
};

export function estimatePeriod(period: string | null | undefined): string {
  return period ? (PERIODS[period] ?? day(period)) : "—";
}

// ── Insider transactions ─────────────────────────────────────────────────────

export type InsiderKind = "BUY" | "SELL" | "GRANT" | "GIFT" | "EXERCISE" | "OTHER";

/**
 * What an insider did, from Yahoo's sentence — its `transaction` field is empty. Only a purchase
 * is a BUY: shares given as pay or passed to a family trust cost the insider nothing, and used
 * to stand here as a green BUY of $0.
 */
export function insiderKind(text: string | null | undefined): InsiderKind {
  const t = (text ?? "").toLowerCase();
  if (/\bgift/.test(t)) return "GIFT";
  if (/award|grant/.test(t)) return "GRANT";
  if (/exercise|conversion|derivative/.test(t)) return "EXERCISE";
  if (/\bsale\b|\bsold\b/.test(t)) return "SELL";
  if (/purchase|\bbought\b/.test(t)) return "BUY";
  return "OTHER";
}

// ── A year of closes ─────────────────────────────────────────────────────────

export interface YearRisk {
  /** Standard deviation of daily log returns × √252, as a fraction. */
  volatility: number;
  /** Deepest fall from a high to a later low, as a negative fraction. */
  maxDrawdown: number;
  highDate: string;
  lowDate: string;
  sessions: number;
}

export function yearRisk(
  rows: ReadonlyArray<{ date: string; close: number | null | undefined }>
): YearRisk | null {
  const closes = rows.filter(
    (r): r is { date: string; close: number } => ok(r.close) && r.close > 0
  );
  if (closes.length < 60) return null;
  let sum = 0;
  let squares = 0;
  let peak = closes[0];
  const worst = { fall: 0, high: closes[0].date, low: closes[0].date };
  for (let i = 1; i < closes.length; i++) {
    const r = Math.log(closes[i].close / closes[i - 1].close);
    sum += r;
    squares += r * r;
    if (closes[i].close > peak.close) peak = closes[i];
    const fall = closes[i].close / peak.close - 1;
    if (fall < worst.fall) {
      worst.fall = fall;
      worst.high = peak.date;
      worst.low = closes[i].date;
    }
  }
  const n = closes.length - 1;
  const variance = (squares - (sum * sum) / n) / (n - 1);
  return {
    volatility: Math.sqrt(Math.max(0, variance) * 252),
    maxDrawdown: worst.fall,
    highDate: worst.high.slice(0, 10),
    lowDate: worst.low.slice(0, 10),
    sessions: closes.length,
  };
}
