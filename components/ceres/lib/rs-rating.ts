/**
 * RS Rating — pure helpers for the MKT left panel RS tab and CHECK's RS block.
 *
 * The numbers come from `/api/rs/*` (backend/rs_rating.py): percentiles 0–99 of every
 * ranked US stock, computed once per session. RS is momentum — context, never a
 * buy / sell call — so nothing here scores or combines it with anything else.
 */
import type { components } from "../../../lib/api-types.gen.ts";

export type RsRow = components["schemas"]["RsRow"];
export type RsListItem = components["schemas"]["RsListItem"];
export type RsListOut = components["schemas"]["RsListOut"];
export type RsSymbolOut = components["schemas"]["RsSymbolOut"];
export type RsIndustry = components["schemas"]["RsIndustry"];
export type RsStatusOut = components["schemas"]["RsStatusOut"];

export type RsSort = "rs" | "d3m" | "near_high" | "mom" | "fall";

export const RS_SORTS: { key: RsSort; label: string; title: string }[] = [
  { key: "rs", label: "RS", title: "RS percentile today, strongest first" },
  { key: "d3m", label: "Δ3M", title: "RS now minus RS 3 months ago — most improved first" },
  { key: "near_high", label: "HIGH", title: "closest to the 52-week high first" },
  { key: "mom", label: "12-1", title: "12-month return skipping the last month (percentile)" },
  {
    key: "fall",
    label: "FALL",
    title:
      "RS dropping fastest (RS now minus 3 months ago), only names whose price is falling too — " +
      "3-month return below 0 and below the 200-day average. RS is relative: a weak RS can still be a rising price",
  },
];

/** A move of at least this many percentile points counts as a trend. */
export const RS_TREND_STEP = 10;

export type RsTrend = "up" | "down" | "flat" | null;

/** RS now against RS `then` (3 months ago by default): up / down when it moved ≥ RS_TREND_STEP. */
export function rsTrend(now: number | null | undefined, then: number | null | undefined): RsTrend {
  if (now == null || then == null) return null;
  const d = now - then;
  if (d >= RS_TREND_STEP) return "up";
  if (d <= -RS_TREND_STEP) return "down";
  return "flat";
}

/** "97▲" — the percentile with the 3-month trend mark. */
export function rsCell(r: Pick<RsRow, "rs" | "rs_3m">): string {
  if (r.rs == null) return "—";
  const t = rsTrend(r.rs, r.rs_3m);
  return `${r.rs}${t === "up" ? "▲" : t === "down" ? "▼" : ""}`;
}

/** Money with a unit suffix — market cap and $ volume are sizes, not prices. */
export function fmtMoney(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const a = Math.abs(n);
  if (a >= 1e12) return `$${(n / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `$${(n / 1e9).toFixed(1)}B`;
  if (a >= 1e6) return `$${(n / 1e6).toFixed(0)}M`;
  if (a >= 1e3) return `$${(n / 1e3).toFixed(0)}K`;
  return `$${n.toFixed(0)}`;
}

function pctText(n: number | null | undefined): string {
  return n == null ? "—" : `${n > 0 ? "+" : ""}${n.toFixed(1)}%`;
}

/** "RS 97 · 1M 95 · 3M 71 · 6M 40" — today and the cuts back. */
export function rsPath(r: Pick<RsRow, "rs" | "rs_1m" | "rs_3m" | "rs_6m">): string {
  const v = (x: number | null | undefined) => (x == null ? "—" : String(x));
  return `RS ${v(r.rs)} · 1M ago ${v(r.rs_1m)} · 3M ago ${v(r.rs_3m)} · 6M ago ${v(r.rs_6m)}`;
}

/**
 * "3M −12.4% abs · −8.1% vs 200D" — the price on its own, not against SPY. null for a row
 * from a file computed before these fields existed (both absent).
 */
export function priceLine(r: { ret3m?: number | null; vs200?: number | null }): string | null {
  if (r.ret3m === undefined && r.vs200 === undefined) return null;
  return `3M ${pctText(r.ret3m)} abs · ${r.vs200 == null ? "— (under 200 sessions)" : pctText(r.vs200)} vs 200D`;
}

/** The row's tooltip: name, industry, RS path, 12-1, distance from high, the price alone, size. */
export function rsTooltip(r: RsListItem | (RsRow & { industry_rs?: number | null })): string {
  return [
    r.name ?? r.symbol,
    [r.sector, r.industry].filter(Boolean).join(" · ") +
      (r.industry_rs != null ? ` (industry RS ${r.industry_rs})` : ""),
    rsPath(r),
    `12-1 ${pctText(r.mom12_1)}${r.mom_pct != null ? ` (pct ${r.mom_pct})` : ""} · ${pctText(r.from_high)} from 52W high`,
    priceLine(r),
    `cap ${fmtMoney(r.mcap)} · $vol 50d ${fmtMoney(r.adv50)}${r.liquid ? "" : " · below the liquid line"}`,
  ]
    .filter((l) => l != null)
    .join("\n");
}

/**
 * The FALL list's note: what it left out, or why it cannot filter yet. null on other sorts.
 */
export function fallNote(
  d: Pick<RsListOut, "sort" | "price_fields" | "not_falling">
): string | null {
  if (d.sort !== "fall") return null;
  if (!d.price_fields)
    return "this session has no price fields yet — not filtered until the next run";
  const n = d.not_falling ?? 0;
  return n > 0
    ? `${n} with RS down but price not falling (3M ≥ 0 or above 200D) — left out`
    : "every name here is falling in price too";
}

/**
 * A FALL row kept only because its history is too short to tell (under 200 sessions):
 * "?" after the RS cell, and the line that says so in the tooltip. Nothing when the session
 * has no price fields at all — the note above the list says that once.
 */
export function fallMark(
  r: Pick<RsListItem, "falling">,
  priceFields: boolean | null | undefined
): { mark: string; title: string | null } {
  if (!priceFields || r.falling != null) return { mark: "", title: null };
  return { mark: "?", title: "? = under 200 sessions of history — kept, price trend not checked" };
}

/** "Dec 11" for a session date "2026-12-11". */
export function sessionLabel(session: string | null | undefined): string {
  if (!session) return "—";
  const [y, m, d] = session.split("-").map(Number);
  if (!y || !m || !d) return session;
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}
