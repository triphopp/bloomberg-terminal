import type { CalSources } from "./types";

/** error = nothing new is coming in · warn = something may be missing from the grid ·
 *  loading = still being read · info = how far a source reaches. */
export interface Notice {
  level: "error" | "warn" | "loading" | "info";
  text: string;
  title?: string;
}

/** What the sources of the calendar say about themselves, the worst first. */
export function calendarNotices(src: CalSources | undefined, isError: boolean): Notice[] {
  const out: Notice[] = [];
  const add = (level: Notice["level"], text: string, title?: string) =>
    out.push({ level, text, title });

  if (isError) add("error", "backend ไม่ตอบ — แสดงข้อมูลล่าสุดที่มี");
  for (const [key, label] of [
    ["notes", "โน้ตของ thesis"],
    ["dates", "ปฏิทินคำถาม"],
    ["port", "วันของพอร์ต"],
  ] as const)
    if (src?.[key] && !src[key]?.ok) add("error", `อ่าน${label}ไม่ได้ (${src[key]?.error ?? "?"})`);

  const failed = Object.keys(src?.company?.failed ?? {});
  if (failed.length)
    add(
      "warn",
      `Yahoo อ่านไม่ได้ ${failed.length} บริษัท: ${failed.slice(0, 6).join(", ")}${failed.length > 6 ? "…" : ""} — แสดงวันล่าสุดที่เคยอ่านได้ ลองใหม่เอง`,
      failed.join(", ")
    );
  const macro = src?.macro;
  if (macro && macro.releases_ok === false)
    add(
      "warn",
      `FRED ไม่ตอบ — ${Object.keys(macro.failed ?? {}).length || "บาง"} release ยังไม่มีวัน ลองใหม่เอง`,
      Object.entries(macro.failed ?? {})
        .map(([k, v]) => `${k} ${v}`)
        .join(", ")
    );
  if (macro?.fomc_missing)
    add("warn", `FOMC ใส่ไว้ถึง ${macro.fomc_through} — หลังจากนั้น "ไม่มี FOMC" แปลว่ายังไม่ได้ใส่`);
  if (macro && !macro.fed_speakers_pending && macro.fed_speakers_ok === false)
    add(
      "warn",
      `federalreserve.gov ไม่ตอบ (${macro.fed_speakers_error ?? "?"}) — ตารางผู้พูดของเฟดอาจขาด ลองใหม่เอง`
    );

  if (src?.company?.pending.length)
    add(
      "loading",
      `กำลังอ่านวันงบ/ปันผล ${src.company.loaded}/${src.company.symbols} บริษัท…`,
      src.company.pending.join(", ")
    );
  if (macro?.pending?.length)
    add(
      "loading",
      `กำลังอ่านวันประกาศตัวเลขจาก FRED — เหลือ ${macro.pending.length} รายการ…`,
      macro.pending.join(", ")
    );
  if (src?.briefs && !src.briefs.ok)
    add("warn", `อ่านสรุปงบไม่ได้ (${src.briefs.error ?? "?"}) — วันงบยังแสดงครบ`);
  if (src?.briefs?.pending?.length)
    add(
      "loading",
      `กำลังอ่านงบและ guidance จาก SEC — เหลือ ${src.briefs.pending.length} บริษัท…`,
      src.briefs.pending.join(", ")
    );
  if (macro?.fed_speakers_pending) add("loading", "กำลังอ่านตารางผู้พูดของเฟดจาก federalreserve.gov…");

  if (macro?.fed_speakers_missing)
    add(
      "info",
      `เฟดประกาศผู้พูดล่วงหน้า 1–3 สัปดาห์ — ลงไว้ถึง ${macro.fed_speakers_through} หลังจากนั้น "ไม่มีใครพูด" แปลว่ายังไม่ประกาศ (ประธานเฟดสาขา 12 แห่งไม่อยู่ในตารางนี้)`
    );
  return out;
}
