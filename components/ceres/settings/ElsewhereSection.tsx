"use client";

import { useSetAtom } from "jotai";
import { type ReactNode, startTransition } from "react";
import { useOpenRisk } from "../alerts/useOpenRisk";
import { openAskSettingsAtom } from "../ask";
import { currentViewAtom, portfolioTabRequestAtom } from "../atoms";
import { systemStatusOpenAtom } from "../atoms/system-status";
import { Heading, Row } from "./controls";

/** What is changed on the page it belongs to, beside what it changes. */
export function ElsewhereSection({ onClose }: { onClose: () => void }) {
  const setView = useSetAtom(currentViewAtom);
  const requestTab = useSetAtom(portfolioTabRequestAtom);
  const openAsk = useSetAtom(openAskSettingsAtom);
  const openStatus = useSetAtom(systemStatusOpenAtom);
  const openRisk = useOpenRisk();
  const view = (id: "market" | "news") => () => startTransition(() => setView(id));

  const row = (label: string, hint: ReactNode, open: () => void) => (
    <Row label={label} hint={hint}>
      <button
        type="button"
        onClick={() => {
          onClose();
          open();
        }}
        className="font-bold text-bb-accent"
      >
        ไปที่นั่น ›
      </button>
    </Row>
  );

  return (
    <>
      <Heading>ปรับในหน้าของมันเอง</Heading>
      {row("เตือนราคาและ indicator ของหุ้นแต่ละตัว", "MKT → คลิกขวาที่ชื่อหุ้น", view("market"))}
      {row("หุ้นและหมวดใน MARKET MONITOR", "MKT → ✎ ที่หัวกระดาน", view("market"))}
      {row("แหล่งข่าว หัวข้อข่าว และธีมที่ไม่เอา", "NEWS → WATCHLIST และ MACRO", view("news"))}
      {row("เจ้าและรุ่นของ AI ที่ตอบใน ASK", "ASK → MODEL", () => openAsk())}
      {row("Margin ของแต่ละบัญชี", "PORT → RISK", openRisk)}
      {row("ธีมใน ROTATION", "PORT → ANALYTICS → จัดธีม", () =>
        startTransition(() => {
          requestTab("analytics");
          setView("portfolio");
        })
      )}
      {row("แหล่งราคา และการ sync ระหว่างเครื่อง", "STATUS", () => openStatus(true))}

      <Heading>ไอคอน ceres ที่มุมจอ Windows</Heading>
      <Row label="เปิดเองเมื่อเข้า Windows" hint="คลิกขวา → Run at Windows start-up" />
      <Row label="อัปเดตรายชื่อหุ้นเดี๋ยวนี้" hint="คลิกขวา → Update symbol list now" />
    </>
  );
}
