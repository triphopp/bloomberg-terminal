"use client";
import { useSetAtom } from "jotai";
import { whenText } from "../../alerts/calendar-alert";
import { useOpenCash } from "../../alerts/useOpenCash";
import { settingsAtom } from "../../atoms/settings";
import type { Colors } from "../portfolio/helpers";
import { NOTE_KIND_COLOR, type NoteKind } from "../portfolio/tabs/theses/types";
import { type AddDraft, AddEventForm } from "./AddEventForm";
import { BriefView, Guided, Heading, MetricTable, briefStateText } from "./EarningsBrief";
import { FomcDotPlot } from "./FomcDotPlot";
import { dayTitle, kindLabel } from "./month";
import type { CalCategory, CalEvent, CalForecast, CalThesis } from "./types";

export const CAT_COLOR: Record<CalCategory, string> = {
  MACRO: "#FF8800",
  COMPANY: "#4FA3FF",
  THESIS: "#4ade80",
  PORT: "#a78bfa",
};

export const CAT_LABEL: Record<CalCategory, string> = {
  MACRO: "มหภาค",
  COMPANY: "บริษัท",
  THESIS: "THESIS",
  PORT: "พอร์ต",
};

/** The panel reads top-down from what is the user's own to what is everyone's. */
const SECTIONS: { cat: CalCategory; title: string }[] = [
  { cat: "THESIS", title: "ที่ thesis รออยู่" },
  { cat: "COMPANY", title: "บริษัท — งบ · ปันผล" },
  { cat: "PORT", title: "พอร์ต" },
  { cat: "MACRO", title: "มหภาค" },
];

const VIA: Record<NonNullable<CalThesis["via"]>, string> = {
  note: "โน้ตของ thesis นี้",
  question: "คำถามของ thesis นี้รอวันนี้",
  metric: "ตัวเลขที่ thesis นี้ติดตาม",
  symbol: "symbol เดียวกัน",
};

export type OpenThesis = (thesisId: string, sub: "thesis" | "notes", noteId?: string) => void;
export type OpenQuestion = (thesisId: string | null, questionId: string) => void;

/** What the figures were expected to print, and who said so. Before the day it is the
 *  number itself; after it, how far the print landed from it. */
function Expected({ e }: { e: CalEvent }) {
  const rows = e.forecast ?? [];
  if (rows.length === 0) {
    const why =
      e.forecast_note === "revision"
        ? "ปรับตัวเลขของงวดที่ออกไปแล้ว — ไม่มีค่าคาดการณ์"
        : e.forecast_note === "not_started"
          ? "ค่าคาดการณ์ของงวดนี้ยังไม่เริ่ม"
          : null;
    return why ? <div className="text-[8px] text-bb-text-sec">{why}</div> : null;
  }
  const printed = (e.actual?.length ?? 0) > 0;
  const from: CalForecast = rows[0];
  return (
    <>
      {rows.map((f) => (
        <FigureRow
          key={f.series}
          label={`${printed ? "คาดไว้" : "คาด"} ${f.label}`}
          sub={[
            f.surprise_text ? `ออกจริงต่าง ${f.surprise_text}` : f.period,
            f.miss_text ? `ปกติพลาด ±${f.miss_text}` : "",
          ]
            .filter(Boolean)
            .join(" · ")}
          value={f.text}
          prev={printed ? null : f.prev_text}
          expected
        />
      ))}
      <div className="text-[8px] text-bb-text-sec">
        คาดการณ์จากแบบจำลอง {from.source} ณ {from.as_of} (ไม่ใช่ consensus นักวิเคราะห์)
        <a href={from.source_url} target="_blank" rel="noreferrer" className="ml-1 underline">
          เปิด
        </a>
      </div>
    </>
  );
}

