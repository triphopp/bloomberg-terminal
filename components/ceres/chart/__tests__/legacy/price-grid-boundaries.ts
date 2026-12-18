/**
 * price-grid boundaries as they were before 2026-12-16 — the reference the new
 * closed-form search is held to (`price-grid-overlay.test.ts`).
 *
 * One calendar key per bar (a `Date` and a string each), every bar of the
 * series, up to four passes per draw: ~7–8 ms a frame on ^GSPC MAX (24,851
 * daily bars). Kept verbatim except the export names.
 */

import type { OhlcvBar } from "../../types.ts";

export type LegacyGridPeriod = "month" | "week" | "day" | "hour";

const MS_PER_DAY = 86_400_000;

function periodKey(time: string | number, period: LegacyGridPeriod): string {
  const date =
    typeof time === "number" ? new Date(time * 1000) : new Date(`${time.slice(0, 10)}T00:00:00Z`);
  const y = date.getUTCFullYear();
  if (period === "month") return `${y}-${date.getUTCMonth()}`;
  if (period === "week") {
    return String(Math.floor((date.getTime() / MS_PER_DAY + 3) / 7));
  }
  const day = `${y}-${date.getUTCMonth()}-${date.getUTCDate()}`;
  return period === "day" ? day : `${day}-${date.getUTCHours()}`;
}

export function legacyPeriodBoundaries(data: OhlcvBar[], period?: LegacyGridPeriod): number[] {
  if (data.length < 2) return [];
  const division = period ?? (typeof data[0].time === "number" ? "day" : "month");
  const out: number[] = [];
  let previous = periodKey(data[0].time, division);
  for (let i = 1; i < data.length; i++) {
    const key = periodKey(data[i].time, division);
    if (key !== previous) out.push(i);
    previous = key;
  }
  return out;
}
