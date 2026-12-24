"use client";

/**
 * PORT → RISK → สรุป, the top of the page (2026-12-22): six figures that answer
 * "how risky is the book now", drawn as the ANALYTICS strip, and the rows of
 * "what else to look at" that stand under the TRADE GUARD list.
 *
 * Risk, size and the bad day come from the risk line (real NAV of that day) so
 * the strip and the chart below never disagree. /risk/metrics answers the same
 * question by another window, so a percentage of it does not belong here.
 * The 0–100 score was cut — nobody could say what 77 meant.
 *
 * Headings are English and every multiple or % names its base (2026-12-23):
 * "1.50× เงิน" did not say whose money. The line above the figures names the
 * account and its NAV, because the page follows the account picked at the top.
 * With a loan in the book the same figures are said against NET EQUITY too: a loss
 * falls on the user's own money, the lender is owed the same.
 */

import { useQuery } from "@tanstack/react-query";

import type { components } from "@/lib/api-types.gen";
import { daySwing, levelOf } from "../../../lib/risk-line-view";
import type { Colors } from "../helpers";
import { fmtAmt, fundScopeOf, pnlColor } from "../helpers";
import { netEquity } from "../own-money";
import { portfolioQueries } from "../queries";
import { useBorrowed } from "../useBorrowed";
import type { RebalData } from "./RebalancePanel";
import { LEVEL_CLASS, LEVEL_TH } from "./RiskLinePanel";
import { Kpi } from "./Section";

type RiskLine = components["schemas"]["RiskLineOut"];

export interface GuardHead {
  day_pnl_pct: number | null;
  nav_drawdown_pct: number | null;
  size_multiplier: number;
  size_multiplier_why: string[];
}

