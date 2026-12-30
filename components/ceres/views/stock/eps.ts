/**
 * Which earnings a per-share figure stands on. Pure — `__tests__/eps.test.ts`.
 *
 * What a company files is GAAP. What analysts expect, and what Yahoo keeps for each report, is the
 * company's own non-GAAP figure when it publishes one. Side by side without a name the two read as
 * growth: PANW 0.57 for the last 12 months, 4.93 expected (2026-12-29).
 */

import type { components } from "../../../../lib/api-types.gen.ts";
import type { Period } from "./statements.ts";

export type EpsSeries = components["schemas"]["EpsSeriesOut"];
export type EpsQuarter = components["schemas"]["EpsQuarter"];

export interface EpsNames {
  /** After the name of a figure the company filed: " (GAAP)", or nothing where that is not known. */
  filed: string;
  /** After the name of an expected or a street figure. */
  street: string;
  /** Twelve months of the street figure, when it is another one than GAAP. */
  year: number | null;
  /** One sentence on the two; null when there is nothing to tell apart. */
  why: string | null;
}

const NONE: EpsNames = { filed: "", street: "", year: null, why: null };

export function epsNames(series: EpsSeries | undefined): EpsNames {
  if (!series || series.gaap !== "SEC") return NONE;
  const { basis, compared, agreed } = series;
  if (basis === "unknown") return { ...NONE, filed: " (GAAP)" };
  const same = `the same as GAAP in ${agreed} of the last ${compared} quarters`;
  return basis === "GAAP"
    ? {
        filed: " (GAAP)",
        street: " (GAAP)",
        year: null,
        why: `Analysts count what the company files: ${same}.`,
      }
    : {
        filed: " (GAAP)",
        street: " (non-GAAP)",
        year: series.year_street?.value ?? null,
        why: `Analysts count the company's own figure without what it calls one-off, often staff paid in shares: ${same}. Compare an expected EPS or P/E with the non-GAAP one only.`,
      };
}

/** Price over twelve months of the street figure: the P/E a forward P/E may be held against. */
export function streetPe(price: number | null | undefined, names: EpsNames): number | null {
  return price != null && names.year != null && names.year > 0 ? price / names.year : null;
}

/** A split leaves fractions of a cent in what was filed in whole cents. For showing only. */
export const inCents = (n: number | null | undefined): number | null =>
  n == null ? null : Math.round(n * 100) / 100;

const DAY_MS = 86_400_000;
const near = (a: string, b: string) => Math.abs(Date.parse(a) - Date.parse(b)) <= 10 * DAY_MS;

/**
 * The statements' EPS as filed, in today's shares. Yahoo's rows are profit ÷ shares (a cent off),
 * and what the SEC has since is in the shares of its day: SNDK's 52.60 of October stood beside
 * figures an eighth of its size after the 8-for-1 split.
 */
export function withFiledEps(
  periods: readonly Period[],
  filed: readonly { end: string | null; gaap: number | null }[] | undefined
): Period[] {
  if (!filed?.length) return [...periods];
  return periods.map((p) => {
    const own = filed.find((f) => f.end != null && f.gaap != null && near(f.end, p.end));
    return own ? { ...p, eps: own.gaap } : p;
  });
}

/** Each past report with the GAAP figure of its quarter; the days are the same list's. */
export function withGaap<T extends { date: string }>(
  reports: readonly T[],
  series: EpsSeries | undefined
): (T & { quarter: EpsQuarter | null })[] {
  const by = new Map((series?.quarters ?? []).map((q) => [q.reported, q]));
  return reports.map((r) => ({ ...r, quarter: by.get(r.date.slice(0, 10)) ?? null }));
}
