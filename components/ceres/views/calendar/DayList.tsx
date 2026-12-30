"use client";
import { useEffect, useRef, useState } from "react";
import { whenText } from "../../alerts/calendar-alert";
import { ListLine } from "./event-line";
import { cellOrder, dayShort, dayTitle, weeksAhead } from "./month";
import type { CalEvent } from "./types";

/** The whole window as a list, one row a day; opens at today when it is in it. */
export function Agenda({
  days,
  today,
  selected,
  phone,
  onSelect,
}: {
  days: Map<string, CalEvent[]>;
  today: string;
  selected: string;
  phone: boolean;
  onSelect: (day: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const keys = [...days.keys()].sort();
  const from = keys.find((d) => d >= today) ?? null;
  const first = keys[0];
  // Again when the month changes (`first`), not on every refetch or click.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above
  useEffect(() => {
    const row = from ? box.current?.querySelector<HTMLElement>(`[data-day="${from}"]`) : null;
    if (box.current) box.current.scrollTop = row ? row.offsetTop : 0;
  }, [first]);

  return (
    <div ref={box} className="relative flex-1 min-h-0 overflow-y-auto">
      {keys.map((day) => (
        <button
          type="button"
          data-frame
          data-day={day}
          key={day}
          aria-pressed={day === selected}
          onClick={() => onSelect(day)}
          className={`w-full text-left px-2 py-1 border-b border-bb-border flex gap-x-3 ${
            phone ? "flex-col" : ""
          } ${day === selected ? "bg-bb-selected" : "hover:bg-bb-hover"}`}
        >
          <span className="shrink-0 w-[190px] flex items-baseline gap-2 text-[9px]">
            <span className={day === today ? "font-bold text-bb-accent" : "text-bb-text"}>
              {dayTitle(day)}
            </span>
            <span className="text-[8px] text-bb-text-sec">{whenText(day, today)}</span>
          </span>
          <span className="flex-1 min-w-0 flex flex-col">
            {[...(days.get(day) ?? [])].sort(cellOrder).map((e) => (
              <ListLine key={e.id} e={e} theses={!phone} />
            ))}
          </span>
        </button>
      ))}
      {keys.length === 0 && (
        <div className="p-3 text-[9px] text-bb-text-sec">ไม่มีเหตุการณ์ในช่วงนี้ตามตัวกรองที่เลือก</div>
      )}
    </div>
  );
}

function SideRow({
  day,
  list,
  today,
  onSelect,
}: {
  day: string;
  list: CalEvent[];
  today: string;
  onSelect: (day: string) => void;
}) {
  return (
    <button
      type="button"
      data-frame
      onClick={() => onSelect(day)}
      className="w-full text-left px-2 py-px max-md:py-1.5 flex gap-2 hover:bg-bb-hover"
      title={`${dayTitle(day)} · ${whenText(day, today)}`}
    >
      <span
        className={`shrink-0 w-[68px] text-[9px] ${day === today ? "font-bold text-bb-accent" : "text-bb-text-sec"}`}
      >
        {day === today ? "วันนี้" : dayShort(day)}
      </span>
      <span className="flex-1 min-w-0 flex flex-col">
        {[...list].sort(cellOrder).map((e) => (
          <ListLine key={e.id} e={e} />
        ))}
      </span>
    </button>
  );
}

const Heading = ({ children }: { children: React.ReactNode }) => (
  <h3 className="px-2 pt-1.5 text-[8px] font-bold text-bb-text-sec">{children}</h3>
);

/** Days shown of the unread list before "ดูทั้งหมด": it must not push what is next off the screen. */
const LATE_SHOWN = 3;

/** Past their day and still not looked at — the latest first. */
export function LateList({
  days,
  today,
  onSelect,
}: {
  days: [string, CalEvent[]][];
  today: string;
  onSelect: (day: string) => void;
}) {
  const [all, setAll] = useState(false);
  if (days.length === 0) return null;
  const newest = [...days].sort(([a], [b]) => b.localeCompare(a));
  const n = days.reduce((sum, [, list]) => sum + list.length, 0);
  return (
    <section className="border-t border-bb-border-mid pb-1">
      <div className="flex items-baseline justify-between">
        <Heading>ถึงวันแล้ว ยังไม่ได้ตรวจ ({n})</Heading>
        {days.length > LATE_SHOWN && (
          <button
            type="button"
            aria-expanded={all}
            className="px-2 text-[8px] text-bb-accent hover:opacity-80"
            onClick={() => setAll((v) => !v)}
          >
            {all ? "ย่อ" : "ดูทั้งหมด"}
          </button>
        )}
      </div>
      {(all ? newest : newest.slice(0, LATE_SHOWN)).map(([day, list]) => (
        <SideRow key={day} day={day} list={list} today={today} onSelect={onSelect} />
      ))}
    </section>
  );
}

/** What is coming, week by week. */
export function NextList({
  days,
  today,
  empty,
  onSelect,
}: {
  days: [string, CalEvent[]][];
  today: string;
  /** Said when there is nothing. */
  empty: string;
  onSelect: (day: string) => void;
}) {
  const weeks = new Map<number, [string, CalEvent[]][]>();
  for (const row of days) {
    const w = weeksAhead(row[0], today);
    weeks.set(w, [...(weeks.get(w) ?? []), row]);
  }
  return (
    <section className="border-t border-bb-border-mid pb-2">
      {days.length === 0 && <Heading>3 สัปดาห์ข้างหน้า — {empty}</Heading>}
      {[...weeks].map(([w, rows]) => (
        <div key={w}>
          <Heading>{w === 0 ? "สัปดาห์นี้" : w === 1 ? "สัปดาห์หน้า" : `อีก ${w} สัปดาห์`}</Heading>
          {rows.map(([day, list]) => (
            <SideRow key={day} day={day} list={list} today={today} onSelect={onSelect} />
          ))}
        </div>
      ))}
    </section>
  );
}
