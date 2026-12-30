"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { CAT_COLOR } from "./DayPanel";
import { CellLine } from "./event-line";
import {
  WEEKDAYS,
  addDays,
  cellOrder,
  dayTitle,
  inMonth,
  linesShown,
  parts,
  visibleWeeks,
  weekWeights,
  weekdayMon0,
} from "./month";
import type { CalEvent } from "./types";

/** Height of the day number and of one event line (event-line.tsx), px. */
const HEAD_H = 20;
const LINE_H = 16;
/** Markets are shut at the weekend: those two columns are half as wide. */
const COLS = "grid grid-cols-[repeat(5,minmax(0,1fr))_repeat(2,minmax(0,0.5fr))]";
const COLS_PHONE = "grid grid-cols-7";
const STEP: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };

/**
 * The month as weeks of cells. A week's height follows its fullest day and each
 * cell shows as many events as fit, so "+N" appears only when the room is used up.
 * On a phone a cell is a number and dots; the day panel under it has the words.
 */
export function MonthGrid({
  y,
  m0,
  days,
  today,
  selected,
  phone,
  onSelect,
  onLeave,
}: {
  y: number;
  m0: number;
  days: Map<string, CalEvent[]>;
  today: string;
  selected: string;
  phone: boolean;
  onSelect: (day: string) => void;
  /** An arrow key walked past the weeks shown: go to that day's month. */
  onLeave: (day: string) => void;
}) {
  const body = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(0);
  const walking = useRef(false);

  useEffect(() => {
    const el = body.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setHeight(entry.contentRect.height));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // The arrow keys move the selection; the focus has to follow it.
  useEffect(() => {
    if (!walking.current) return;
    walking.current = false;
    body.current?.querySelector<HTMLElement>(`[data-day="${selected}"]`)?.focus();
  }, [selected]);

  const weeks = useMemo(() => visibleWeeks(y, m0), [y, m0]);
  const weights = weekWeights(weeks, (d) => days.get(d)?.length ?? 0);
  const total = weights.reduce((a, b) => a + b, 0);
  const cols = phone ? COLS_PHONE : COLS;

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      <div className={`shrink-0 border-b border-bb-border ${cols}`}>
        {WEEKDAYS.map((w, i) => (
          <div
            key={w}
            className={`px-1.5 text-[8px] ${i >= 5 ? "text-bb-text-dim" : "text-bb-text-sec"}`}
          >
            {w}
          </div>
        ))}
      </div>
      <div
        ref={body}
        className="flex-1 min-h-0 flex flex-col"
        onKeyDown={(ev) => {
          const step = STEP[ev.key];
          if (!step || ev.ctrlKey || ev.metaKey || ev.altKey) return;
          ev.preventDefault();
          ev.stopPropagation();
          walking.current = true;
          const next = addDays(selected, step);
          if (weeks.some((w) => w.includes(next))) onSelect(next);
          else onLeave(next);
        }}
      >
        {weeks.map((week, i) => {
          const room = Math.floor(((height * weights[i]) / total - HEAD_H) / LINE_H);
          return (
            <div
              key={week[0]}
              className={`min-h-0 basis-0 ${cols}`}
              style={{ flexGrow: weights[i] }}
            >
              {week.map((day) => {
                const list = [...(days.get(day) ?? [])].sort(cellOrder);
                const isToday = day === today;
                const isSel = day === selected;
                const n = linesShown(list.length, Math.max(1, room));
                return (
                  <button
                    type="button"
                    // The frame is the calendar: opt out of the text-only control rule.
                    data-frame
                    data-day={day}
                    key={day}
                    aria-pressed={isSel}
                    aria-label={`${dayTitle(day)} — ${list.length} เหตุการณ์`}
                    onClick={() => onSelect(day)}
                    className={`min-h-0 min-w-0 overflow-hidden border-r border-b border-bb-border px-1.5 text-left flex flex-col outline-none ${
                      isSel
                        ? "bg-bb-selected shadow-[inset_0_0_0_1px_var(--bb-accent)]"
                        : weekdayMon0(day) >= 5
                          ? "bg-bb-surface-deep hover:bg-bb-hover"
                          : "hover:bg-bb-hover"
                    } ${inMonth(day, y, m0) ? "" : "opacity-40"}`}
                  >
                    <span
                      className={`shrink-0 h-5 flex items-center gap-1 text-[8px] font-mono ${
                        isToday
                          ? "font-bold text-bb-accent"
                          : day < today
                            ? "text-bb-text-dim"
                            : "text-bb-text-sec"
                      }`}
                    >
                      {parts(day).d}
                      {isToday && !phone && <span>วันนี้</span>}
                    </span>
                    {phone ? (
                      <span className="flex flex-wrap gap-0.5">
                        {list.slice(0, 8).map((e) => (
                          <span
                            key={e.id}
                            className={`h-1.5 w-1.5 rounded-full ${e.done ? "opacity-50" : ""}`}
                            style={{ background: CAT_COLOR[e.category] }}
                          />
                        ))}
                      </span>
                    ) : (
                      <>
                        {list.slice(0, n).map((e) => (
                          <CellLine key={e.id} e={e} />
                        ))}
                        {list.length > n && (
                          <span className="h-[16px] text-[8px] leading-none text-bb-text-sec">
                            +{list.length - n} อีก
                          </span>
                        )}
                      </>
                    )}
                  </button>
                );
              })}
            </div>
          );
        })}
      </div>
    </div>
  );
}
