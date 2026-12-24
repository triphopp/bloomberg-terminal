"use client";

/**
 * "ออปชันแบกกี่เท่า" — the leverage an option's price hides (2026-12-22). The same
 * two multiples in two places: RISK → ออปชัน for the lots held (`OptionLeverageCard`)
 * and the payoff calculator for legs not bought yet (`LegsLeverage`). NAV, the book's
 * multiples and the option totals are the book engine's (`book` of /open-positions,
 * Rust); lib/option-leverage.ts divides one lot by them. Delta is the lots' own (CRR
 * American), as in POSITIONS and the newest day of the risk line
 * (backend/risk_line.py `live_deltas`).
 */

import { useQuery } from "@tanstack/react-query";
import { errorText } from "../../../lib/api";
import {
  curveDeltaNotional,
  fmtX,
  optionLeverage,
  pnlAt,
  totalWith,
} from "../../../lib/option-leverage";
import { ANALYTICS_SIDE_COLS } from "../constants";
import { type Colors, fmtAmt, fmtPx, fmtQty, isBookScope } from "../helpers";
import { type BookTotals, portfolioQueries } from "../queries";
import type { OptionLot } from "../tabs/OptionsTab";
import { fmtWeight } from "../weights";
import { toneClass } from "./MobilePort";
import type { PayoffResult } from "./PayoffChart";
import { Card, LedgerRow } from "./Section";
import { usePortfolioNav } from "./usePortfolioNav";

type Ccy = "THB" | "USD";

/** The open book of one scope: lots, NAV and what it all carries. */
function useBook(accountId: string, currency: Ccy) {
  const q = useQuery(portfolioQueries.openPositions(currency, accountId));
  const { book, pct } = usePortfolioNav(accountId, currency);
  const lots: OptionLot[] = q.data?.options ?? [];
  // Without the cash figure NAV is too small and every multiple too large.
  const nav = book?.cash_known && book.nav > 0 ? book.nav : null;
  return { q, lots, book, nav, pct };
}

function MultipleBar({
  label,
  x,
  max,
  tone,
  strong,
}: { label: string; x: number; max: number; tone: string; strong?: boolean }) {
  return (
    <div className="grid grid-cols-[84px_minmax(0,1fr)_84px] items-center gap-2 py-1">
      <span className={`text-[9px] font-mono text-bb-text-sec ${strong ? "font-bold" : ""}`}>
        {label}
      </span>
      <svg
        viewBox="0 0 100 12"
        preserveAspectRatio="none"
        className="h-4 w-full"
        aria-hidden="true"
      >
        <rect x={0} y={2} width={(x / max) * 100} height={8} className={tone} />
        <line
          x1={100 / max}
          x2={100 / max}
          y1={0}
          y2={12}
          strokeDasharray="3 2"
          vectorEffect="non-scaling-stroke"
          className="stroke-bb-text"
        />
      </svg>
      <span
        className={`text-right font-mono text-bb-text ${strong ? "text-[13px] font-bold" : "text-[11px]"}`}
      >
        {fmtX(x)} NAV
      </span>
    </div>
  );
}

function MultipleBars({ book }: { book: NonNullable<BookTotals["leverage"]> }) {
  const max = Math.max(book.stocks, book.options, book.total, 1) * 1.05;
  return (
    <div>
      <MultipleBar label="หุ้นที่ถือ" x={book.stocks} max={max} tone="fill-bb-text-dim" />
      <MultipleBar label="ออปชัน" x={book.options} max={max} tone="fill-bb-accent" />
      <MultipleBar label="รวม" x={book.total} max={max} tone="fill-bb-text-sec" strong />
      <div className="pt-1 text-[8px] font-mono text-bb-text-sec">
        เส้นประ = 1× NAV คือเงินทั้งก้อนพอดี · เกินเส้นนี้ พอร์ตขยับแรงกว่าเงินที่มี
      </div>
    </div>
  );
}