/** One figure: what it is on the left; the number, the one before it under it, on the right. */
function FigureRow({
  label,
  sub,
  value,
  prev,
  expected,
}: {
  label: string;
  sub: string;
  value: string;
  prev: string | null;
  expected?: boolean;
}) {
  return (
    <div className="flex items-baseline gap-2">
      <span className="flex-1 min-w-0 text-[9px] text-bb-text-sec">
        {label} <span className="text-[8px] opacity-75">{sub}</span>
      </span>
      <span className="shrink-0 max-w-[45%] text-right font-mono">
        <span
          className={`block font-bold text-[10px] ${expected ? "text-bb-accent" : "text-bb-text"}`}
        >
          {value}
        </span>
        {prev && <span className="block text-[8px] text-bb-text-sec">ก่อน {prev}</span>}
      </span>
    </div>
  );
}

function EventRow({
  e,
  colors,
  onOpenThesis,
  onOpenQuestion,
  onAdd,
}: {
  e: CalEvent;
  colors: Colors;
  onOpenThesis: OpenThesis;
  onOpenQuestion: OpenQuestion;
  onAdd: (d: AddDraft) => void;
}) {
  const dim = { color: colors.textSecondary };
  const color = CAT_COLOR[e.category];
  const onDate = e.ref?.type === "question_date" ? e.ref : null;
  const waits = onDate?.metrics ?? [];
  const questions = onDate?.questions ?? [];
  const note = onDate?.note;
  // What a question date holds is laid out below, piece by piece; `detail` is the same in one line.
  const own = onDate != null;
  const noteId = e.ref?.type === "note" ? e.ref.id : undefined;
  const tagColor =
    e.kind === "NOTE" && e.tag ? (NOTE_KIND_COLOR[e.tag as NoteKind] ?? color) : color;
  // A macro or company date becomes a thesis's own by writing a dated note there.
  const canTie = e.ref == null;
  const openCash = useOpenCash();
  const openSettings = useSetAtom(settingsAtom);
  const loanId = e.ref?.type === "loan" ? e.ref.id : null;

  return (
    <div
      className="px-2 py-1 border-b leading-normal"
      style={{
        borderColor: colors.border,
        background: e.due ? "#0a1628" : "transparent",
        // A summary is there to be read: never dimmed.
        opacity: e.done && !e.brief ? 0.75 : 1,
      }}
    >
      <div className="flex items-baseline gap-1.5 flex-wrap">
        <span className="text-[8px] font-bold" style={{ color: tagColor }}>
          {e.kind === "NOTE" || e.kind === "QDATE"
            ? (e.tag ?? kindLabel(e.kind))
            : kindLabel(e.kind)}
        </span>
        {e.symbol && (
          <span className="font-mono font-bold text-[10px]" style={{ color: colors.accent }}>
            {e.symbol}
          </span>
        )}
        <span className="text-[10px] font-bold" style={{ color: colors.text }}>
          {e.title}
        </span>
        {e.impact === "high" && (
          <span className="text-[8px] font-bold" style={{ color: "#FF8800" }}>
            HIGH
          </span>
        )}
        {e.estimated && (
          <span
            className="text-[8px]"
            style={{ color: "#fbbf24" }}
            title="ยังไม่มีการประกาศวันนี้ — เป็นช่วงวัน กฎปฏิทิน หรือประมาณจากรอบก่อน"
          >
            ≈ วันประมาณ
          </span>
        )}
        {e.due && (
          <span className="text-[8px] font-bold" style={{ color: "#60a5fa" }}>
            ถึงวันแล้ว ยังไม่ได้ตรวจ
          </span>
        )}
        {e.done && (
          <span className="text-[8px]" style={dim}>
            ผ่านแล้ว
          </span>
        )}
      </div>

      {e.actual && e.actual.length > 0 ? (
        <>
          {e.kind === "FOMC" && <FomcDotPlot actual={e.actual} colors={colors} />}
          {e.actual.map((a) => (
            <FigureRow
              key={a.series}
              label={a.label}
              sub={a.period}
              value={a.text}
              prev={a.prev_text}
            />
          ))}
          <Expected e={e} />
        </>
      ) : (
        <>
          {e.actual && e.days_until <= 0 && (
            <div className="text-[8px]" style={{ color: "#fbbf24" }}>
              {e.kind === "FOMC"
                ? "ยังไม่ได้อ่านแถลงการณ์จาก federalreserve.gov — ประกาศ 14:00 ET (ราว 02:00 เวลาไทยของวันถัดไป) แล้วจะดึงซ้ำทุก 15 นาที"
                : "ยังไม่มีตัวเลขบน FRED — FRED รับตัวเลขหลังหน่วยงานประกาศ (บางชุด เช่น UMich ช้าเป็นเดือน)"}
            </div>
          )}
          <Expected e={e} />
          {e.detail && !own && (
            <div className="text-[9px]" style={{ color: colors.text }}>
              {/* the expected figures are already above */}
              {e.forecast?.length
                ? e.detail.slice(Math.max(0, e.detail.indexOf("FRED release")))
                : e.detail}
            </div>
          )}
        </>
      )}

      {e.brief_state && (
        <div className="text-[9px] text-bb-text-sec">
          {briefStateText(e.brief_state)}
          {e.brief_state === "off" && (
            <button
              type="button"
              onClick={() => openSettings("ai")}
              className="ml-1.5 text-bb-accent"
            >
              เปิดใน SETTINGS ›
            </button>
          )}
        </div>
      )}
      {e.brief && <BriefView brief={e.brief} metrics={waits} />}
      {!e.brief && waits.length > 0 && <MetricTable rows={waits} />}
      {e.guided && <Guided guided={e.guided} />}
      {note?.lead && <p className="mt-1 text-[10px] text-bb-text">{note.lead}</p>}
      {note && note.reads.length > 0 && (
        <>
          <Heading>อ่านอะไรในวันนั้น</Heading>
          <ul className="list-disc pl-4 text-[10px] text-bb-text">
            {note.reads.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        </>
      )}

      {questions.length > 0 && <Heading>คำถามที่รอคำตอบ</Heading>}
      {questions.map((q) => (
        <button
          type="button"
          key={q.id}
          onClick={() => onOpenQuestion(q.thesis_id, q.id)}
          className="block text-left w-full text-[10px] mb-0.5 hover:opacity-80"
          title="เปิดคำถามนี้ใน QUESTIONS"
        >
          <span className="font-mono" style={{ color: "#a78bfa" }}>
            {q.ref}
          </span>{" "}
          <span style={{ color: colors.text }}>{q.title}</span>
          <span style={dim}> →</span>
          {q.reads && (
            <span className="block pl-3" style={dim}>
              ดู: {q.reads}
            </span>
          )}
        </button>
      ))}

      <div className="mt-1 flex gap-x-3 flex-wrap items-baseline">
        {e.source && (
          <span
            className="text-[8px] text-bb-text-sec"
            title={
              e.actual?.length && e.detail.includes("FRED release")
                ? e.detail.slice(e.detail.indexOf("FRED release"))
                : undefined
            }
          >
            ที่มา: {e.source}
            {e.source_url && (
              <a href={e.source_url} target="_blank" rel="noreferrer" className="ml-1 underline">
                เปิด
              </a>
            )}
          </span>
        )}
        {e.theses.map((t) => (
          <button
            type="button"
            key={t.id}
            onClick={() => onOpenThesis(t.id, noteId ? "notes" : "thesis", noteId)}
            className="text-[9px] font-bold hover:opacity-80"
            style={{ color: CAT_COLOR.THESIS }}
            title={`เปิด thesis — ${t.title}${t.via ? ` (${VIA[t.via]})` : ""}`}
          >
            thesis {t.symbol} →
          </button>
        ))}
        {loanId && (
          <button
            type="button"
            onClick={() => openCash(loanId)}
            className="text-[9px] font-bold text-bb-accent hover:opacity-80"
            title="เปิดเงินกู้ก้อนนี้ใน PORT → CASH"
          >
            เปิดเงินกู้ →
          </button>
        )}
        {canTie && (
          <button
            type="button"
            onClick={() =>
              onAdd({
                date: e.date,
                title: e.category === "MACRO" ? e.title : `${e.symbol ?? ""} ${e.title}`.trim(),
                thesisId: e.theses[0]?.id ?? "",
              })
            }
            className="text-[9px] hover:opacity-80"
            style={dim}
            title="เขียนโน้ตลงวันนี้ใน thesis ที่เลือก — เหตุการณ์นี้กับ thesis จะอยู่ใต้วันเดียวกัน"
          >
            + ผูกกับ thesis
          </button>
        )}
      </div>
    </div>
  );
}

/** Everything on one day, the user's own first, and the way to add to it. */
export function DayPanel({
  day,
  today,
  events,
  hiddenCount,
  theses,
  colors,
  adding,
  onAdd,
  onCancelAdd,
  onSaved,
  onOpenThesis,
  onOpenQuestion,
}: {
  day: string;
  today: string;
  /** This day's events after the filter. */
  events: CalEvent[];
  /** How many more this day has that the filter is hiding. */
  hiddenCount: number;
  theses: CalThesis[];
  colors: Colors;
  adding: AddDraft | null;
  onAdd: (d: AddDraft) => void;
  onCancelAdd: () => void;
  onSaved: (date: string) => void;
  onOpenThesis: OpenThesis;
  onOpenQuestion: OpenQuestion;
}) {
  const dim = { color: colors.textSecondary };
  return (
    <div>
      <div className="sticky top-0 z-10 bg-bb-bg px-2 py-1 border-b border-bb-border flex items-baseline gap-2 flex-wrap">
        <span className="text-[11px] font-bold" style={{ color: colors.text }}>
          {dayTitle(day)}
        </span>
        <span className="text-[9px]" style={{ color: day === today ? colors.accent : dim.color }}>
          {whenText(day, today)}
        </span>
        <button
          type="button"
          onClick={() => onAdd({ date: day, title: "", thesisId: "" })}
          className="ml-auto text-[9px] font-bold hover:opacity-80"
          style={{ color: colors.accent }}
        >
          + เพิ่มเหตุการณ์
        </button>
      </div>

      <div>
        {adding && (
          <div className="p-2 border-b" style={{ borderColor: colors.border }}>
            <AddEventForm
              // A different event tied, or another day picked: start the form over.
              key={`${adding.date}|${adding.title}|${adding.thesisId}`}
              initial={adding}
              theses={theses}
              colors={colors}
              onSaved={onSaved}
              onCancel={onCancelAdd}
            />
          </div>
        )}

        {SECTIONS.map(({ cat, title }) => {
          const rows = events.filter((e) => e.category === cat);
          if (rows.length === 0) return null;
          return (
            <div key={cat}>
              <div
                className="px-2 py-0.5 text-[8px] font-bold tracking-widest border-b"
                style={{ borderColor: colors.border, color: CAT_COLOR[cat], background: "#080808" }}
              >
                {title} ({rows.length})
              </div>
              {rows.map((e) => (
                <EventRow
                  key={e.id}
                  e={e}
                  colors={colors}
                  onOpenThesis={onOpenThesis}
                  onOpenQuestion={onOpenQuestion}
                  onAdd={onAdd}
                />
              ))}
            </div>
          );
        })}

        {events.length === 0 && !adding && (
          <div className="px-2 py-1.5 text-[9px]" style={dim}>
            ไม่มีเหตุการณ์วันนี้{hiddenCount > 0 ? "ตามตัวกรองที่เลือก" : ""}
          </div>
        )}
        {hiddenCount > 0 && (
          <div className="px-2 py-1 text-[8px]" style={dim}>
            ตัวกรองซ่อนอยู่อีก {hiddenCount} รายการของวันนี้
          </div>
        )}
      </div>
    </div>
  );
}
