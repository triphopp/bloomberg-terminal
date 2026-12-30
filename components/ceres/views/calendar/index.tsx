"use client";
import { useIsMobile } from "@/hooks/use-mobile";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAtom } from "jotai";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { todayIso } from "../../alerts/calendar-alert";
import { useOpenTools } from "../../alerts/useOpenTools";
import { calendarRequestAtom, isDarkModeAtom } from "../../atoms";
import { apiGet } from "../../lib/api";
import { ceresColors } from "../../lib/theme-config";
import type { AddDraft } from "./AddEventForm";
import { Agenda, LateList, NextList } from "./DayList";
import { DayPanel } from "./DayPanel";
import { MonthGrid } from "./MonthGrid";
import { Toolbar, type ViewMode } from "./Toolbar";
import {
  CATEGORIES,
  type CalFilter,
  FILTER_DEFAULT,
  addDays,
  byDay,
  gridRange,
  matches,
  parts,
  shiftMonth,
} from "./month";
import { calendarNotices } from "./notices";
import type { CalPayload } from "./types";

const FILTER_KEY = "bloomberg_calendar_filter";
const VIEW_KEY = "bloomberg_calendar_view";
/** What the lists under the day panel cover, whichever month is on screen. */
const BACK_DAYS = 60;
const AHEAD_DAYS = 21;

function loadFilter(): CalFilter {
  if (typeof window === "undefined") return FILTER_DEFAULT;
  try {
    const s = localStorage.getItem(FILTER_KEY);
    // The thesis filter is not restored: a forgotten one reads as "my dates are gone".
    if (s) return { ...FILTER_DEFAULT, ...(JSON.parse(s) as Partial<CalFilter>), thesisId: "" };
  } catch {
    /* ignore */
  }
  return FILTER_DEFAULT;
}

function useCalendarWindow(start: string, end: string) {
  return useQuery({
    queryKey: ["calendar", start, end],
    queryFn: ({ signal }) => apiGet<CalPayload>(`/api/calendar?start=${start}&end=${end}`, signal),
    staleTime: 60_000,
    placeholderData: (prev) => prev,
    // Company and FRED dates load behind the request: ask again while some are still out.
    // An earnings brief takes about half a minute to write.
    refetchInterval: (q) => {
      const src = q.state.data?.sources;
      if (src?.company?.pending.length || src?.macro?.pending?.length) return 6_000;
      return src?.briefs?.pending?.length ? 20_000 : 5 * 60_000;
    },
  });
}

/**
 * CAL — the one calendar: macro releases, company dates, what the theses are
 * waiting on and the book's own dates (GET /api/calendar). One row of controls;
 * the month (or the same window as a list) on the left; on the right the chosen
 * day, then what is past its day and still unread, then the next three weeks —
 * so the panel answers "what is next" on a day with nothing on it. Adding an
 * event writes a thesis note or a question calendar date.
 */
