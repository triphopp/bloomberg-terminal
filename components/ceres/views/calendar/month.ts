/**
 * Calendar grid arithmetic and the filter — pure, no React, tested
 * (views/calendar/__tests__/calendar-month.test.ts).
 *
 * Days are "YYYY-MM-DD" strings throughout and all arithmetic goes through
 * Date.UTC: a local Date at midnight drifts a day across a DST change, and the
 * backend speaks in plain dates.
 */
import type { CalCategory, CalEvent } from "./types";

/** Monday first: the week the markets keep. */
export const WEEKDAYS = ["จ", "อ", "พ", "พฤ", "ศ", "ส", "อา"] as const;
export const MONTHS_TH = [
  "มกราคม",
  "กุมภาพันธ์",
  "มีนาคม",
  "เมษายน",
  "พฤษภาคม",
  "มิถุนายน",
  "กรกฎาคม",
  "สิงหาคม",
  "กันยายน",
  "ตุลาคม",
  "พฤศจิกายน",
  "ธันวาคม",
] as const;

export const CATEGORIES: CalCategory[] = ["MACRO", "COMPANY", "THESIS", "PORT"];

const pad = (n: number) => String(n).padStart(2, "0");

export function iso(y: number, m0: number, d: number): string {
  const t = new Date(Date.UTC(y, m0, d));
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
}

export function parts(day: string): { y: number; m0: number; d: number } {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  return { y, m0: m - 1, d };
}

export function addDays(day: string, n: number): string {
  const { y, m0, d } = parts(day);
  return iso(y, m0, d + n);
}

/** 0 = Monday … 6 = Sunday. */
export function weekdayMon0(day: string): number {
  const { y, m0, d } = parts(day);
  return (new Date(Date.UTC(y, m0, d)).getUTCDay() + 6) % 7;
}

export function shiftMonth(y: number, m0: number, delta: number): { y: number; m0: number } {
  const t = new Date(Date.UTC(y, m0 + delta, 1));
  return { y: t.getUTCFullYear(), m0: t.getUTCMonth() };
}

/** Six weeks of days, Monday first, covering the month — always 42 cells, so
 *  the grid does not change height from one month to the next. */
export function monthGrid(y: number, m0: number): string[][] {
  const first = iso(y, m0, 1);
  const start = addDays(first, -weekdayMon0(first));
  return Array.from({ length: 6 }, (_, w) =>
    Array.from({ length: 7 }, (_, d) => addDays(start, w * 7 + d))
  );
}

export function gridRange(y: number, m0: number): { start: string; end: string } {
  const grid = monthGrid(y, m0);
  return { start: grid[0][0], end: grid[5][6] };
}

export function inMonth(day: string, y: number, m0: number): boolean {
  const p = parts(day);
  return p.y === y && p.m0 === m0;
}

export interface CalFilter {
  /** Categories shown; empty = all of them. */
  categories: CalCategory[];
  /** Kinds switched off one by one (EARNINGS, CLAIMS, …). */
  hiddenKinds: string[];
  /** Weekly / low-impact macro prints (jobless claims, EIA). Off by default:
   *  eight of them a month bury the dates that matter. */
  lowImpact: boolean;
  /** Only events that belong to some thesis. */
  linkedOnly: boolean;
  /** Only events of this thesis ("" = any). */
  thesisId: string;
}

export const FILTER_DEFAULT: CalFilter = {
  categories: [],
  hiddenKinds: [],
  lowImpact: false,
  linkedOnly: false,
  thesisId: "",
};

/** Everything but the kind switches — what decides which kind chips exist. */
export function matchesScope(e: CalEvent, f: CalFilter): boolean {
  if (f.categories.length > 0 && !f.categories.includes(e.category)) return false;
  if (!f.lowImpact && e.category === "MACRO" && e.impact === "low") return false;
  if (f.thesisId) return e.theses.some((t) => t.id === f.thesisId);
  if (f.linkedOnly && e.theses.length === 0) return false;
  return true;
}

export function matches(e: CalEvent, f: CalFilter): boolean {
  return matchesScope(e, f) && !f.hiddenKinds.includes(e.kind);
}

export function byDay(events: CalEvent[]): Map<string, CalEvent[]> {
  const out = new Map<string, CalEvent[]>();
  for (const e of events) {
    const list = out.get(e.date);
    if (list) list.push(e);
    else out.set(e.date, [e]);
  }
  return out;
}

/** Toggle one category; choosing the last missing one is the same as ALL. */
export function toggleCategory(current: CalCategory[], c: CalCategory): CalCategory[] {
  const next = current.includes(c) ? current.filter((x) => x !== c) : [...current, c];
  return next.length === CATEGORIES.length ? [] : CATEGORIES.filter((x) => next.includes(x));
}

const KIND_SHORT: Record<string, string> = {
  EARNINGS: "งบ",
  DIVIDEND: "XD",
  SPLIT: "แตกหุ้น",
  NOTE: "โน้ต",
  QDATE: "รอคำตอบ",
  TRACK: "ตัวเลข",
  EXPIRY: "OPT หมดอายุ",
  REVIEW: "ทบทวน HOLD",
  RENEWAL: "ค่าใช้จ่าย",
  LOAN: "เงินกู้",
  // Fed Board appearances (backend/fed_board_calendar.py) — the macro codes stay as they are.
  FEDSPEAK: "Fed พูด",
  TESTIMONY: "Fed ให้การ",
  BEIGE: "Beige Book",
};

