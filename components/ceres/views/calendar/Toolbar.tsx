"use client";
import { type ReactNode, useEffect, useRef, useState } from "react";
import type { Colors } from "../portfolio/helpers";
import { CAT_COLOR, CAT_LABEL } from "./DayPanel";
import { GooglePanel, useGcalStatus } from "./GooglePanel";
import {
  CATEGORIES,
  type CalFilter,
  FILTER_DEFAULT,
  kindLabel,
  matchesScope,
  monthTitle,
  toggleCategory,
} from "./month";
import type { Notice } from "./notices";
import type { CalEvent, CalThesis } from "./types";

export type ViewMode = "month" | "agenda";

const chip = "text-[9px] px-1.5 py-1 font-bold whitespace-nowrap hover:opacity-80";
const onOff = (active: boolean) => (active ? "text-bb-accent" : "text-bb-text-sec");
const Sep = () => <span className="max-md:hidden text-bb-text-off">│</span>;

/** A toolbar button that opens a small window under itself; Esc or a click outside shuts it. */
function Drop({
  label,
  name,
  className,
  title,
  children,
}: {
  label: ReactNode;
  name: string;
  className: string;
  title?: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Esc shuts this window; it must not also leave the view.
      e.stopPropagation();
      setOpen(false);
    };
    const onDown = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [open]);
  return (
    <div ref={box} className="md:relative">
      <button
        type="button"
        aria-expanded={open}
        aria-pressed={open}
        className={`${chip} flex items-center gap-1 ${className}`}
        title={title}
        onClick={() => setOpen((v) => !v)}
      >
        {label}
      </button>
      {open && (
        <section
          aria-label={name}
          className="absolute z-40 max-md:inset-x-1 md:right-0 md:top-full md:w-[440px] max-h-[70vh] overflow-y-auto border border-bb-border-mid bg-bb-surface p-2"
        >
          {children}
        </section>
      )}
    </div>
  );
}

/** Every kind in the window under its category, with its full name — click to hide or show. */
function FilterPanel({
  events,
  filter,
  setFilter,
}: {
  events: CalEvent[];
  filter: CalFilter;
  setFilter: (f: (old: CalFilter) => CalFilter) => void;
}) {
  const scoped = events.filter((e) => matchesScope(e, filter));
  const option = (key: "linkedOnly" | "lowImpact", text: string, hint: string) => (
    <button
      type="button"
      aria-pressed={filter[key]}
      className={`block w-full text-left text-[9px] py-0.5 ${onOff(filter[key])}`}
      onClick={() => setFilter((f) => ({ ...f, [key]: !f[key] }))}
    >
      <span className="inline-block w-4 font-mono">{filter[key] ? "✓" : "·"}</span>
      {text} <span className="text-[8px] text-bb-text-sec">{hint}</span>
    </button>
  );
  return (
    <>
      {option("linkedOnly", "เฉพาะที่ผูกกับ thesis", "")}
      {option("lowImpact", "รวมตัวเลขรายสัปดาห์", "ผลกระทบต่ำ เช่น jobless claims, EIA")}
      {CATEGORIES.map((c) => {
        const kinds = new Map<string, { n: number; title: string }>();
        for (const e of scoped) {
          if (e.category !== c) continue;
          const seen = kinds.get(e.kind);
          if (seen) seen.n += 1;
          // A macro code says little by itself: its release name goes beside it.
          else kinds.set(e.kind, { n: 1, title: c === "MACRO" && !e.tag ? e.title : "" });
        }
        if (kinds.size === 0) return null;
        return (
          <div key={c} className="mt-2 border-t border-bb-border-mid pt-1">
            <div className="text-[8px] font-bold" style={{ color: CAT_COLOR[c] }}>
              {CAT_LABEL[c]}
            </div>
            <div className="grid grid-cols-2 gap-x-3">
              {[...kinds].map(([kind, { n, title }]) => {
                const shown = !filter.hiddenKinds.includes(kind);
                return (
                  <button
                    type="button"
                    key={kind}
                    aria-pressed={shown}
                    title={title || undefined}
                    className={`min-w-0 flex items-baseline gap-1 text-left text-[8px] hover:opacity-80 ${
                      shown ? "text-bb-text" : "text-bb-text-dim line-through"
                    }`}
                    onClick={() =>
                      setFilter((f) => ({
                        ...f,
                        hiddenKinds: shown
                          ? [...f.hiddenKinds, kind]
                          : f.hiddenKinds.filter((k) => k !== kind),
                      }))
                    }
                  >
                    <span className="shrink-0">{kindLabel(kind)}</span>
                    <span className="flex-1 truncate text-bb-text-sec">
                      {title !== kind ? title : ""}
                    </span>
                    <span className="shrink-0 font-mono text-bb-text-sec">{n}</span>
                  </button>
                );
              })}
            </div>
          </div>
        );
      })}
    </>
  );
}

const NOTICE_TONE: Record<Notice["level"], string> = {
  error: "text-bb-down-soft",
  warn: "text-bb-warn",
  loading: "text-bb-text-sec",
  info: "text-bb-text-sec",
};

/** One word for the state of the sources: the worst thing they have to say. */
function noticeLabel(notices: Notice[]): string {
  const bad = notices.filter((n) => n.level === "error" || n.level === "warn").length;
  if (bad) return `⚠ ข้อมูลอาจไม่ครบ ${bad}`;
  return notices[0].level === "loading" ? "กำลังอ่าน…" : "ⓘ";
}