export function CalendarView() {
  const [isDarkMode] = useAtom(isDarkModeAtom);
  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;
  // A day (and category) another screen asked to open — an alert, TAIL's strip.
  const [request, setRequest] = useAtom(calendarRequestAtom);
  const openTools = useOpenTools();
  const onOpenThesis = useCallback(
    (thesisId: string, sub: "thesis" | "notes", noteId?: string) =>
      openTools({ sub: "theses", thesisId, thesisSub: sub, noteId }),
    [openTools]
  );
  const onOpenQuestion = useCallback(
    (thesisId: string | null, questionId: string) =>
      openTools({ sub: "questions", thesisId, questionId }),
    [openTools]
  );
  const qc = useQueryClient();
  const phone = useIsMobile();
  const today = todayIso();
  const [cursor, setCursor] = useState(() => {
    const p = parts(request?.date ?? today);
    return { y: p.y, m0: p.m0 };
  });
  const [selected, setSelected] = useState(request?.date ?? today);
  const [filter, setFilter] = useState<CalFilter>(loadFilter);
  const [view, setView] = useState<ViewMode>(() => {
    if (typeof window === "undefined") return "month";
    try {
      return localStorage.getItem(VIEW_KEY) === "agenda" ? "agenda" : "month";
    } catch {
      return "month";
    }
  });
  const [adding, setAdding] = useState<AddDraft | null>(null);

  useEffect(() => {
    try {
      localStorage.setItem(FILTER_KEY, JSON.stringify({ ...filter, thesisId: "" }));
    } catch {
      /* ignore */
    }
  }, [filter]);
  useEffect(() => {
    try {
      localStorage.setItem(VIEW_KEY, view);
    } catch {
      /* ignore */
    }
  }, [view]);

  const goTo = useCallback((day: string) => {
    const p = parts(day);
    setCursor({ y: p.y, m0: p.m0 });
    setSelected(day);
  }, []);

  // The day panel is on top of its column: bring it back into view when a day is
  // picked from the lists under it, or its form opens. (On a phone the grid is above
  // it, so a tap on the grid must not scroll.)
  const side = useRef<HTMLDivElement>(null);
  const showPanel = () => {
    if (phone) side.current?.scrollIntoView({ block: "start" });
    else side.current?.scrollTo({ top: 0 });
  };
  const pick = (day: string) => {
    setSelected(day);
    if (!phone) showPanel();
  };
  const jump = (day: string) => {
    goTo(day);
    showPanel();
  };

  // A hand-off that arrives while the tab is already open (a second alert).
  useEffect(() => {
    if (!request) return;
    if (request.date) goTo(request.date);
    const cat = CATEGORIES.find((c) => c === request.category);
    if (cat) setFilter((f) => ({ ...f, categories: [cat], thesisId: "" }));
    setRequest(null);
  }, [request, goTo, setRequest]);

  const range = useMemo(() => gridRange(cursor.y, cursor.m0), [cursor]);
  const { data, isFetching, isError, refetch } = useCalendarWindow(range.start, range.end);
  const near = useCalendarWindow(addDays(today, -BACK_DAYS), addDays(today, AHEAD_DAYS));

  const events = data?.events ?? [];
  const theses = data?.theses ?? [];
  const days = useMemo(() => byDay(events.filter((e) => matches(e, filter))), [events, filter]);
  const dayEvents = days.get(selected) ?? [];
  const dayHidden = events.filter((e) => e.date === selected).length - dayEvents.length;

  const [late, next] = useMemo(() => {
    const list = (near.data?.events ?? []).filter((e) => matches(e, filter) && e.date !== selected);
    return [
      [...byDay(list.filter((e) => e.due && e.date < today))],
      [...byDay(list.filter((e) => e.date >= today))],
    ];
  }, [near.data, filter, selected, today]);

  const reload = async () => {
    // refresh=1 asks Yahoo again for every company date, then the grid re-reads.
    await fetch(`/api/calendar?start=${range.start}&end=${range.end}&refresh=1`).catch(() => {});
    void refetch();
  };
  const saved = (date: string) => {
    setAdding(null);
    goTo(date);
    // The same rows show in THESES → NOTES and QUESTIONS → CALENDAR.
    for (const key of ["calendar", "theses", "questions", "reads"])
      void qc.invalidateQueries({ queryKey: [key] });
  };

  return (
    <div className="reading flex flex-col h-full bg-bb-bg text-bb-text">
      <Toolbar
        cursor={cursor}
        view={view}
        filter={filter}
        events={events}
        theses={theses}
        notices={calendarNotices(data?.sources, isError)}
        isFetching={isFetching}
        colors={colors}
        onMove={(delta) => setCursor((c) => shiftMonth(c.y, c.m0, delta))}
        onToday={() => goTo(today)}
        setView={setView}
        setFilter={setFilter}
        onReload={() => void reload()}
      />

      <div className={`flex-1 min-h-0 flex ${phone ? "flex-col overflow-y-auto" : ""}`}>
        <div className={`flex flex-col min-w-0 ${phone ? "h-[320px] shrink-0" : "flex-1 min-h-0"}`}>
          {view === "month" ? (
            <MonthGrid
              y={cursor.y}
              m0={cursor.m0}
              days={days}
              today={today}
              selected={selected}
              phone={phone}
              onSelect={pick}
              onLeave={goTo}
            />
          ) : (
            <Agenda days={days} today={today} selected={selected} phone={phone} onSelect={pick} />
          )}
        </div>
        <div
          ref={side}
          className={`border-bb-border ${
            phone
              ? "border-t"
              : "w-[clamp(320px,27vw,480px)] shrink-0 border-l min-h-0 overflow-y-auto"
          }`}
        >
          <DayPanel
            day={selected}
            today={today}
            events={dayEvents}
            hiddenCount={dayHidden}
            theses={theses}
            colors={colors}
            adding={adding}
            onAdd={(d) => {
              setAdding({ ...d, thesisId: d.thesisId || filter.thesisId });
              showPanel();
            }}
            onCancelAdd={() => setAdding(null)}
            onSaved={saved}
            onOpenThesis={onOpenThesis}
            onOpenQuestion={onOpenQuestion}
          />
          <LateList days={late} today={today} onSelect={jump} />
          {/* the agenda is this list already */}
          {view === "month" && (
            <NextList
              days={next}
              today={today}
              empty={near.data ? "ไม่มีเหตุการณ์ตามตัวกรองที่เลือก" : "กำลังอ่าน…"}
              onSelect={jump}
            />
          )}
        </div>
      </div>
    </div>
  );
}