const signed = (v: number | null | undefined, d = 2) =>
  v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(d)}%`;

/** Which money the page is about: every account together, one account, or the fund. */
function useScopeName(accountId: string): string {
  const { data } = useQuery(portfolioQueries.accounts());
  if (fundScopeOf(accountId)) return "FUND";
  if (!accountId || accountId === "all") return "ALL ACCOUNTS";
  const list = Array.isArray(data) ? (data as { id: string; name: string }[]) : [];
  return `${list.find((a) => a.id === accountId)?.name ?? accountId} ONLY`;
}

export function RiskKpis({
  accountId,
  line,
  guard,
  colors,
}: {
  accountId: string;
  line?: RiskLine;
  guard?: GuardHead;
  colors: Colors;
}) {
  const last = line?.latest;
  const swing = daySwing(last?.sigma);
  const ratio = last?.sigma != null && line?.sigma_median ? last.sigma / line.sigma_median : null;
  const level = levelOf(ratio);
  const usual = daySwing(line?.sigma_median);
  const size = guard?.size_multiplier;
  const scope = useScopeName(accountId);
  const borrowed = useBorrowed(accountId, "THB");
  const own = borrowed && last?.nav != null ? netEquity(last.nav, borrowed.owed) : null;
  /** `v` is said against NAV; this is the same amount against the user's own money. */
  const ofOwn = (v: number, text: (x: number) => string) =>
    own?.times == null ? "" : ` · ${text(v * own.times)} NET EQUITY`;
  return (
    <div className="grid gap-x-6 gap-y-3 grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 pb-3 border-b border-bb-border-mid">
      <div className="col-span-full text-[9px] font-mono text-bb-text-sec">
        <span className="font-bold text-bb-text">{scope}</span>
        {last?.nav != null && (
          <>
            {" · NAV "}
            <span className="font-bold text-bb-text">฿{fmtAmt(last.nav)}</span> ({last.date})
          </>
        )}
        {own && borrowed && (
          <>
            {` · เงินกู้ ฿${fmtAmt(borrowed.owed)} · NET EQUITY `}
            <span className="font-bold text-bb-text">
              {own.equity < 0 ? "−" : ""}฿{fmtAmt(Math.abs(own.equity))}
            </span>
            {own.times == null ? " (หนี้มากกว่าพอร์ต)" : ` (NAV = ${own.times.toFixed(2)}×)`}
          </>
        )}
        {" — ตัวเลขข้างล่างคิดจากเงินก้อนนี้"}
      </div>
      <Kpi
        colors={colors}
        label="RISK LEVEL"
        value={
          <span className={level ? LEVEL_CLASS[level] : undefined}>
            {ratio == null ? "—" : `${ratio.toFixed(2)}× USUAL`}
          </span>
        }
        sub={usual == null ? "\u00a0" : `USUAL = ±${usual.toFixed(2)}% ต่อวัน`}
        title={`${level ? `${LEVEL_TH[level]} — ` : ""}DAILY SWING ตอนนี้ ÷ ค่ากลางของคุณเองในปีที่ผ่านมา (USUAL)`}
      />
      <Kpi
        colors={colors}
        label="DAILY SWING"
        value={swing == null ? "—" : `±${swing.toFixed(2)}% NAV`}
        sub={
          swing != null && last
            ? `±฿${fmtAmt((swing / 100) * last.nav)} ต่อวัน${ofOwn(swing, (x) => `±${x.toFixed(2)}%`)}`
            : "\u00a0"
        }
        title="ราว 2 ใน 3 ของวัน พอร์ตจะขึ้นหรือลงไม่เกินค่านี้"
      />
      <Kpi
        colors={colors}
        label="BAD DAY · CVaR 95"
        value={last?.cvar_thb == null ? "—" : `−฿${fmtAmt(last.cvar_thb)}`}
        sub={
          last?.cvar == null
            ? "\u00a0"
            : `−${(last.cvar * 100).toFixed(2)}% NAV${
                ofOwn(last.cvar * 100, (x) => `−${x.toFixed(2)}%`) || " · วันแย่สุด 1 ใน 20"
              }`
        }
        title="ขาดทุนเฉลี่ยของ 5% วันที่แย่ที่สุดใน 250 วัน ถ้าถือพอร์ตนี้ (CVaR 95%)"
      />
      <Kpi
        colors={colors}
        label="EXPOSURE"
        value={last?.gross == null ? "—" : `${last.gross.toFixed(2)}× NAV`}
        sub={
          (last?.options_share
            ? `ออปชัน ${(last.options_share * 100).toFixed(2)}% ของ EXPOSURE`
            : "ไม่มีออปชัน") +
          (last?.gross == null ? "" : ofOwn(last.gross, (x) => `${x.toFixed(2)}×`))
        }
        title="มูลค่าทุกสถานะรวมกัน ÷ NAV — ออปชันนับเป็นจำนวนหุ้นที่มันขยับตาม (delta ตัวเดียวกับ POSITIONS) ไม่ใช่ค่า premium"
      />
      <Kpi
        colors={colors}
        label="TODAY"
        value={signed(guard?.day_pnl_pct)}
        color={guard?.day_pnl_pct == null ? undefined : pnlColor(guard.day_pnl_pct)}
        sub={`${signed(guard?.nav_drawdown_pct)} จากยอดสูงสุด (DD)`}
        title="ราคาตอนนี้เทียบราคาปิดเมื่อวาน · NAV (ไม่นับเงินเข้าออก) เทียบยอดสูงสุดในรอบปี"
      />
      <Kpi
        colors={colors}
        label="NEW TRADE SIZE"
        value={
          <span
            className={
              size == null || size === 1
                ? undefined
                : size === 0
                  ? "text-bb-down-soft"
                  : "text-bb-warn"
            }
          >
            {size == null ? "—" : `${size}× NORMAL`}
          </span>
        }
        sub={
          [size === 0 ? "หยุดเปิดไม้ใหม่" : "", ...(guard?.size_multiplier_why ?? [])]
            .filter(Boolean)
            .join(" · ") || "ไม่มีกติกาจำกัด"
        }
        title={[
          "ขนาดไม้ใหม่ที่ TRADE GUARD ให้เปิด เทียบขนาดปกติ",
          ...(guard?.size_multiplier_why ?? []),
        ].join("\n")}
      />
    </div>
  );
}

export type SummaryTarget = "rebalance" | "exposure" | "whatif" | "detail";

export interface TodoMetrics {
  ensemble_signal: "STABLE" | "FAT_TAIL_RISK" | "CORRELATION_RISK";
  last_return_date?: string | null;
  breach_hist: boolean;
  breach_cf: boolean;
  breach_mc: boolean;
}

/** What the other pages want looked at — one line each, a click goes there. */
export function RiskTodo({
  metrics: m,
  line,
  rebal,
  budgetOver = 0,
  sym,
  onGo,
}: {
  metrics?: TodoMetrics;
  line?: RiskLine;
  rebal?: RebalData;
  /** Buckets (and the book's volatility cap) past their risk budget. */
  budgetOver?: number;
  sym: string;
  onGo: (tab: SummaryTarget) => void;
}) {
  const todo: { text: string; tab: SummaryTarget }[] = [];
  // A "not yet" whose review date has passed is a decision that is due again.
  const holdsDue = rebal?.rows.filter((r) => r.status === "TRIM" && r.hold_ended).length ?? 0;
  if (holdsDue)
    todo.push({
      text: `${holdsDue} ตัวที่เคยบันทึกว่ายังไม่ขาย ครบวันทบทวนแล้ว — ขาย หรือบันทึกเหตุผลใหม่`,
      tab: "rebalance",
    });
  if (rebal?.counts.TRIM)
    todo.push({
      text: `${rebal.counts.TRIM} ตัวกำไรโตเกินสัดส่วน — ขายทำกำไรได้ ${sym}${fmtAmt(rebal.sell_value)}`,
      tab: "rebalance",
    });
  if (budgetOver > 0)
    todo.push({ text: `${budgetOver} กองใช้ความเสี่ยงเกินงบที่ตั้งไว้ — ดูว่าต้องลดเท่าไร`, tab: "exposure" });
  const last = line?.latest;
  const ratio = last?.sigma != null && line?.sigma_median ? last.sigma / line.sigma_median : null;
  if (ratio != null && ratio >= 2)
    todo.push({
      text: `พอร์ตเสี่ยง ${ratio.toFixed(2)} เท่าของปกติ — ลองจำลองลดขนาดก่อน`,
      tab: "whatif",
    });
  if (m && (m.breach_hist || m.breach_cf || m.breach_mc))
    todo.push({
      text: `วันปิดล่าสุด${m.last_return_date ? ` (${m.last_return_date})` : ""} ลงแรงกว่าที่คาดไว้ — ดูว่ามีอะไรผิดปกติ`,
      tab: "detail",
    });
  if (m?.ensemble_signal === "CORRELATION_RISK")
    todo.push({ text: "หุ้นในพอร์ตเริ่มขยับไปทางเดียวกัน — การกระจายช่วยได้น้อยลง", tab: "detail" });
  if (m?.ensemble_signal === "FAT_TAIL_RISK")
    todo.push({ text: "วันที่ลงแรงเกิดบ่อยกว่าที่ค่าเฉลี่ยบอก", tab: "detail" });
  if (rebal?.counts.WAIT)
    todo.push({
      text: `${rebal.counts.WAIT} ตัวถึงเกณฑ์ปรับสัดส่วน แต่ยังไม่ถึงจังหวะ (เพิ่งซื้อ/เพิ่งขาย/ช่วงงบ)`,
      tab: "rebalance",
    });
  if (!todo.length) return null;
  return (
    <div>
      <h4 className="text-[9px] font-mono text-bb-text-sec pb-1">เรื่องอื่นที่ควรดู</h4>
      {todo.map((t) => (
        <button
          type="button"
          key={t.text}
          onClick={() => onGo(t.tab)}
          className="flex gap-2 w-full text-left py-[3px] text-[10px] font-mono text-bb-text hover:opacity-80"
        >
          {t.text}
          <span className="text-bb-accent">→</span>
        </button>
      ))}
    </div>
  );
}
