"use client";

/**
 * SETTINGS — over any view: the gear in the header, or the command SETTINGS.
 *
 * Two kinds: how the pages look is kept in this browser (LayoutSection, ChartSection),
 * the rest is this machine's (backend/app_settings.py says what, and why the others are
 * not here). A change is saved as it is made; what the backend reads only when it
 * starts waits for the restart at the bottom. What has a form on its own page is not
 * copied here: ElsewhereSection leads to it.
 */

import { useAtom, useAtomValue, useSetAtom } from "jotai";
import { X } from "lucide-react";
import { Fragment, useEffect, useRef } from "react";
import { isDarkModeAtom } from "../atoms";
import { type SettingsSection, settingsAtom } from "../atoms/settings";
import { systemStatusOpenAtom } from "../atoms/system-status";
import { errorText } from "../lib/api";
import { ceresColors } from "../lib/theme-config";
import { GooglePanel } from "../views/calendar/GooglePanel";
import { ChartSection } from "./ChartSection";
import { ElsewhereSection } from "./ElsewhereSection";
import { LayoutSection } from "./LayoutSection";
import { Heading, KeyRow, Setting } from "./controls";
import { useSettings } from "./useSettings";

const SECTIONS: [SettingsSection, string][] = [
  ["layout", "หน้าจอ"],
  ["chart", "กราฟ"],
  ["risk", "กติกาความเสี่ยง"],
  ["alerts", "แจ้งเตือน"],
  ["ai", "AI"],
  ["google", "Google Calendar"],
  ["background", "เก็บข้อมูล"],
  ["data", "แหล่งข้อมูล"],
  ["keys", "API key"],
  ["advanced", "ขั้นสูง"],
  ["elsewhere", "ตั้งที่หน้าอื่น"],
];

/** Said once above a group. */
const INTRO: Partial<Record<SettingsSection, string>> = {
  risk: "ค่าเริ่มต้นไม่ได้มาจากการทดสอบย้อนหลัง · ใช้เฉพาะเครื่องนี้ ถ้าใช้หลายเครื่องต้องตั้งให้ตรงกัน",
  advanced: "ปกติไม่ต้องแก้ · ใช้ตอนหาสาเหตุที่แอปช้าหรือข้อมูลไม่มา",
};

export function SettingsWindow() {
  const [section, setSection] = useAtom(settingsAtom);
  if (!section) return null;
  return <Panel section={section} show={setSection} onClose={() => setSection(null)} />;
}

