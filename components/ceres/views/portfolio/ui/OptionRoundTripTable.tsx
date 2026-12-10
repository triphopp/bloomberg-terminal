"use client";
import { type Colors, fmtAmt, fmtPx, fmtQty, pnlColor } from "../helpers";
import { WLBadge } from "./AccBadge";

// PORT → TRADES → OPTIONS: closed options, one row per close matched to the
// open it closed (`/api/options/round-trips`, view `v_option_realized`). A
// position closed in parts is several rows. P&L is the stored figure, net of
// the fees allocated to the match; null = the closing price was never
// recorded — unknown, shown as "—", never as zero or a loss.
//
// Every figure is in the contract's own currency, whatever the ฿/$ switch
// says: a premium in baht means nothing, and today's rate would restate a
// P&L booked months ago at a rate it was never booked at.

export interface OptionRoundTrip {
  close_trade_id: string;
  open_trade_id: string;
  account_id: string;
  occ_symbol: string;
  underlying: string;
  option_type: "call" | "put";
  strike: number;
  expiry: string;
  multiplier: number;
  currency: string;
  direction: 1 | -1;
  quantity: number;
  entry_date: string;
  entry_price: number | null;
  exit_date: string;
  exit_price: number | null;
  close_reason: string | null;
  fees_alloc: number;
  realized_pnl: number | null;
}

/** W / L from the stored P&L; null when it is unknown or exactly zero. */
export function optionWinLoss(r: OptionRoundTrip): "W" | "L" | null {
  if (r.realized_pnl == null || r.realized_pnl === 0) return null;
  return r.realized_pnl > 0 ? "W" : "L";
}

const CURRENCY_SYMBOL: Record<string, string> = { USD: "$", THB: "฿" };

const MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];

/** "2026-12-31" → "31DEC26" — the way a contract is read on a broker screen. */
export function fmtExpiry(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  return `${m[3]}${MONTHS[Number(m[2]) - 1] ?? m[2]}${m[1].slice(2)}`;
}

export const OPTION_TRADE_HEADERS = [
  "DATE IN",
  "DATE OUT",
  "ACCT",
  "CONTRACT",
  "L/S",
  "QTY",
  "ENTRY",
  "EXIT",
  "CLOSE",
  "FEES",
  "P&L",
  "W/L",
] as const;

/** Which leg of a round trip to correct: the opening fill or the closing one. */
export type OptionLeg = "IN" | "OUT";

export function OptionRoundTripRows({
  rows,
  colors,
  onEdit,
}: {
  rows: OptionRoundTrip[];
  colors: Colors;
  /** Given → an EDIT cell with IN / OUT, each opening that leg's trade. */
  onEdit?: (row: OptionRoundTrip, leg: OptionLeg) => void;
}) {
  return (
    <>
      {rows.map((r) => {
        const pnl = r.realized_pnl;
        const csym = CURRENCY_SYMBOL[r.currency] ?? `${r.currency} `;
        const wl = optionWinLoss(r);
        const long = r.direction === 1;
        const typeColor = r.option_type === "call" ? "#00FF00" : "#FF4444";
        const px = (v: number | null) => (v == null ? "—" : `${csym}${fmtPx(v)}`);
        return (
          <tr
            key={`${r.close_trade_id}:${r.open_trade_id}`}
            className="hover:bg-[#111]"
            style={{ borderBottom: "1px solid #1a1a1a" }}
          >
            <td className="px-2 py-0.5 whitespace-nowrap" style={{ color: colors.textSecondary }}>
              {r.entry_date}
            </td>
            <td className="px-2 py-0.5 whitespace-nowrap" style={{ color: colors.textSecondary }}>
              {r.exit_date}
            </td>
            <td className="px-2 py-0.5 text-[9px]" style={{ color: colors.textSecondary }}>
              {r.account_id}
            </td>
            <td className="px-2 py-0.5 whitespace-nowrap" title={r.occ_symbol}>
              <span className="font-bold" style={{ color: colors.accent }}>
                {r.underlying}
              </span>{" "}
              <span style={{ color: colors.textSecondary }}>{fmtExpiry(r.expiry)}</span>{" "}
              {fmtPx(r.strike)}{" "}
              <span style={{ color: typeColor }}>{r.option_type === "call" ? "C" : "P"}</span>
            </td>
            <td className="px-2 py-0.5" style={{ color: long ? "#38bdf8" : "#f59e0b" }}>
              {long ? "LONG" : "SHORT"}
            </td>
            <td className="px-2 py-0.5">{fmtQty(r.quantity)}</td>
            <td className="px-2 py-0.5">{px(r.entry_price)}</td>
            <td className="px-2 py-0.5">
              {r.exit_price == null ? (
                <span style={{ color: "#f59e0b" }} title="Closing price was never recorded">
                  unknown
                </span>
              ) : (
                px(r.exit_price)
              )}
            </td>
            <td className="px-2 py-0.5 text-[9px]" style={{ color: colors.textSecondary }}>
              {r.close_reason ?? "—"}
            </td>
            <td className="px-2 py-0.5" style={{ color: colors.textSecondary }}>
              {`${csym}${fmtAmt(r.fees_alloc)}`}
            </td>
            <td
              className="px-2 py-0.5 font-bold"
              style={{ color: pnl == null ? colors.textSecondary : pnlColor(pnl) }}
              title={pnl == null ? "P&L unknown — the closing price was never recorded" : undefined}
            >
              {pnl != null ? `${csym}${fmtAmt(Math.abs(pnl))} ${pnl >= 0 ? "▲" : "▼"}` : "—"}
            </td>
            <td className="px-2 py-0.5">{wl ? <WLBadge wl={wl} /> : "—"}</td>
            {onEdit && (
              <td className="px-1 py-0.5 whitespace-nowrap text-[8px] font-bold">
                {(["IN", "OUT"] as const).map((leg) => (
                  <button
                    key={leg}
                    type="button"
                    onClick={() => onEdit(r, leg)}
                    className="px-1 hover:opacity-80"
                    style={{ color: "#ff9900" }}
                    title={
                      leg === "IN"
                        ? `Correct the opening fill (${r.entry_date})`
                        : `Correct the closing fill (${r.exit_date})`
                    }
                  >
                    {leg}
                  </button>
                ))}
              </td>
            )}
          </tr>
        );
      })}
    </>
  );
}
