"use client";

import { useAtom } from "jotai";
import { useEffect } from "react";
import { isRealTimeEnabledAtom } from "../atoms";
import { mktLayoutAtom } from "../atoms/settings";
import {
  DEFAULT_LAYOUT,
  type LayoutSettings,
  PANEL_LABELS,
  loadLayout,
  saveLayout,
  shiftPanel,
  togglePanel,
} from "../lib/mkt-layout";
import { Pref } from "./ChartSection";
import { Heading } from "./controls";

/** The order of MKT's three panels, which are shown, and live prices. Kept in this browser. */
export function LayoutSection() {
  const [layout, setLayout] = useAtom(mktLayoutAtom);
  // MKT may not have been opened yet, and it is what reads the saved layout.
  useEffect(() => setLayout(loadLayout()), [setLayout]);

  const apply = (next: LayoutSettings) => {
    setLayout(next);
    saveLayout(next);
  };
  const last = layout.panelOrder.length - 1;

  return (
    <>
      <Heading>ราคา</Heading>
      <Pref
        of={isRealTimeEnabledAtom}
        label="ราคาสด"
        hint="ปิด = อัปเดตทุก 5 นาที"
        options={[
          [true, "เปิด"],
          [false, "ปิด"],
        ]}
      />
      <Heading>หน้า MKT</Heading>
      <p className="pb-2 text-bb-text-sec">
        ลำดับจากซ้ายไปขวา · ความกว้างลากที่เส้นแบ่งในหน้านั้นได้เลย · จำไว้ในเบราว์เซอร์นี้
      </p>
      {layout.panelOrder.map((id, i) => {
        const shown = !layout.collapsedPanels.includes(id);
        return (
          <div key={id} className="flex items-center gap-4 border-t border-bb-border py-2.5">
            <span className="w-4 text-bb-text-sec">{i + 1}</span>
            <span className={`flex-1 font-bold ${shown ? "text-bb-text" : "text-bb-text-sec"}`}>
              {PANEL_LABELS[id]}
            </span>
            {id !== "chart" && (
              <button
                type="button"
                aria-pressed={shown}
                onClick={() => apply(togglePanel(layout, id))}
                className={shown ? "text-bb-accent" : "text-bb-text-sec"}
              >
                {shown ? "แสดง" : "ซ่อน"}
              </button>
            )}
            <button
              type="button"
              disabled={i === 0}
              aria-label={`ย้าย ${PANEL_LABELS[id]} ไปซ้าย`}
              onClick={() => apply(shiftPanel(layout, id, -1))}
              className="px-1 text-bb-accent disabled:opacity-25"
            >
              ◀
            </button>
            <button
              type="button"
              disabled={i === last}
              aria-label={`ย้าย ${PANEL_LABELS[id]} ไปขวา`}
              onClick={() => apply(shiftPanel(layout, id, 1))}
              className="px-1 text-bb-accent disabled:opacity-25"
            >
              ▶
            </button>
          </div>
        );
      })}
      <div className="border-t border-bb-border pt-3">
        <button type="button" onClick={() => apply(DEFAULT_LAYOUT)} className="text-bb-accent">
          คืนค่าเริ่มต้น
        </button>
      </div>
    </>
  );
}
