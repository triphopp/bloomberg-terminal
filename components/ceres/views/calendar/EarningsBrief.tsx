"use client";
import { type ReactNode, useState } from "react";
import type { CalEvent, CalMetric, CompanyGuided, EarningsBrief } from "./types";

/** Rows of the results table before "ดูทั้งหมด": the ones the company puts first. */
const RESULTS_SHOWN = 5;

const VERDICT: Record<string, string> = {
  IN_LINE: "ตามคาด",
  ABOVE: "สูงกว่าคาด",
  BELOW: "ต่ำกว่าคาด",
  OFF: "ไม่ตรงคาด",
};

export function briefStateText(state: NonNullable<CalEvent["brief_state"]>): string {
  return {
    pending: "กำลังอ่านงบจาก SEC และสรุปเป็นไทย — ราวครึ่งนาทีต่อบริษัท",
    waiting: "ยังไม่พบเอกสารงบของวันนี้ใน SEC — จะหาใหม่เอง",
    failed: "สรุปงบรอบล่าสุดไม่สำเร็จ — จะลองใหม่เอง",
    off: "ปิดการสรุปงบอยู่ หรือยังไม่มี key ของ DeepSeek",
  }[state];
}

export function Heading({ children }: { children: ReactNode }) {
  return <div className="mt-1.5 mb-0.5 text-[10px] font-bold text-bb-accent">{children}</div>;
}

/** Where a line comes from: the release's own words, on hover. */
const from = (source: string[]) => source.join("\n");

function Name({ name, basis }: { name: string; basis?: string }) {
  return (
    <>
      {name}
      {basis && <span className="text-[8px] text-bb-text-sec"> {basis}</span>}
    </>
  );
}

const TH = "pb-0.5 pl-1.5 text-right align-bottom font-normal";
const TD = "py-0.5 pl-1.5 text-right align-top font-mono";

