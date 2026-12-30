"use client";
import { CAT_COLOR } from "./DayPanel";
import { cellLabel, eventParts, kindLabel } from "./month";
import type { CalEvent } from "./types";

/** Text colour of a line: due > high impact / the user's own > the rest > done. */
function tone(e: CalEvent): string {
  if (e.due) return "font-bold text-bb-blue";
  if (e.done) return "text-bb-text-sec";
  if (e.impact === "high") return "font-bold text-bb-text";
  return e.category === "MACRO" ? "text-bb-text-sec" : "text-bb-text";
}

function Dot({ e }: { e: CalEvent }) {
  // empty on purpose: the fill is the category (text-only controls rule)
  return (
    <span
      className={`shrink-0 h-1.5 w-1.5 rounded-full ${e.done ? "opacity-50" : ""}`}
      style={{ background: CAT_COLOR[e.category] }}
    />
  );
}

/** Never cut: half a number is a wrong number, half a name is only short. */
function Figure({ e }: { e: CalEvent }) {
  const { figure, expected } = eventParts(e);
  if (!figure) return null;
  return (
    <span
      className={`shrink-0 font-mono ${
        expected
          ? "text-bb-accent"
          : e.impact === "high"
            ? "font-bold text-bb-text"
            : "text-bb-text"
      }`}
    >
      {expected ? "~" : ""}
      {figure}
    </span>
  );
}

const hint = (e: CalEvent) =>
  [cellLabel(e), e.title !== cellLabel(e) ? e.title : "", e.estimated ? "≈ วันประมาณ" : ""]
    .filter(Boolean)
    .join(" · ");

/** One event in a day cell: name left, figure right. */
export function CellLine({ e }: { e: CalEvent }) {
  return (
    <span className="flex items-center gap-1 min-w-0 h-[16px] text-[8px]" title={hint(e)}>
      <Dot e={e} />
      <span className={`truncate flex-1 ${tone(e)}`}>
        {e.estimated ? "≈ " : ""}
        {eventParts(e).name}
      </span>
      <Figure e={e} />
    </span>
  );
}

/** One event in a list: what it is about in a fixed column, its title, its figure. */
export function ListLine({ e, theses }: { e: CalEvent; theses?: boolean }) {
  return (
    <span className="flex items-baseline gap-1.5 min-w-0 text-[9px]" title={hint(e)}>
      <span className="self-center flex">
        <Dot e={e} />
      </span>
      <span className={`shrink-0 w-[62px] truncate font-mono ${tone(e)}`}>
        {e.symbol ?? kindLabel(e.kind)}
      </span>
      <span className={`flex-1 truncate ${tone(e)}`}>
        {e.estimated ? "≈ " : ""}
        {e.title}
      </span>
      <Figure e={e} />
      {theses && (
        <span className="shrink-0 w-[120px] truncate text-right font-mono text-bb-up-soft">
          {e.theses.map((t) => t.symbol).join(" ")}
        </span>
      )}
    </span>
  );
}