function Panel({
  section,
  show,
  onClose,
}: { section: SettingsSection; show: (s: SettingsSection) => void; onClose: () => void }) {
  const openStatus = useSetAtom(systemStatusOpenAtom);
  const colors = useAtomValue(isDarkModeAtom) ? ceresColors.dark : ceresColors.light;
  const { query, save, restart, restarting, late } = useSettings();
  const panel = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  // Focus falls back to the page when a pressed button goes away: keys must still
  // not reach the view under the window (number keys switch views).
  useEffect(() => {
    panel.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.target !== document.body) return;
      e.stopPropagation();
      if (e.key === "Escape") closeRef.current();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const data = query.data;
  const group = data?.groups.find((g) => g.id === section);
  const busy = save.isPending || restarting;
  const send = (name: string) => async (value: string) => {
    await save.mutateAsync({ name, value });
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/65 p-4 font-mono text-xs max-md:p-0"
      role="presentation"
      onClick={onClose}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Escape") onClose();
      }}
    >
      <div
        ref={panel}
        // biome-ignore lint/a11y/useSemanticElements: <dialog> brings its own backdrop and focus rules (system-status.tsx)
        role="dialog"
        aria-modal="true"
        aria-label="Settings"
        tabIndex={-1}
        className="touch-form flex h-[min(680px,90dvh)] w-full max-w-4xl flex-col border border-bb-border bg-bb-bg text-bb-text outline-none max-md:h-[100dvh] max-md:border-0 max-md:pb-[env(safe-area-inset-bottom)] max-md:pt-[env(safe-area-inset-top)]"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={() => {}}
      >
        <div className="flex shrink-0 items-center justify-between border-b border-bb-border px-4 py-2.5">
          <span className="font-bold tracking-widest text-bb-accent">SETTINGS</span>
          <button type="button" onClick={onClose} aria-label="ปิด">
            <X className="h-4 w-4 text-bb-text-sec" />
          </button>
        </div>

        <div className="flex min-h-0 flex-1 max-md:flex-col">
          <nav className="flex shrink-0 gap-x-4 border-bb-border max-md:flex-wrap max-md:border-b max-md:px-4 md:w-40 md:flex-col md:border-r md:py-2">
            {SECTIONS.map(([id, label]) => (
              <button
                key={id}
                type="button"
                aria-pressed={section === id}
                onClick={() => show(id)}
                className={`whitespace-nowrap py-1.5 text-left md:px-4 ${
                  section === id
                    ? "font-bold text-bb-accent"
                    : "text-bb-text-sec hover:text-bb-text"
                }`}
              >
                {label}
              </button>
            ))}
          </nav>

          <div
            key={section}
            className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3"
          >
            {section === "layout" ? (
              <LayoutSection />
            ) : section === "chart" ? (
              <ChartSection />
            ) : section === "elsewhere" ? (
              <ElsewhereSection onClose={onClose} />
            ) : !data ? (
              <p className={query.error ? "text-bb-down-soft" : "text-bb-text-sec"}>
                {query.error ? `อ่านการตั้งค่าไม่ได้ — ${errorText(query.error)}` : "กำลังอ่าน…"}
              </p>
            ) : section === "keys" ? (
              <>
                <p className="pb-2 text-bb-text-sec">เก็บไว้ในเครื่องนี้เท่านั้น บันทึกแล้วจะไม่แสดงให้เห็นอีก</p>
                {data.keys.map((k) => (
                  <KeyRow key={k.name} k={k} busy={busy} onSave={send(k.name)} />
                ))}
              </>
            ) : (
              <>
                {INTRO[section] && <p className="pb-3 text-bb-text-sec">{INTRO[section]}</p>}
                {section === "google" && (
                  <div className="pb-4">
                    <GooglePanel colors={colors} size="text-xs [&_button]:text-xs" />
                  </div>
                )}
                {group?.settings.map((s, i) => (
                  <Fragment key={s.name}>
                    {s.head && s.head !== group.settings[i - 1]?.head && (
                      <Heading>{s.head}</Heading>
                    )}
                    <Setting s={s} busy={busy} onSave={send(s.name)} />
                  </Fragment>
                ))}
              </>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-t border-bb-border px-4 py-2 text-[11px] text-bb-text-sec">
          {restarting ? (
            <output className="text-bb-warn">กำลังรีสตาร์ต backend… ปกติไม่ถึงครึ่งนาที</output>
          ) : data && data.pending > 0 ? (
            <>
              <span className="text-bb-warn">รอรีสตาร์ต {data.pending} รายการ</span>
              {data.restart ? (
                <button
                  type="button"
                  disabled={restart.isPending}
                  onClick={() => restart.mutate()}
                  className="font-bold text-bb-accent disabled:opacity-50"
                >
                  รีสตาร์ต backend
                </button>
              ) : (
                <span>backend เปิดจาก terminal ต้องรีสตาร์ตที่นั่น</span>
              )}
            </>
          ) : (
            <span>เปลี่ยนแล้วบันทึกทันที · มีผลเฉพาะเครื่องนี้</span>
          )}
          {restart.error && <span className="text-bb-down-soft">{errorText(restart.error)}</span>}
          {late && !restarting && (
            <span className="text-bb-down-soft">backend ยังไม่กลับมา — ดู logs\backend.log</span>
          )}
          <button
            type="button"
            onClick={() => {
              onClose();
              openStatus(true);
            }}
            className="ml-auto hover:text-bb-text"
          >
            แหล่งราคา · sync ›
          </button>
        </div>
      </div>
    </div>
  );
}