/** Short kind name: the macro code as it is (FOMC, CPI), Thai for the rest. */
export function kindLabel(kind: string): string {
  return KIND_SHORT[kind] ?? kind;
}

/** One event as a line says it: the name on the left, its figure on the right. */
export interface EventParts {
  name: string;
  /** What the release printed, or what it is expected to print. */
  figure?: string;
  /** `figure` is a forecast — it has not printed. */
  expected?: boolean;
}

export function eventParts(e: CalEvent): EventParts {
  // A release that has printed shows its headline figure: "GDP 4.30%".
  // A Fed speaker shows who: "Cook" · "ให้การ Bowman"; the Beige Book its name.
  if (e.kind === "FEDSPEAK") return { name: e.tag ?? kindLabel(e.kind) };
  if (e.kind === "TESTIMONY") return { name: e.tag ? `ให้การ ${e.tag}` : kindLabel(e.kind) };
  // A charge is named by what is paid for: "ChatGPT Plus".
  if (e.kind === "RENEWAL") return { name: e.tag ?? e.title };
  if (e.kind === "BEIGE") return { name: kindLabel(e.kind) };
  if (e.category === "MACRO") {
    if (e.actual?.length) return { name: e.kind, figure: e.actual[0].text };
    // Not out yet: what it is expected to print — "GDP คาด 0.78%".
    if (e.forecast?.length) return { name: e.kind, figure: e.forecast[0].text, expected: true };
    return { name: e.kind };
  }
  if (e.category === "COMPANY" || e.category === "PORT")
    return { name: `${e.symbol ?? ""} ${kindLabel(e.kind)}`.trim() };
  return { name: `${e.symbol ?? ""} ${e.title}`.trim() };
}

/** The same in one string. */
export function cellLabel(e: CalEvent): string {
  const { name, figure, expected } = eventParts(e);
  return figure ? `${name} ${expected ? "คาด " : ""}${figure}` : name;
}

/** In a cell the user's own dates come first; a macro print can wait for "+N". */
const RANK: Record<CalCategory, number> = { THESIS: 0, PORT: 1, COMPANY: 2, MACRO: 3 };
const IMPACT_RANK = { high: 0, medium: 1, low: 2 } as const;
export function cellOrder(a: CalEvent, b: CalEvent): number {
  return (
    Number(b.due) - Number(a.due) ||
    RANK[a.category] - RANK[b.category] ||
    (a.impact ? IMPACT_RANK[a.impact] : 3) - (b.impact ? IMPACT_RANK[b.impact] : 3)
  );
}

// ── How the grid uses its height ────────────────────────────────────────────

/** The weeks with a day of this month in them (4–6): a week that belongs wholly
 *  to the next month would take a sixth of the screen to show nothing asked for. */
export function visibleWeeks(y: number, m0: number): string[][] {
  return monthGrid(y, m0).filter((w) => w.some((d) => inMonth(d, y, m0)));
}

/** Share of the height each week gets, by its fullest day — between 3 and 8 lines,
 *  so an empty week stays readable and one crowded day cannot starve the rest. */
export function weekWeights(weeks: string[][], count: (day: string) => number): number[] {
  return weeks.map((w) => Math.min(8, Math.max(3, ...w.map(count))) + 1);
}

/** How many of `n` events a cell shows when `room` lines fit: all of them, or one
 *  line less to leave the last for "+N". */
export function linesShown(n: number, room: number): number {
  return n <= room ? n : Math.max(0, room - 1);
}

export function monthTitle(y: number, m0: number): string {
  return `${MONTHS_TH[m0]} ${y}`;
}

const MONTHS_TH_SHORT = [
  "ม.ค.",
  "ก.พ.",
  "มี.ค.",
  "เม.ย.",
  "พ.ค.",
  "มิ.ย.",
  "ก.ค.",
  "ส.ค.",
  "ก.ย.",
  "ต.ค.",
  "พ.ย.",
  "ธ.ค.",
] as const;

/** "28 ต.ค. 2026" */
export function shortDay(day: string): string {
  const { y, m0, d } = parts(day);
  return `${d} ${MONTHS_TH_SHORT[m0]} ${y}`;
}

/** "พ. 28 ต.ค. 2026" */
export function dayTitle(day: string): string {
  return `${WEEKDAYS[weekdayMon0(day)]}. ${shortDay(day)}`;
}

/** "พ. 28 ต.ค." — a list whose year is plain from where it stands. */
export function dayShort(day: string): string {
  const { m0, d } = parts(day);
  return `${WEEKDAYS[weekdayMon0(day)]}. ${d} ${MONTHS_TH_SHORT[m0]}`;
}

/** Monday-first weeks from today's to this day's: 0 = the same week, 1 = next week. */
export function weeksAhead(day: string, today: string): number {
  const monday = (x: string) => {
    const { y, m0, d } = parts(addDays(x, -weekdayMon0(x)));
    return Date.UTC(y, m0, d);
  };
  return Math.round((monday(day) - monday(today)) / (7 * 86_400_000));
}