export function OptionLeverageCard({
  accountId,
  currency,
  colors,
}: { accountId: string; currency: Ccy; colors: Colors }) {
  const { q, lots, book, nav, pct } = useBook(accountId, currency);
  if (!q.data || !book) {
    return (
      <div className="text-[9px] font-mono text-bb-text-sec">
        {q.error ? errorText(q.error) : "กำลังโหลดสถานะออปชัน…"}
      </div>
    );
  }
  if (lots.length === 0) return null;

  const sym = currency === "THB" ? "฿" : "$";
  const money = (v: number) => `${v < 0 ? "−" : ""}${sym}${fmtAmt(Math.abs(v))}`;
  const o = book.option_totals;
  const all = optionLeverage(o.delta_notional, o.known_value, nav);
  const next = o.delta_notional_up1;
  const mover = o.lots > 0 && o.net_delta.length === 1 ? o.net_delta[0].underlying : "หุ้นแม่ทุกตัว";

  return (
    <Card
      colors={colors}
      title="ออปชันทำให้พอร์ตแบกกี่เท่า"
      sub={
        nav == null
          ? "ยังไม่รู้เงินสด จึงยังคิดเป็นเท่าไม่ได้"
          : `เทียบเงินทั้ง${isBookScope(accountId) ? "พอร์ต" : "บัญชี"} (NAV) ${money(nav)}`
      }
      note={
        <>
          × NAV = Δ × จำนวนสัญญา × ตัวคูณ × ราคาหุ้น ÷ NAV · × มูลค่าออปชัน = ตัวเดียวกันหารด้วยมูลค่าออปชันตอนนี้ ·
          รวม = หักลบหุ้นกับออปชันของตัวเดียวกันก่อน · Δ มาจาก CRR American ตัวเดียวกับ POSITIONS และ EXPOSURE
          วันล่าสุดในหน้าสรุป · Δ เปลี่ยนตามราคาหุ้น เวลา และ IV เท่าจึงเป็นค่าของตอนนี้ ไม่ใช่ค่าคงที่ และ “ขยับ 1%”
          ใช้ได้กับการขยับเล็กๆ เท่านั้น
        </>
      }
    >
      <div className={ANALYTICS_SIDE_COLS}>
        <div className="min-w-0">{book.leverage && <MultipleBars book={book.leverage} />}</div>
        <div>
          <LedgerRow
            colors={colors}
            label="แรงกว่ามูลค่าออปชันตอนนี้"
            value={fmtX(all.own)}
            strong
            title="หุ้นขยับ 1% ออปชันขยับประมาณกี่ %"
          />
          <LedgerRow
            colors={colors}
            label={`${mover} ขึ้น 1%`}
            value={
              all.per1 == null
                ? "—"
                : `${all.per1 >= 0 ? "+" : ""}${money(all.per1)} · ${fmtWeight(all.per1Pct)}`
            }
            title="เงินที่ออปชันได้หรือเสีย และคิดเป็นกี่ % ของพอร์ต · ลง 1% กลับเครื่องหมาย"
          />
          {next != null && nav != null && (
            <LedgerRow
              colors={colors}
              label="หลังขึ้น 1% จะแบก"
              value={`≈ ${fmtX(Math.abs(next) / nav)} NAV`}
              title="Γ ทำให้เท่าเพิ่มขึ้นเมื่อราคาไปทางเดียวกับที่ถือ และลดลงเมื่อสวนทาง"
            />
          )}
          {o.longs > 0 && (
            <LedgerRow
              colors={colors}
              label="ถ้าฝั่งซื้อหมดค่าจากตอนนี้"
              value={`${money(-o.long_value)} · ${fmtWeight(pct(-o.long_value))}`}
              title="มูลค่าที่เหลืออยู่ตอนนี้ ไม่ใช่ premium ที่จ่ายไป"
            />
          )}
        </div>
      </div>

      <div className="overflow-x-auto pt-3">
        <table className="w-full whitespace-nowrap text-[9px] font-mono">
          <thead>
            <tr className="text-bb-text-sec">
              {["สัญญา", "มูลค่าตอนนี้", "เท่ากับถือหุ้น", "× NAV", "× มูลค่าออปชัน", "หุ้นขึ้น 1%"].map((h, i) => (
                <th
                  key={h}
                  className={`px-1 py-0.5 font-normal ${i === 0 ? "text-left" : "text-right"}`}
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {lots.map((l) => {
              const x = optionLeverage(l.delta_notional_base, l.market_value_base, nav);
              return (
                <tr key={l.id} className="border-t border-bb-border text-bb-text">
                  <td className="px-1 py-1">
                    <span className="font-bold">{l.underlying}</span> {fmtPx(l.strike)}
                    {l.option_type === "call" ? "C" : "P"} {l.expiry} ×{fmtQty(l.quantity)}
                  </td>
                  <td className="px-1 py-1 text-right">{money(l.market_value_base)}</td>
                  <td className="px-1 py-1 text-right">
                    {l.delta_notional_base == null ? "ไม่มี IV" : money(l.delta_notional_base)}
                  </td>
                  <td className="px-1 py-1 text-right font-bold">{fmtX(x.book)}</td>
                  <td className="px-1 py-1 text-right">{fmtX(x.own)}</td>
                  <td className="px-1 py-1 text-right">
                    <span className={toneClass(x.per1 ?? 0)}>
                      {x.per1 == null ? "—" : money(x.per1)}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {o.no_greeks > 0 && (
        <div className="pt-1 text-[8px] font-mono text-bb-warn">
          {o.no_greeks} สัญญาไม่มี IV จึงไม่ถูกนับ เท่าจริงอาจสูงกว่านี้
        </div>
      )}
    </Card>
  );
}

/** Legs in the payoff calculator against the book, before anything is bought (USD). */
export function LegsLeverage({
  accountId,
  payoff,
  netPremium,
  underlying,
  held,
}: {
  accountId: string;
  payoff: PayoffResult | null;
  /** + received, − paid. */
  netPremium: number;
  underlying: string;
  /** The legs are a lot already in the book: adding them again would count twice. */
  held: boolean;
}) {
  const { nav, book } = useBook(accountId, "USD");
  if (!payoff || payoff.curve.length === 0) return null;
  const dn = curveDeltaNotional(payoff.curve, payoff.spot);
  const x = optionLeverage(dn, netPremium < 0 ? -netPremium : null, nav);
  const now = book?.leverage?.total ?? null;
  const after = book && nav && dn != null ? totalWith(book, underlying, dn) : null;
  const here = pnlAt(payoff.curve, payoff.spot);
  const move = (pct: number) => {
    const p = pnlAt(payoff.curve, payoff.spot * (1 + pct / 100));
    return p == null || here == null ? null : p - here;
  };
  const cell = (v: number | null) =>
    v == null
      ? "—"
      : `${v >= 0 ? "+" : "−"}$${fmtAmt(Math.abs(v))}${nav ? ` (${fmtWeight((v / nav) * 100)})` : ""}`;
  const loss = payoff.max_loss;

  return (
    <div className="mt-2 border-t border-bb-border pt-1.5 text-[9px] font-mono text-bb-text-sec">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5">
        <span title="Δ × สัญญา × ตัวคูณ × ราคาหุ้น ÷ NAV — ชุดนี้แทนการถือหุ้นมูลค่ากี่เท่าของเงินทั้งพอร์ต">
          ขนาด <span className="text-[13px] font-bold text-bb-accent">{fmtX(x.book)} NAV</span>
          {isBookScope(accountId) ? "" : " ของบัญชีนี้"}
        </span>
        <span title="หุ้นขยับ 1% ชุดนี้ขยับประมาณกี่ % ของเงินที่จ่าย">
          แรงกว่าเงินที่จ่าย <span className="font-bold text-bb-text">{fmtX(x.own)}</span>
        </span>
        {!held && now != null && after != null && (
          <span title="หุ้นและออปชันทั้งหมด ÷ NAV ก่อนและหลังเพิ่มชุดนี้">
            EXPOSURE {fmtX(now)} → <span className="font-bold text-bb-text">{fmtX(after)} NAV</span>
          </span>
        )}
      </div>
      {dn == null ? (
        <div className="pt-0.5">รอเส้น today — ไม่มี IV จึงยังคิดเป็นเท่าไม่ได้</div>
      ) : (
        <div className="flex flex-wrap gap-x-4 gap-y-0.5 pt-0.5">
          {[-5, -1, 1, 5].map((m) => (
            <span key={m} title="กำไรขาดทุนวันนี้ถ้าหุ้นขยับทันที IV คงที่ · ในวงเล็บ = % ของพอร์ต">
              {underlying} {m > 0 ? "+" : "−"}
              {Math.abs(m)}% <span className={toneClass(move(m) ?? 0)}>{cell(move(m))}</span>
            </span>
          ))}
          <span>
            เสียได้มากสุด{" "}
            <span className="text-bb-text">{loss.unbounded ? "ไม่จำกัด" : cell(loss.value)}</span>
          </span>
        </div>
      )}
    </div>
  );
}
