/**
 * Option chains read from a saved US session (backend chain_source.py).
 *
 * `saved` travels with every options request of the viewing pages:
 *   auto              Yahoo; the newest saved session when the US market is shut and
 *                     Yahoo has no quotes
 *   2026-12-17[.open] that session · scenario:<name> a pinned case
 * The answer says which it was (`saved`) and from what moment its quotes are (`asOf`).
 * Days to expiry are counted from that moment, never from today.
 */

import type { components } from "@/lib/api-types.gen";

export type ChainOrigin = components["schemas"]["ChainOrigin"];
export type SavedChainStamp = components["schemas"]["SavedChainStamp"];
export type SavedSessions = components["schemas"]["SavedSessionsOut"];
/** How a symbol's options are exercised and the short rate they are priced at. */
export type OptionTerms = components["schemas"]["OptionTermsOut"];

export const SAVED_AUTO = "auto";

const ET_PARTS = new Intl.DateTimeFormat("en-GB", {
  timeZone: "America/New_York",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(" ");

function etParts(iso: string): Record<string, string> | null {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  return Object.fromEntries(ET_PARTS.formatToParts(at).map((p) => [p.type, p.value]));
}

/** The New York calendar day of a saved chain, YYYY-MM-DD; undefined = live, count from today. */
export function asOfDay(asOf: string | null | undefined): string | undefined {
  const p = asOf ? etParts(asOf) : null;
  return p ? `${p.year}-${p.month}-${p.day}` : undefined;
}

/** The clock a saved chain is priced at; undefined = now. */
export function asOfDate(asOf: string | null | undefined): Date | undefined {
  const at = asOf ? new Date(asOf) : null;
  return at && !Number.isNaN(at.getTime()) ? at : undefined;
}

/** "17 DEC 16:00 ET" */
export function etStamp(iso: string): string {
  const p = etParts(iso);
  return p ? `${Number(p.day)} ${MONTHS[Number(p.month) - 1]} ${p.hour}:${p.minute} ET` : iso;
}

/** "SAVED · 17 DEC 16:00 ET" · "SCENARIO thin-open · …" · null when live. */
export function savedLabel(saved: SavedChainStamp | null | undefined): string | null {
  if (!saved) return null;
  return saved.scenario
    ? `SCENARIO ${saved.scenario} · ${etStamp(saved.at)}`
    : `SAVED · ${etStamp(saved.at)}`;
}

/** A day the user picked (not the automatic fallback): nothing live belongs beside it. */
export const isPickedDay = (saved: string) => saved !== SAVED_AUTO && saved !== "off";

export interface SavedChoice {
  value: string;
  label: string;
}

const SLOT_LABEL: Record<string, string> = { open: "AT OPEN", mid: "MIDDAY" };

/** The choices of OPT's DATA menu, newest session first. */
export function savedChoices(data: SavedSessions | undefined): SavedChoice[] {
  const rows: SavedChoice[] = [{ value: SAVED_AUTO, label: "AUTO" }];
  for (const s of data?.sessions ?? []) {
    const thin = s.quotedShare != null && s.quotedShare < 0.5 ? " · THIN" : "";
    for (const slot of s.slots)
      rows.push(
        slot === "last"
          ? { value: s.session, label: `${etStamp(s.at)}${thin}` }
          : { value: `${s.session}.${slot}`, label: `${s.session} ${SLOT_LABEL[slot] ?? slot}` }
      );
  }
  for (const c of data?.scenarios ?? [])
    rows.push({ value: `scenario:${c.name}`, label: `SCENARIO ${c.name}` });
  return rows;
}
