"use client";

/**
 * PORT → RISK → ออปชัน, under the leverage card: what the option book does per day
 * and per point of IV, how many shares it stands for, and each lot's greeks and worst
 * loss. It reads the lots of `/open-positions` through the query POSITIONS uses, so a
 * greek here is the same number as there; the totals are the book engine's (`book`).
 */

import { useQuery } from "@tanstack/react-query";
import { errorText } from "../../../lib/api";
import { expiryAlerts, modelLabel } from "../../../lib/option-risk";
import { daysTo } from "../../../lib/options-term";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt, fmtPx, fmtQty } from "../helpers";
import { portfolioQueries } from "../queries";
import { toneClass } from "./MobilePort";
import { Card, LedgerRow } from "./Section";

const usd = (v: number) => `${v < 0 ? "−" : ""}$${fmtAmt(Math.abs(v))}`;
const signed = (v: number | null, digits: number) =>
  v == null ? "—" : `${v < 0 ? "−" : "+"}${Math.abs(v).toFixed(digits)}`;

const HEAD: [string, string][] = [
  ["สัญญา", ""],
  ["เหลือ (วัน)", "วันตามปฏิทินถึงวันหมดอายุ"],
  ["IV", "ความผันผวนที่ราคาออปชันบอกอยู่"],
  ["Δ", "ออปชันขยับกี่ดอลลาร์ต่อหุ้นขยับ $1 (ต่อหุ้น)"],
  ["Γ", "Δ เปลี่ยนเท่าไรเมื่อหุ้นขยับ $1"],
  ["Θ ต่อวัน", "ทั้งสถานะ: มูลค่าที่เปลี่ยนต่อวันถ้าราคาหุ้นกับ IV อยู่นิ่ง"],
  ["IV +1 จุด", "ทั้งสถานะ: มูลค่าที่เปลี่ยนเมื่อ IV ขึ้น 1 จุด"],
  ["เสียได้มากสุด", "คิดแต่ละสัญญาแยกกัน ไม่หักลบขาที่ป้องกันกัน"],
  ["คิดด้วย", "โมเดลและ IV ที่ใช้คิด Δ Γ Θ"],
];