/** CAL's one row of controls: where, how, what — then sources, Google, reload. */
export function Toolbar({
  cursor,
  view,
  filter,
  events,
  theses,
  notices,
  isFetching,
  colors,
  onMove,
  onToday,
  setView,
  setFilter,
  onReload,
}: {
  cursor: { y: number; m0: number };
  view: ViewMode;
  filter: CalFilter;
  /** Every event of the window, before the filter. */
  events: CalEvent[];
  theses: CalThesis[];
  notices: Notice[];
  isFetching: boolean;
  colors: Colors;
  onMove: (delta: number) => void;
  onToday: () => void;
  setView: (v: ViewMode) => void;
  setFilter: (f: (old: CalFilter) => CalFilter) => void;
  onReload: () => void;
}) {
  const { data: gcal } = useGcalStatus(false);
  // What each category would show, whichever categories are picked now.
  const open = { ...filter, categories: [] };
  const count = (c: string) =>
    events.filter(
      (e) => e.category === c && matchesScope(e, open) && !filter.hiddenKinds.includes(e.kind)
    ).length;
  const changed = filter.hiddenKinds.length + Number(filter.linkedOnly) + Number(filter.lowImpact);
  const narrowed = changed > 0 || filter.categories.length > 0 || filter.thesisId !== "";

  return (
    <div className="relative shrink-0 flex items-center flex-wrap px-1 border-b border-bb-border">
      <button
        type="button"
        className={`${chip} text-bb-text-sec`}
        onClick={() => onMove(-1)}
        title="เดือนก่อน"
      >
        ◀
      </button>
      <span className="text-[11px] font-bold min-w-[116px] text-center text-bb-text">
        {monthTitle(cursor.y, cursor.m0)}
      </span>
      <button
        type="button"
        className={`${chip} text-bb-text-sec`}
        onClick={() => onMove(1)}
        title="เดือนถัดไป"
      >
        ▶
      </button>
      <button type="button" className={`${chip} text-bb-accent`} onClick={onToday}>
        วันนี้
      </button>
      <Sep />
      {(
        [
          ["month", "เดือน"],
          ["agenda", "รายการ"],
        ] as const
      ).map(([id, text]) => (
        <button
          type="button"
          key={id}
          aria-pressed={view === id}
          className={`${chip} ${onOff(view === id)}`}
          onClick={() => setView(id)}
        >
          {text}
        </button>
      ))}
      <Sep />
      <button
        type="button"
        aria-pressed={filter.categories.length === 0}
        className={`${chip} ${onOff(filter.categories.length === 0)}`}
        onClick={() => setFilter((f) => ({ ...f, categories: [] }))}
      >
        ทั้งหมด
      </button>
      {CATEGORIES.map((c) => {
        const active = filter.categories.includes(c);
        const all = filter.categories.length === 0;
        return (
          <button
            type="button"
            key={c}
            aria-pressed={active}
            className={`${chip} flex items-center gap-1 ${
              active ? "text-bb-text" : all ? "text-bb-text-sec" : "text-bb-text-dim"
            }`}
            onClick={() =>
              setFilter((f) => ({ ...f, categories: toggleCategory(f.categories, c) }))
            }
          >
            <span className="h-1.5 w-1.5 rounded-full" style={{ background: CAT_COLOR[c] }} />
            {CAT_LABEL[c]}
            <span className="font-mono font-normal text-[8px]">{count(c)}</span>
          </button>
        );
      })}
      <Sep />
      <select
        value={filter.thesisId}
        onChange={(e) => setFilter((f) => ({ ...f, thesisId: e.target.value }))}
        aria-label="กรองตาม thesis"
        className={`mx-1 bg-bb-surface-deep px-1 py-0.5 text-[9px] outline-none w-[124px] ${onOff(filter.thesisId !== "")}`}
      >
        <option value="">ทุก thesis</option>
        {theses.map((t) => (
          <option key={t.id} value={t.id}>
            {t.symbol} — {t.title}
          </option>
        ))}
      </select>
      <Drop
        name="ตัวกรอง"
        className={onOff(changed > 0)}
        label={changed > 0 ? `ตัวกรอง (${changed}) ▾` : "ตัวกรอง ▾"}
        title="เลือกชนิดเหตุการณ์ที่จะแสดง"
      >
        <FilterPanel events={events} filter={filter} setFilter={setFilter} />
      </Drop>
      {narrowed && (
        <button
          type="button"
          className={`${chip} text-bb-accent`}
          title="แสดงทุกหมวด ทุกชนิด ทุก thesis"
          onClick={() => setFilter(() => FILTER_DEFAULT)}
        >
          ล้าง
        </button>
      )}
      <span className="flex-1" />
      {notices.length > 0 && (
        <Drop
          name="สถานะแหล่งข้อมูล"
          className={NOTICE_TONE[notices[0].level]}
          label={noticeLabel(notices)}
          title="สถานะแหล่งข้อมูลของปฏิทิน"
        >
          {notices.map((n) => (
            <p key={n.text} className={`py-0.5 text-[8px] ${NOTICE_TONE[n.level]}`} title={n.title}>
              {n.text}
            </p>
          ))}
        </Drop>
      )}
      <Drop
        name="Google Calendar"
        className="text-bb-text-sec"
        title={gcal?.connected ? "เชื่อม Google Calendar แล้ว — ตั้งค่า" : "ส่งปฏิทินนี้ขึ้น Google Calendar"}
        label={
          <>
            {gcal?.connected && (
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  gcal.last_sync && !gcal.last_sync.ok ? "bg-bb-down-soft" : "bg-bb-up-soft"
                }`}
              />
            )}
            GOOGLE ▾
          </>
        }
      >
        <GooglePanel colors={colors} />
      </Drop>
      <button
        type="button"
        className={`${chip} text-bb-text-sec`}
        disabled={isFetching}
        title="อ่านวันงบ/ปันผลจาก Yahoo ใหม่ทั้งหมด"
        onClick={onReload}
      >
        {isFetching ? "…" : "↻"}
      </button>
    </div>
  );
}