function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <table className="w-full border-collapse text-[10px] text-bb-text">
      <thead>
        <tr className="border-b border-bb-border text-[8px] text-bb-text-sec">
          {head.map((h, i) => (
            <th key={h} className={i === 0 ? "pb-0.5 text-left align-bottom font-normal" : TH}>
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

/** The numbers a thesis waits on: what was expected, what came. */
export function MetricTable({ rows }: { rows: CalMetric[] }) {
  return (
    <>
      <Heading>ตัวเลขที่ thesis รอ</Heading>
      <Table head={["ตัวเลข", "คาดไว้", "ออกจริง"]}>
        {rows.map((m) => {
          // "87.0% (55,332 ÷ 63,613)": the figure first, its working under it.
          const [, figure, working] = /^(.*?)\s*(\(.*\))?$/.exec(m.value ?? "") ?? [];
          const off = m.kill || (m.verdict != null && m.verdict !== "IN_LINE");
          return (
            <tr key={`${m.id}|${m.period}`} className="border-b border-bb-border">
              <td className="w-[36%] py-0.5 align-top" title={m.ref ?? undefined}>
                {m.title}
              </td>
              <td className="w-[32%] py-0.5 pl-1.5 text-right align-top text-bb-text-sec">
                {m.expected}
              </td>
              <td className="py-0.5 pl-1.5 text-right align-top">
                {m.value == null ? (
                  <span className="text-bb-text-sec">รอ</span>
                ) : (
                  <>
                    <b className="font-mono">{figure}</b>
                    <span
                      className={`block text-[9px] ${off ? "text-bb-accent" : "text-bb-text-sec"}`}
                    >
                      {m.kill ? "ชนเส้น kill" : (VERDICT[m.verdict ?? ""] ?? "ออกแล้ว")}
                    </span>
                    {working && (
                      <span className="block text-[8px] text-bb-text-sec">{working}</span>
                    )}
                  </>
                )}
              </td>
            </tr>
          );
        })}
      </Table>
    </>
  );
}

/** `ahead` = the period the heading already names; a row for another one says so itself. */
function GuidanceTable({
  rows,
  now,
  ahead,
}: { rows: EarningsBrief["guidance"]; now: string; ahead: string }) {
  return (
    <Table head={["รายการ", "บริษัทคาด", now]}>
      {rows.map((g) => (
        <tr
          key={`${g.name}|${g.basis}|${g.period}|${g.value}`}
          className="border-b border-bb-border"
          title={from(g.source)}
        >
          <td className="py-0.5 align-top">
            <Name name={g.name} basis={g.basis} />
            {g.period && g.period !== ahead && (
              <span className="text-[8px] text-bb-text-sec"> {g.period}</span>
            )}
          </td>
          <td className={TD}>
            <b className={g.value.length <= 18 ? "whitespace-nowrap" : ""}>{g.value}</b>
            {g.also && <span className="block text-[8px] text-bb-text-sec">{g.also}</span>}
          </td>
          <td className={`${TD} text-bb-text-sec`}>{g.now || "–"}</td>
        </tr>
      ))}
    </Table>
  );
}

/** Before the day: what the company said it would report. */
export function Guided({ guided }: { guided: CompanyGuided }) {
  return (
    <>
      <Heading>บริษัทเคยบอกไว้ว่า {guided.period || "ไตรมาสนี้"} จะได้</Heading>
      <GuidanceTable rows={guided.rows} now="ไตรมาสก่อนหน้า" ahead={guided.period} />
      <div className="text-[8px] text-bb-text-sec">
        จากเอกสารงบวันที่ {guided.filed}
        <a href={guided.url} target="_blank" rel="noreferrer" className="ml-1 underline">
          เปิด
        </a>
      </div>
    </>
  );
}

/**
 * An earnings release told in Thai, the most important first: the whole in a few sentences, the
 * numbers a thesis waits on, the results, the guidance, what to follow next. Every line shows on
 * hover the words of the release it rests on (backend/earnings_briefs.py checks them).
 */
export function BriefView({ brief, metrics }: { brief: EarningsBrief; metrics: CalMetric[] }) {
  const [all, setAll] = useState(false);
  const results = all ? brief.results : brief.results.slice(0, RESULTS_SHOWN);
  const more = brief.results.length - RESULTS_SHOWN;
  return (
    <div>
      <Heading>สรุปงบ {brief.period}</Heading>
      <div className="space-y-0.5 text-[11px] text-bb-text">
        {brief.overview.map((r) => (
          <p key={r.th} title={from(r.source)}>
            {r.th}
          </p>
        ))}
      </div>

      {metrics.length > 0 && <MetricTable rows={metrics} />}

      {results.length > 0 && (
        <>
          <Heading>ผลงบ</Heading>
          <Table head={["รายการ", "ออกจริง", "guidance เดิม", "ไตรมาสก่อน", "ปีก่อน"]}>
            {results.map((r) => (
              <tr
                key={`${r.name}|${r.basis}|${r.value}`}
                className="border-b border-bb-border"
                title={from(r.source)}
              >
                <td className="py-0.5 align-top">
                  <Name name={r.name} basis={r.basis} />
                </td>
                <td className={TD}>
                  <b>{r.value}</b>
                </td>
                <td className={TD}>{r.guided || "–"}</td>
                <td className={`${TD} text-bb-text-sec`}>{r.prev || "–"}</td>
                <td className={`${TD} text-bb-text-sec`}>{r.year_ago || "–"}</td>
              </tr>
            ))}
          </Table>
          {more > 0 && (
            <button
              type="button"
              aria-expanded={all}
              onClick={() => setAll(!all)}
              className="text-[9px] text-bb-text-sec hover:opacity-80"
            >
              {all ? "ย่อ" : `ดูอีก ${more} รายการ`}
            </button>
          )}
        </>
      )}

      <Heading>Guidance ที่บริษัทให้ {brief.next_period}</Heading>
      {brief.guidance.length > 0 ? (
        <GuidanceTable rows={brief.guidance} now="ไตรมาสนี้" ahead={brief.next_period} />
      ) : (
        <p className="text-[10px] text-bb-text-sec">
          เอกสารนี้ไม่มี guidance เป็นตัวเลข — บางบริษัทบอกในประชุมนักวิเคราะห์แทน
        </p>
      )}
      {brief.outlook.length > 0 && (
        <ul className="mt-1 list-disc pl-4 text-[10px] text-bb-text">
          {brief.outlook.map((r) => (
            <li key={r.th} title={from(r.source)}>
              {r.th}
            </li>
          ))}
        </ul>
      )}

      {brief.watch.length > 0 && (
        <>
          <Heading>ต้องตามต่อ</Heading>
          <ol className="list-decimal space-y-0.5 pl-4 text-[11px] text-bb-text">
            {brief.watch.map((r) => (
              <li key={r.th} title={from(r.source)}>
                {r.th}
              </li>
            ))}
          </ol>
        </>
      )}

      <div className="mt-1 text-[8px] text-bb-text-sec">
        สรุปโดย AI จากเอกสารที่บริษัทยื่น SEC วันที่ {brief.filed} ตัวเลขตรวจกับเอกสารแล้ว (ชี้ที่บรรทัดเพื่อดูต้นฉบับ)
        <a href={brief.url} target="_blank" rel="noreferrer" className="ml-1 underline">
          เปิดเอกสาร
        </a>
      </div>
    </div>
  );
}
