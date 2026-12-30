"use client";

import { type WritableAtom, atom, useAtom } from "jotai";
import {
  chartOILinesAtom,
  chartOIMaxDteAtom,
  chartOISdAtom,
  chartOIStyleAtom,
  chartRegressionOptsAtom,
  chartRsiScaleAtom,
  chartShowOptionLevelsAtom,
  chartShowProxyLevelsAtom,
  chartTypeAtom,
  chartVPConfigAtom,
  chartValuationModeAtom,
  chartWindowUnitAtom,
} from "../atoms";
import { RSI_SCALE_MODES } from "../chart/indicators/rsiScale";
import { vpMode } from "../chart/indicators/volume-profile";
import type { VPMode } from "../chart/vp-profile";
import { VALUATION_MODES } from "../lib/valuation";
import { Heading, Options, Row } from "./controls";

const SHOWN = [
  [true, "แสดง"],
  [false, "ซ่อน"],
] as const;

const VP_MODES: readonly (readonly [VPMode, string])[] = [
  ["volume", "volume"],
  ["delta", "ใครชนะ (Δ)"],
  ["sides", "ฝั่งซื้อ / ขาย (B/S)"],
  ["off", "นอกตลาด (OFF)"],
];

/** One field of an atom that holds several, as an atom of its own. */
function field<O extends object, K extends keyof O>(
  whole: WritableAtom<O, [O], void>,
  key: K
): WritableAtom<O[K], [O[K]], void> {
  return atom(
    (get) => get(whole)[key],
    (get, set, value: O[K]) => set(whole, { ...get(whole), [key]: value })
  );
}

// A config saved before the modes has none, and the chart decides (vpMode).
const vpShows = atom(
  (get) => vpMode(get(chartVPConfigAtom)),
  (get, set, mode: VPMode) => set(chartVPConfigAtom, { ...get(chartVPConfigAtom), mode })
);
const vpNaked = field(chartVPConfigAtom, "showNakedPoc");
const vpNodes = field(chartVPConfigAtom, "showHvnLvn");
const rsiMode = field(chartRsiScaleAtom, "mode");
const rsiBasis = field(chartRsiScaleAtom, "basis");
const rsiOnPrice = field(chartRsiScaleAtom, "projectToPricePane");
const regMode = field(chartRegressionOptsAtom, "mode");
const regExtend = field(chartRegressionOptsAtom, "extend");

/** A choice kept in this browser. */
export function Pref<T extends string | number | boolean>({
  of,
  label,
  hint,
  options,
}: {
  of: WritableAtom<T, [T], void>;
  label: string;
  hint?: string;
  options: readonly (readonly [T, string])[];
}) {
  const [value, set] = useAtom(of);
  return (
    <Row label={label} hint={hint}>
      <Options label={label} options={options} value={value} onPick={set} />
    </Row>
  );
}

/** What the chart's own buttons start from. The same values: a change shows on an open chart at once. */
export function ChartSection() {
  return (
    <>
      <p className="pb-3 text-bb-text-sec">
        ใช้กับทุกกราฟ เห็นผลทันที · จำไว้ในเบราว์เซอร์นี้ · เปิดปิดเครื่องมือแต่ละตัวที่ปุ่มบนกราฟ
      </p>
      <Heading>กราฟ</Heading>
      <Pref
        of={chartTypeAtom}
        label="แบบกราฟ"
        options={[
          ["candle", "แท่งเทียน"],
          ["area", "เส้น"],
        ]}
      />
      <Pref
        of={chartWindowUnitAtom}
        label="ช่วงเวลาของ indicator นับเป็น"
        hint="วัน = ค่าเทียบกันได้ทุก timeframe"
        options={[
          ["bars", "แท่ง"],
          ["days", "วัน"],
        ]}
      />
      <Pref
        of={chartShowOptionLevelsAtom}
        label="เส้น option ที่ถืออยู่"
        hint="strike และจุดคุ้มทุน (K/BE)"
        options={SHOWN}
      />
      <Pref
        of={chartShowProxyLevelsAtom}
        label="open interest ของ GLD บนกราฟทองคำ"
        hint="เฉพาะ GC=F"
        options={SHOWN}
      />
      <Pref
        of={chartValuationModeAtom}
        label="แถบมูลค่า (P/E) แสดง"
        options={VALUATION_MODES.map((m) => [m.id, m.label] as const)}
      />

      <Heading>Open interest (OI)</Heading>
      <Pref
        of={chartOIMaxDteAtom}
        label="นับ option ที่หมดอายุภายใน"
        options={[
          [7, "7 วัน"],
          [30, "30"],
          [60, "60"],
          [180, "180"],
          [3650, "ทั้งหมด"],
        ]}
      />
      <Pref
        of={chartOIStyleAtom}
        label="ขนาดแถบ"
        options={[
          ["wide", "กว้าง มีตัวเลข"],
          ["slim", "แคบ"],
        ]}
      />
      <Pref of={chartOILinesAtom} label="เส้น MAX · C · P ข้ามกราฟ" options={SHOWN} />
      <Pref
        of={chartOISdAtom}
        label="เส้นส่วนเบี่ยงเบนรอบราคา"
        options={[
          [0, "ปิด"],
          [1, "±1"],
          [2, "±2"],
          [3, "±3"],
        ]}
      />

      <Heading>Volume profile (VP)</Heading>
      <Pref
        of={vpShows}
        label="แสดง"
        hint="แบบอื่นนอกจาก volume ใช้ได้เฉพาะหุ้นสหรัฐที่มีข้อมูลรายไม้"
        options={VP_MODES}
      />
      <Pref of={vpNaked} label="POC ที่ราคายังไม่กลับไปแตะ" options={SHOWN} />
      <Pref of={vpNodes} label="จุดที่ volume หนาและบาง (HVN / LVN)" options={SHOWN} />

      <Heading>RSI</Heading>
      <Pref
        of={rsiMode}
        label="แกน"
        options={RSI_SCALE_MODES.map((m) => [m.mode, m.label] as const)}
      />
      <Pref
        of={rsiBasis}
        label="คำนวณราคาเป้าหมายจาก"
        options={[
          ["closed", "แท่งที่ปิดแล้ว"],
          ["live", "แท่งปัจจุบัน"],
        ]}
      />
      <Pref of={rsiOnPrice} label="เส้นระดับ RSI บนกราฟราคา" options={SHOWN} />

      <Heading>Regression channel (REG) ที่จะวาดใหม่</Heading>
      <Pref
        of={regMode}
        label="ขอบช่องวัดจาก"
        options={[
          ["stddev", "ส่วนเบี่ยงเบน"],
          ["quantile", "quantile"],
        ]}
      />
      <Pref
        of={regExtend}
        label="ต่อเส้นไปข้างหน้า"
        options={[
          [true, "ต่อ"],
          [false, "ไม่ต่อ"],
        ]}
      />
    </>
  );
}
