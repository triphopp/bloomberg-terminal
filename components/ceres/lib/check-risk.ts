/**
 * What the pre-buy CHECK says in words (MKT header chip, STRUCTURE → CHECK).
 *
 * The backend answers with checks and a tier A / B / C. A letter and a count
 * ("CHECK B · 1 conflict") say how many things are wrong, not which: the reader
 * had to open the panel to learn what they would be exposed to. Here each risk
 * gets a short name for the chip and one plain sentence on what it can do to a
 * new position. Wording only — the facts, the states and the tier stay in
 * `backend/prebuy_check.py`, and nothing here says buy, sell or hold.
 */

import type { PrebuyCheck, PrebuyCheckItem } from "../hooks/usePrebuyCheck";

/** How many risks the chip names before it counts the rest. */
export const CHIP_RISKS = 2;

export type RiskLevel = "none" | "open" | "one" | "many" | "loading";

export interface RiskHeadline {
  /** "Sector lagging · Below 200D +1" */
  text: string;
  level: RiskLevel;
}

const pct = (title: string) => /(-?\d+(?:\.\d+)?)% after buy/.exec(title)?.[1];
const cap = (title: string) => /over the (\d+(?:\.\d+)?)% cap/.exec(title)?.[1];

/** The risk in two or three words. Falls back to the check's own title. */
export function riskName(c: PrebuyCheckItem): string {
  if (c.state === "CONFLICT") {
    if (c.id === "rotation") return "Sector lagging";
    if (c.id === "trend") return c.title.includes("200-day") ? "Below 200D" : "Below falling 50D";
    if (c.id === "weight" || c.id === "sector") {
      const p = pct(c.title);
      const k = cap(c.title);
      if (p && k) return `${c.id === "weight" ? "Position" : "Sector"} ${p}% > ${k}% cap`;
    }
  }
  return c.title;
}

/** What it means for someone buying now — null when there is nothing to add. */
export function riskMeaning(c: PrebuyCheckItem): string | null {
  if (c.state === "CONFLICT") {
    switch (c.id) {
      case "rotation":
        return "The sector is losing to the market — the stock has to rise against its own group";
      case "trend":
        return c.title.includes("200-day")
          ? "The long trend is down — a rise may be only a bounce"
          : "The short trend is still down — the price has not turned";
      case "earnings":
        return "The price can jump past your stop on the results";
      case "macro":
        return "The whole market can swing that day, however good the company is";
      case "weight":
        return "One stock would weigh on the book more than your cap allows";
      case "sector":
        return "If this sector falls, several holdings fall together, past your cap";
    }
  }
  if (c.state === "OPEN") {
    switch (c.id) {
      case "thesis":
        return "If the price falls, there is no written reason to check it against";
      case "kill":
        return "No number yet says when you are wrong";
      case "rules":
        return "Not yet decided: how much you may lose, and when to add";
    }
  }
  return null;
}

/** The chip: the risks by name, worst state first (the server sorts), or null for no chip. */
export function riskHeadline(data: PrebuyCheck | undefined): RiskHeadline | null {
  if (!data?.applicable) return null;
  const named = (state: PrebuyCheckItem["state"]) => {
    const list = data.checks.filter((c) => c.state === state).map(riskName);
    const more = list.length - CHIP_RISKS;
    return {
      n: list.length,
      text: list.slice(0, CHIP_RISKS).join(" · ") + (more > 0 ? ` +${more}` : ""),
    };
  };
  const risks = named("CONFLICT");
  if (risks.n > 0) return { text: `RISK ${risks.text}`, level: risks.n > 1 ? "many" : "one" };
  // Something is still loading: never call it clear before every fact is in.
  if (!data.tier) return { text: "RISK checking…", level: "loading" };
  const open = named("OPEN");
  if (open.n > 0) return { text: `UNANSWERED ${open.text}`, level: "open" };
  return { text: "No risk flagged", level: "none" };
}

/** Tooltip of the chip: every risk with what it can do, then what is unanswered. */
export function riskTooltip(data: PrebuyCheck): string {
  const lines = data.checks
    .filter((c) => c.state === "CONFLICT" || c.state === "OPEN")
    .map((c) => {
      const why = riskMeaning(c);
      return `${c.state === "CONFLICT" ? "✕" : "?"} ${c.title}${why ? ` — ${why}` : ""}`;
    });
  const passed = data.checks.filter((c) => c.state === "PASS").length;
  if (lines.length === 0) lines.push(`${passed} measured, none argues against buying now`);
  return [...lines, "Measured facts, not a buy / sell call · click for the full list"].join("\n");
}

/** The size the check allows, in words: ×0.5 → "size cap 50%". */
export function sizeCapText(multiplier: number): string {
  return `size cap ${Math.round(multiplier * 100)}%`;
}
