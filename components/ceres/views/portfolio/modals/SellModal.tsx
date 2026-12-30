"use client";
import { apiErrorText } from "@/lib/ledger-correction";
import { X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { errorText } from "../../../lib/api";
import { tradeDay } from "../../../lib/trade-day";
import { type FeeEstimate, feeBreakdown, fetchFeeEstimate } from "../accounting-types";
import { type Colors, fmt, fmtAmt, fmtPx, fmtQty } from "../helpers";
import { type KeptPart, soldFromJar } from "../reserve-view";
import { sellPlan } from "../sell-plan";
import type { Trade } from "../types";
import { NumInput } from "../ui/NumInput";
import { WalletSelect, useInvalidateLedger } from "../ui/ledger-client";

interface Props {
  target: Trade;
  avgEntry?: number; // weighted avg across all lots (position-level)
  allLots?: Trade[]; // all open lots — enables multi-lot full sell
  /** The receiving account a sell slip printed ("DIME! FCD") — ledger routing. */
  settlementLabel?: string | null;
  /** The part of this share kept in the reserve for loan payments. */
  kept?: KeptPart;
  /** Why the reserve could not be read; null = it was. */
  reserveUnread?: string | null;
  /** ENTRY's SELL form (often read off a slip): the order starts from what it
   *  holds, not the live price / today / the whole position. `sha256` and
   *  `feeItems` are the slip's — sent with the sale as its evidence while the
   *  fee is still the one the slip filled. */
  fromEntry?: {
    price?: string;
    date?: string;
    volume?: string;
    fee?: string;
    sha256?: string | null;
    feeItems?: Record<string, string> | null;
  };
  colors: Colors;
  onClose: () => void;
  onSold: () => void;
}

export function SellModal({
  target,
  avgEntry,
  allLots,
  settlementLabel,
  kept,
  reserveUnread,
  fromEntry,
  colors,
  onClose,
  onSold,
}: Props) {
  // Ledger v2: which wallet the proceeds land in ("" = auto: slip → rule → default).
  const [wallet, setWallet] = useState("");
  const invalidateLedger = useInvalidateLedger();
  const effectiveAvgEntry = avgEntry ?? target.price_entry;
  const positionVolume = allLots ? allLots.reduce((s, l) => s + l.volume, 0) : target.volume;

  const [sellPrice, setSellPrice] = useState(() =>
    fromEntry?.price
      ? fromEntry.price
      : target.current_price != null
        ? Number.parseFloat(target.current_price.toFixed(4)).toString()
        : ""
  );
  // A slip for part of the position opens as a partial sale of that amount.
  const entryVolume = Number.parseFloat(fromEntry?.volume ?? "");
  const startPartial = entryVolume > 0 && Math.abs(entryVolume - positionVolume) > 1e-9;
  const [sellVolume, setSellVolume] = useState(
    startPartial ? String(fromEntry?.volume) : positionVolume.toString()
  );
  const [sellDate, setSellDate] = useState(
    () =>
      fromEntry?.date || tradeDay({ ...target, currency: target.pos_currency || target.currency })
  );
  const [sellPartial, setSellPartial] = useState(startPartial);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  // Blank = the broker estimate; a typed number (from the confirmation) wins.
  const [feeInput, setFeeInput] = useState(fromEntry?.fee ?? "");
  // The slip's fee lines travel only while the fee is still the slip's.
  const slipFeeItems =
    fromEntry?.feeItems && fromEntry.fee && feeInput === fromEntry.fee ? fromEntry.feeItems : null;
  const slipSha = fromEntry?.sha256 ?? null;
  const [feeEst, setFeeEst] = useState<FeeEstimate | null>(null);
  const soldVolume = sellPartial ? Number.parseFloat(sellVolume) || 0 : positionVolume;
  useEffect(() => {
    const price = Number.parseFloat(sellPrice);
    if (!(price > 0) || !(soldVolume > 0)) {
      setFeeEst(null);
      return;
    }
    const ctl = new AbortController();
    const t = setTimeout(async () => {
      const est = await fetchFeeEstimate(
        {
          account_id: target.account_id,
          symbol: target.symbol,
          side: "SELL",
          qty: soldVolume,
          price,
          ...(target.pos_currency || target.currency
            ? { currency: target.pos_currency || target.currency || "" }
            : {}),
        },
        ctl.signal
      );
      if (!ctl.signal.aborted) setFeeEst(est);
    }, 300);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [
    target.account_id,
    target.symbol,
    target.pos_currency,
    target.currency,
    sellPrice,
    soldVolume,
  ]);
  const totalFee: number | null =
    feeInput !== "" ? Number.parseFloat(feeInput) || 0 : (feeEst?.total ?? null);

  const handleSell = useCallback(async () => {
    if (!sellDate) return;
    const price = Number.parseFloat(sellPrice);
    if (!price || price <= 0) return;
    const part = sellPartial ? Number.parseFloat(sellVolume) : null;
    if (part !== null && (!part || part <= 0 || part > positionVolume)) return;
    setLoading(true);
    setErr("");
    try {
      // One order, one request: every lot is sold or none is. The fee is the
      // whole order's; the server shares it by volume. Omitted when there is no
      // schedule and nothing typed (the backend then charges none).
      const r = await fetch("/api/v2/portfolio/sell-lots", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lots: sellPlan(allLots?.length ? allLots : [target], part),
          sell_price: price,
          sell_date: sellDate,
          ...(totalFee != null ? { commission: totalFee } : {}),
          ...(wallet ? { wallet } : {}),
          ...(settlementLabel ? { settlement_label: settlementLabel } : {}),
          ...(slipSha ? { slip_sha256: slipSha } : {}),
          ...(slipFeeItems ? { fee_exit_breakdown: slipFeeItems } : {}),
        }),
      });
      if (!r.ok) throw new Error(await apiErrorText(r));
      invalidateLedger();
      onSold();
      onClose();
    } catch (e) {
      setErr(errorText(e) ?? "Sell failed");
      // The answer may have been lost after the sale was booked: show what the
      // book holds now behind the form.
      invalidateLedger();
    } finally {
      setLoading(false);
    }
  }, [
    target,
    allLots,
    positionVolume,
    sellPrice,
    sellVolume,
    sellDate,
    sellPartial,
    totalFee,
    wallet,
    settlementLabel,
    slipSha,
    slipFeeItems,
    invalidateLedger,
    onSold,
    onClose,
  ]);

  const sellDisabled =
    loading ||
    !sellDate ||
    !sellPrice ||
    Number.parseFloat(sellPrice) <= 0 ||
    (sellPartial &&
      (!sellVolume ||
        Number.parseFloat(sellVolume) <= 0 ||
        Number.parseFloat(sellVolume) > positionVolume));

  return (
    <div
      role="presentation"
      className="fixed inset-0 z-50 flex items-center justify-center"
      style={{ background: "rgba(0,0,0,0.7)" }}
      onClick={onClose}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <div
        role="presentation"
        className="border p-4 w-[360px] max-w-[95vw] max-h-[90vh] overflow-y-auto"
        style={{ background: "#0a0a0a", borderColor: colors.border }}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-xs font-bold tracking-widest" style={{ color: "#f87171" }}>
            SELL {target.symbol}
          </h3>
          <button type="button" onClick={onClose} className="p-0.5 hover:opacity-70">
            <X className="h-3 w-3" style={{ color: colors.textSecondary }} />
          </button>
        </div>

        {/* Position summary */}
        <div
          className="text-[9px] font-mono mb-3 p-2 border"
          style={{ borderColor: colors.border, background: "#050505" }}
        >
          <div className="flex justify-between">
            <span style={{ color: colors.textSecondary }}>Position</span>
            <span style={{ color: colors.text }}>
              {target.symbol} × {positionVolume.toLocaleString()}
              {allLots && allLots.length > 1 && (
                <span
                  className="ml-1 text-[7px] px-1 rounded"
                  style={{ background: "#f59e0b22", color: "#f59e0b" }}
                >
                  {allLots.length} lots
                </span>
              )}
            </span>
          </div>
          <div className="flex justify-between">
            <span style={{ color: colors.textSecondary }}>Avg Entry</span>
            <span style={{ color: colors.text }}>
              {(target.currency || target.pos_currency || target.acc_currency) === "THB"
                ? "฿"
                : "$"}
              {fmt(effectiveAvgEntry, 4)}
            </span>
          </div>
          <div className="flex justify-between">
            <span style={{ color: colors.textSecondary }}>Current</span>
            <span
              style={{
                color:
                  target.current_price != null && target.current_price >= effectiveAvgEntry
                    ? "#4ade80"
                    : "#f87171",
              }}
            >
              {target.current_price != null
                ? `${(target.currency || target.pos_currency || target.acc_currency) === "THB" ? "฿" : "$"}${fmtPx(target.current_price)}`
                : "—"}
            </span>
          </div>
        </div>

        {reserveUnread && (
          <p role="alert" className="mb-3 text-[10px] text-bb-warn">
            The reserve could not be read ({reserveUnread}): part of these units may be kept for
            loan payments.
          </p>
        )}
        {kept && (
          <p
            className={`mb-3 text-[10px] ${soldFromJar(kept, soldVolume) > 0 ? "text-bb-warn" : "text-bb-text-sec"}`}
          >
            {fmtQty(kept.units)} units (฿{fmtAmt(kept.amount)}) are in the reserve for loan payments
            and {fmtQty(kept.unitsLeft)} are not, over every account.
            {soldFromJar(kept, soldVolume) > 0 &&
              ` This sale takes ${fmtQty(soldFromJar(kept, soldVolume))} of the reserve's units: the reserve then counts them as cash, so keep that money for the payments.`}
          </p>
        )}

        {/* Partial toggle */}
        <label
          className="flex items-center gap-2 mb-3 cursor-pointer text-[9px] font-mono"
          style={{ color: sellPartial ? "#ff9900" : colors.textSecondary }}
        >
          <input
            type="checkbox"
            className="w-3 h-3"
            checked={sellPartial}
            onChange={(e) => setSellPartial(e.target.checked)}
          />
          PARTIAL SELL
        </label>

        {sellPartial && (
          <div className="mb-2">
            <label
              htmlFor="sell-volume"
              className="text-[8px] font-mono"
              style={{ color: colors.textSecondary }}
            >
              Sell Volume (remaining: {positionVolume.toLocaleString()})
            </label>
            <NumInput
              id="sell-volume"
              step="any"
              className="w-full px-2 py-1 text-[10px] font-mono border mt-0.5 outline-none"
              style={{ background: "#050505", borderColor: colors.border, color: colors.text }}
              value={sellVolume}
              onChange={(e) => setSellVolume(e.target.value)}
              placeholder="e.g. 1000"
            />
          </div>
        )}

        {/* Sell price */}
        <div className="mb-2">
          <label
            htmlFor="sell-price"
            className="text-[8px] font-mono"
            style={{ color: colors.textSecondary }}
          >
            Sell Price
          </label>
          <NumInput
            id="sell-price"
            step="any"
            className="w-full px-2 py-1 text-[10px] font-mono border mt-0.5 outline-none"
            style={{ background: "#050505", borderColor: colors.border, color: colors.text }}
            value={sellPrice}
            onChange={(e) => {
              const v = e.target.value;
              const dot = v.indexOf(".");
              setSellPrice(
                dot >= 0 && v.length - dot - 1 > 4 ? Number.parseFloat(v).toFixed(4) : v
              );
            }}
            placeholder="e.g. 185.50"
          />
        </div>

        {/* Sell date */}
        <div className="mb-3">
          <label
            htmlFor="sell-date"
            className="text-[8px] font-mono"
            style={{ color: colors.textSecondary }}
          >
            Sell Date
          </label>
          <input
            id="sell-date"
            type="date"
            className="w-full px-2 py-1 text-[10px] font-mono border mt-0.5 outline-none"
            style={{ background: "#050505", borderColor: colors.border, color: colors.text }}
            value={sellDate}
            onChange={(e) => setSellDate(e.target.value)}
          />
        </div>

        <div className="mb-3">
          <WalletSelect
            accountId={target.account_id}
            currency={target.pos_currency || target.currency}
            symbol={target.symbol}
            label={settlementLabel}
            value={wallet}
            onChange={setWallet}
            colors={colors}
            caption="PROCEEDS LAND IN"
          />
        </div>

        {/* Broker fees */}
        <div className="mb-3">
          <label
            htmlFor="sell-fee"
            className="text-[8px] font-mono"
            style={{ color: colors.textSecondary }}
            title={feeBreakdown(feeEst)}
          >
            Broker fees
          </label>
          <NumInput
            id="sell-fee"
            step="any"
            className="w-full px-2 py-1 text-[10px] font-mono border mt-0.5 outline-none"
            style={{ background: "#050505", borderColor: colors.border, color: "#facc15" }}
            value={feeInput}
            onChange={(e) => setFeeInput(e.target.value)}
            placeholder={feeEst?.total != null ? `auto ${feeEst.total.toFixed(2)}` : "0.00"}
          />
          {feeEst?.total != null && feeInput === "" && (
            <div className="text-[8px] font-mono mt-0.5" style={{ color: colors.textSecondary }}>
              {feeEst.basis} · {feeBreakdown(feeEst)}
            </div>
          )}
        </div>

        {/* P&L preview */}
        {sellPrice && (
          <div
            className="text-[9px] font-mono mb-3 p-2 border"
            style={{ borderColor: colors.border, background: "#050505" }}
          >
            <div className="flex justify-between">
              <span style={{ color: colors.textSecondary }}>
                Est. P&L{totalFee ? " (after fees)" : ""}
              </span>
              {(() => {
                const ep = Number.parseFloat(sellPrice) || 0;
                const vol = sellPartial ? Number.parseFloat(sellVolume) || 0 : positionVolume;
                const pnl = (ep - effectiveAvgEntry) * vol - (totalFee ?? 0);
                return (
                  <span className="font-bold" style={{ color: pnl >= 0 ? "#4ade80" : "#f87171" }}>
                    {pnl >= 0 ? "+" : ""}
                    {fmt(pnl, 2)}{" "}
                    {target.currency || target.pos_currency || target.acc_currency || "THB"}
                  </span>
                );
              })()}
            </div>
          </div>
        )}

        {slipSha && (
          <div className="text-[9px] font-mono mb-2 text-bb-text-sec">
            The sell slip is attached as evidence
            {slipFeeItems ? " · fees from the slip" : ""} — price, date and volume come from RECORD;
            check before confirming
          </div>
        )}
        {err && (
          <div
            role="alert"
            className="text-[9px] font-mono mb-3 whitespace-pre-line text-bb-down-soft"
          >
            Sell failed — {err}
          </div>
        )}

        <div className="flex gap-2 justify-end">
          <button
            type="button"
            onClick={onClose}
            className="text-[9px] px-3 py-1.5 border font-bold"
            style={{ borderColor: colors.border, color: colors.textSecondary }}
          >
            CANCEL
          </button>
          <button
            type="button"
            onClick={handleSell}
            disabled={sellDisabled}
            className="text-[9px] px-3 py-1.5 border font-bold"
            style={{
              borderColor: "#ef444466",
              color: sellDisabled ? "#555" : "#f87171",
              background: "#ef444410",
              opacity: sellDisabled ? 0.5 : 1,
            }}
          >
            {loading ? "..." : sellPartial ? "SELL PARTIAL" : "SELL ALL"}
          </button>
        </div>
      </div>
    </div>
  );
}
