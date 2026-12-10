/**
 * Corporate-action marks after a position's symbol (PORT → POSITIONS): XD,
 * earnings, split — read from the one calendar (GET /api/calendar, COMPANY
 * events of the holdings, backend/calendar_feed.py). Nothing is stored here
 * and nothing is fetched apart from the calendar.
 *
 * The calendar has what Yahoo publishes: ex-dividend, earnings, splits. Thai
 * rights issues (XR), meetings (XM) and warrants (XW) are not in it — the SET
 * site refuses scripts — so no mark is ever made up for them.
 */

/** The fields of a CAL event (views/calendar/types.ts) this module reads. */
export interface CompanyEventLike {
  date: string;
  category: string;
  kind: string;
  symbol: string | null;
  title: string;
  detail: string;
  estimated: boolean;
  done: boolean;
}

export type MarkKind = "XD" | "EARN" | "SPLIT";

export interface CorporateMark {
  kind: MarkKind;
  /** Short text shown after the symbol: "XD", "XD 3D", "ERN 6D". */
  label: string;
  date: string;
  /** Calendar days from today (0 = today). */
  days: number;
  estimated: boolean;
  /** One line for the tooltip. */
  hint: string;
}

const KIND_OF: Record<string, MarkKind> = { DIVIDEND: "XD", EARNINGS: "EARN", SPLIT: "SPLIT" };
const SHORT: Record<MarkKind, string> = { XD: "XD", EARN: "ERN", SPLIT: "SPLIT" };
const ORDER: Record<MarkKind, number> = { XD: 0, SPLIT: 1, EARN: 2 };

const dayNum = (d: string) =>
  Date.UTC(Number(d.slice(0, 4)), Number(d.slice(5, 7)) - 1, Number(d.slice(8, 10))) / 86_400_000;

/** Days ahead each kind is worth a mark. */
export const MARK_HORIZON: Record<MarkKind, number> = { XD: 14, EARN: 14, SPLIT: 14 };

/**
 * symbol (upper case, as the book writes it) → its marks, soonest first, at
 * most one per kind. An event counts from today to its horizon; a past one is
 * dropped (an ex-date that has gone is in the dividend ledger, not a warning).
 */
export function corporateMarks(
  events: CompanyEventLike[],
  today: string
): Map<string, CorporateMark[]> {
  const t0 = dayNum(today);
  const best = new Map<string, Map<MarkKind, CorporateMark>>();
  for (const e of events) {
    if (e.category !== "COMPANY" || !e.symbol) continue;
    const kind = KIND_OF[e.kind];
    if (!kind) continue;
    const days = Math.round(dayNum(e.date) - t0);
    if (days < 0 || days > MARK_HORIZON[kind]) continue;
    const sym = e.symbol.toUpperCase();
    const label = days === 0 ? SHORT[kind] : `${SHORT[kind]} ${days}D`;
    const when = days === 0 ? "today" : days === 1 ? "tomorrow" : `in ${days} days`;
    const mark: CorporateMark = {
      kind,
      label,
      date: e.date,
      days,
      estimated: e.estimated,
      hint: `${e.title} ${e.date} (${when})${e.estimated ? " · estimated" : ""}${e.detail ? ` · ${e.detail}` : ""}`,
    };
    const perSym = best.get(sym) ?? new Map<MarkKind, CorporateMark>();
    const cur = perSym.get(kind);
    if (!cur || mark.days < cur.days) perSym.set(kind, mark);
    best.set(sym, perSym);
  }
  const out = new Map<string, CorporateMark[]>();
  for (const [sym, perSym] of best) {
    out.set(
      sym,
      [...perSym.values()].sort((a, b) => a.days - b.days || ORDER[a.kind] - ORDER[b.kind])
    );
  }
  return out;
}

export const MARK_COLOR: Record<MarkKind, string> = {
  XD: "#f59e0b",
  EARN: "#e879f9",
  SPLIT: "#38bdf8",
};