export function OptionGreeksCard({
  accountId,
  currency,
  colors,
}: { accountId: string; currency: "THB" | "USD"; colors: Colors }) {
  const q = useQuery(portfolioQueries.openPositions(currency, accountId));
  const lots = q.data?.options ?? [];
  // Loading and a failed read are said by the leverage card above, off the same query.
  if (!q.data?.book) return null;
  if (lots.length === 0) {
    return <div className="py-8 text-center text-[10px] text-bb-text-sec">ไม่มีออปชันที่เปิดอยู่</div>;
  }
  const r = q.data.book.option_totals;
  const alerts = expiryAlerts(lots);

  return (
    <Card
      colors={colors}
      title="ออปชันแต่ละตัวอ่อนไหวกับอะไร"
      sub="GREEKS · USD"
      right={
        <button
          type="button"
          onClick={() => q.refetch()}
          disabled={q.isFetching}
          className="text-[9px] font-mono text-bb-text-sec"
          title="อ่านราคาและ greeks ใหม่ (option chain ช้าราว 15 นาที, เก็บไว้ 5 นาที)"
        >
          {q.isFetching ? "กำลังอ่าน…" : "↻"}
        </button>
      }
      note={
        <>
          ค่าทุกตัวเป็นชุดเดียวกับ POSITIONS · หุ้นและ ETF สหรัฐ = CRR American (รวมปันผลและสิทธิใช้ก่อนกำหนด) ที่ IV
          ของราคากลาง bid / ask · ออปชันดัชนีเป็น European จึงใช้ Black-Scholes · “คิดด้วย” สีเหลือง =
          ใช้โมเดลหรือ IV สำรอง เพราะข้อมูลหลักไม่มี
        </>
      }
    >
      {alerts.length > 0 && (
        <div className="pb-3 text-[9px] font-mono">
          {alerts.map(({ lot, days, level }) => (
            <div
              key={lot.id}
              className={level === "critical" ? "text-bb-down-soft" : "text-bb-warn"}
            >
              {lot.underlying} {fmtPx(lot.strike)}
              {lot.option_type === "call" ? "C" : "P"}{" "}
              {days < 0
                ? `หมดอายุแล้วเมื่อ ${lot.expiry}`
                : days === 0
                  ? "หมดอายุวันนี้"
                  : `หมดอายุใน ${days} วัน (${lot.expiry})`}
            </div>
          ))}
        </div>
      )}

      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0 overflow-x-auto">
          <table className="w-full whitespace-nowrap text-[9px] font-mono">
            <thead>
              <tr className="text-bb-text-sec">
                {HEAD.map(([h, title], i) => (
                  <th
                    key={h}
                    title={title}
                    className={`px-1 py-0.5 font-normal ${i === 0 ? "text-left" : "text-right"}`}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {lots.map((l) => {
                const loss = l.max_loss_usd;
                const model = modelLabel(l);
                return (
                  <tr key={l.id} className="border-t border-bb-border text-bb-text">
                    <td className="px-1 py-1">
                      <span className="font-bold">{l.underlying}</span> {fmtPx(l.strike)}
                      {l.option_type === "call" ? "C" : "P"} {l.expiry} ×{fmtQty(l.quantity)}
                    </td>
                    <td className="px-1 py-1 text-right">{daysTo(l.expiry)}</td>
                    <td className="px-1 py-1 text-right">
                      {l.implied_volatility == null
                        ? "—"
                        : `${(l.implied_volatility * 100).toFixed(2)}%`}
                    </td>
                    <td className="px-1 py-1 text-right font-bold">{signed(l.delta, 3)}</td>
                    <td className="px-1 py-1 text-right">{signed(l.gamma, 5)}</td>
                    <td className={`px-1 py-1 text-right ${toneClass(l.theta_exp_usd)}`}>
                      {l.theta_exp_usd == null ? "—" : usd(l.theta_exp_usd)}
                    </td>
                    <td className="px-1 py-1 text-right">
                      {l.vega_exp_usd == null ? "—" : usd(l.vega_exp_usd)}
                    </td>
                    <td className="px-1 py-1 text-right">{loss == null ? "ไม่จำกัด" : usd(loss)}</td>
                    <td
                      className={`px-1 py-1 text-right ${model.fallback ? "text-bb-warn" : "text-bb-text-sec"}`}
                    >
                      {model.text}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div>
          <LedgerRow
            colors={colors}
            label="ผ่านไปหนึ่งวัน"
            value={r.theta_usd == null ? "—" : usd(r.theta_usd)}
            strong
            title="Θ รวม: ถ้าราคาหุ้นกับ IV อยู่นิ่ง มูลค่าออปชันเปลี่ยนวันละเท่านี้"
          />
          <LedgerRow
            colors={colors}
            label="IV ขึ้น 1 จุด"
            value={r.vega_usd == null ? "—" : usd(r.vega_usd)}
            title="Vega รวม · IV ลง 1 จุด กลับเครื่องหมาย"
          />
          <LedgerRow
            colors={colors}
            label="premium ที่จ่ายไป"
            hint="ฝั่งซื้อ"
            value={usd(r.long_premium_usd)}
            title="ฝั่งซื้อเสียได้มากสุดเท่านี้"
          />
          {r.net_delta.map((d, i) => (
            <LedgerRow
              key={d.underlying}
              colors={colors}
              rule={i === 0}
              label={`${d.underlying} เหมือนถือหุ้น`}
              value={`${fmtAmt(d.shares)} หุ้น`}
              title={`Δ รวม × จำนวนสัญญา × ตัวคูณ = ${usd(d.usd)}`}
            />
          ))}
        </div>
      </div>

      {r.short_calls > 0 && (
        <div className="pt-2 text-[9px] font-mono text-bb-down-soft">
          ขาย call อยู่ {r.short_calls} รายการ: ถ้าไม่มีหุ้นหรือ call อื่นรองรับ ขาดทุนได้ไม่จำกัด
        </div>
      )}
      {r.no_greeks > 0 && (
        <div className="pt-1 text-[8px] font-mono text-bb-warn">
          {r.no_greeks} สัญญาไม่มี IV จึงไม่ถูกนับในผลรวม
        </div>
      )}
      {q.error && (
        <div className="pt-1 text-[8px] font-mono text-bb-down-soft">
          อ่านใหม่ไม่ได้ แสดงค่าเดิม — {errorText(q.error)}
        </div>
      )}
    </Card>
  );
}
