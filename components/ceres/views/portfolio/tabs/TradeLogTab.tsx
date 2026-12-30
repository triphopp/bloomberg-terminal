"use client";
import { useAtomValue } from "jotai";
import { Loader2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { cashWrittenAtom } from "../../../atoms/quick-cash";
import { apiGet, errorText } from "../../../lib/api";
import { type Colors, FLAG, fmtAmt, fmtPx, fmtQty, pnlColor } from "../helpers";
import { OptionTradeEditModal } from "../modals/OptionTradeEditModal";
import { TradeEditModal } from "../modals/TradeEditModal";
import { TRANSFER_PX, transferCostHint } from "../takeover-hint";
import type { Trade } from "../types";
import { WLBadge } from "../ui/AccBadge";
import {
  OPTION_TRADE_HEADERS,
  type OptionLeg,
  type OptionRoundTrip,
  OptionRoundTripRows,
  optionWinLoss,
} from "../ui/OptionRoundTripTable";
import type { OptionTrade } from "../ui/OptionTradeLog";

// STOCKS = the `trades` table (stocks, ETFs, crypto), one row per lot.
// OPTIONS = closed options, one row per close matched to an open.
type TradeKind = "STOCKS" | "OPTIONS";
const KIND_KEY = "bloomberg_trades_kind";

export function TradeLogTab({
  accountId,
  currency,
  colors,
}: { accountId: string; currency: "THB" | "USD"; colors: Colors }) {
  const [data, setData] = useState<{ trades: Trade[]; thb_per_usd: number } | null>(null);
  const [loading, setLoading] = useState(false);
  // A refused read is not "no trades": the rows on screen stay and this is said.
  const [loadErr, setLoadErr] = useState("");
  const [optionErr, setOptionErr] = useState("");
  // What the rows on screen were read for: another account's are never left standing.
  const rowsFor = useRef("");
  const optionsFor = useRef("");
  const [filter, setFilter] = useState<"ALL" | "W" | "L">("ALL");
  const [search, setSearch] = useState("");
  const [editTarget, setEditTarget] = useState<Trade | null>(null);
  const [kind, setKind] = useState<TradeKind>(() => {
    if (typeof window === "undefined") return "STOCKS";
    try {
      return localStorage.getItem(KIND_KEY) === "OPTIONS" ? "OPTIONS" : "STOCKS";
    } catch {
      return "STOCKS";
    }
  });
  const [optionRows, setOptionRows] = useState<OptionRoundTrip[] | null>(null);
  const [optionLoading, setOptionLoading] = useState(false);
  const [optionEdit, setOptionEdit] = useState<OptionTrade | null>(null);
  const [optionEditErr, setOptionEditErr] = useState("");

  useEffect(() => {
    try {
      localStorage.setItem(KIND_KEY, kind);
    } catch {
      /* ignore */
    }
  }, [kind]);

  // A trade recorded from the ⇄ panel while this page is open.
  const written = useAtomValue(cashWrittenAtom);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      const qs = new URLSearchParams({ limit: "1000" });
      qs.set("base_currency", currency);
      if (accountId !== "all") qs.set("account_id", accountId);
      try {
        setData(
          await apiGet<{ trades: Trade[]; thb_per_usd: number }>(
            `/api/v2/portfolio/trades?${qs}`,
            signal
          )
        );
        rowsFor.current = `${qs}`;
        setLoadErr("");
      } catch (e) {
        if ((e as Error)?.name === "AbortError") return;
        if (rowsFor.current !== `${qs}`) setData(null);
        setLoadErr(errorText(e) ?? "no answer");
      } finally {
        setLoading(false);
      }
    },
    [accountId, currency]
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: `written` = read again after a write
  useEffect(() => {
    const ac = new AbortController();
    load(ac.signal);
    return () => ac.abort();
  }, [load, written]);

  const loadOptions = useCallback(
    async (signal?: AbortSignal) => {
      setOptionLoading(true);
      const qs = new URLSearchParams();
      if (accountId !== "all") qs.set("account_id", accountId);
      try {
        const d = await apiGet<OptionRoundTrip[]>(`/api/options/round-trips?${qs}`, signal);
        setOptionRows(Array.isArray(d) ? d : []);
        optionsFor.current = `${qs}`;
        setOptionErr("");
      } catch (e) {
        if ((e as Error)?.name === "AbortError") return;
        if (optionsFor.current !== `${qs}`) setOptionRows(null);
        setOptionErr(errorText(e) ?? "no answer");
      } finally {
        setOptionLoading(false);
      }
    },
    [accountId]
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: `written` = read again after a write
  useEffect(() => {
    if (kind !== "OPTIONS") return;
    const ac = new AbortController();
    loadOptions(ac.signal);
    return () => ac.abort();
  }, [kind, loadOptions, written]);

  // A round trip is two fills; EDIT opens the one asked for. The row carries
  // only ids, so the fill itself (contract terms, fees, note, matched size)
  // is read from the execution list of that account.
  const editOptionLeg = useCallback(async (row: OptionRoundTrip, leg: OptionLeg) => {
    setOptionEditErr("");
    const id = leg === "IN" ? row.open_trade_id : row.close_trade_id;
    try {
      const qs = new URLSearchParams({ account_id: row.account_id, limit: "5000" });
      const r = await fetch(`/api/options/trades?${qs}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const list: OptionTrade[] = await r.json();
      const t = Array.isArray(list) ? list.find((x) => x.trade_id === id) : undefined;
      if (!t) throw new Error("trade not found");
      setOptionEdit(t);
    } catch (e) {
      setOptionEditErr(`Could not open the ${leg} fill: ${(e as Error).message}`);
    }
  }, []);

  const trades = data?.trades ?? [];
  const thb_per_usd = data?.thb_per_usd;
  const csym = currency === "THB" ? "฿" : "$";

  // Null = the two currencies differ and no rate came with the trades: shown as "—".
  const toBase = (v: number, tradeCurrency: string): number | null => {
    if (tradeCurrency === "USD" && currency === "THB") return thb_per_usd ? v * thb_per_usd : null;
    if (tradeCurrency === "THB" && currency === "USD") return thb_per_usd ? v / thb_per_usd : null;
    return v;
  };
  const pxText = (v: number | null) => (v == null ? "—" : `${csym}${fmtPx(v)}`);

  const filtered = trades.filter((t) => {
    if (filter !== "ALL" && t.win_loss !== filter) return false;
    if (search) {
      const q = search.toUpperCase();
      return (
        t.symbol.includes(q) ||
        (t.sector || "").toUpperCase().includes(q) ||
        (t.strategy_name || "").toUpperCase().includes(q)
      );
    }
    return true;
  });

  const allOptions = optionRows ?? [];
  const filteredOptions = allOptions.filter((r) => {
    if (filter !== "ALL" && optionWinLoss(r) !== filter) return false;
    if (search) {
      const q = search.toUpperCase();
      return (
        r.underlying.toUpperCase().includes(q) ||
        r.occ_symbol.toUpperCase().includes(q) ||
        r.account_id.toUpperCase().includes(q)
      );
    }
    return true;
  });

  const isOptions = kind === "OPTIONS";
  const busy = isOptions ? optionLoading : loading;
  const shown = isOptions ? filteredOptions.length : filtered.length;
  const total = isOptions ? allOptions.length : trades.length;

  return (
    <div>
      <div
        className="flex items-center gap-2 px-3 py-1.5 border-b"
        style={{ borderColor: colors.border }}
      >
        <span className="text-[10px] font-bold tracking-widest" style={{ color: colors.accent }}>
          HISTORY
        </span>
        <div className="flex gap-0.5">
          {(["STOCKS", "OPTIONS"] as const).map((k) => (
            <button
              aria-pressed={kind === k}
              type="button"
              key={k}
              onClick={() => setKind(k)}
              className="text-[9px] px-2 py-0.5 font-bold border"
              style={{
                borderColor: kind === k ? colors.accent : colors.border,
                color: kind === k ? colors.accent : colors.textSecondary,
                background: kind === k ? `${colors.accent}22` : "transparent",
              }}
            >
              {k}
            </button>
          ))}
        </div>
        <span className="text-[9px]" style={{ color: colors.textSecondary }}>
          ({shown}/{total})
        </span>
        {isOptions && (
          <span
            className="text-[9px]"
            style={{ color: colors.textSecondary }}
            title="Option figures stay in the contract's currency — the ฿/$ switch does not convert them"
          >
            · contract currency
          </span>
        )}
        <div className="flex gap-0.5 ml-2">
          {(["ALL", "W", "L"] as const).map((f) => (
            <button
              aria-pressed={filter === f}
              type="button"
              key={f}
              onClick={() => setFilter(f)}
              className="text-[9px] px-2 py-0.5 font-bold border"
              style={{
                borderColor: filter === f ? colors.accent : colors.border,
                color: filter === f ? colors.accent : colors.textSecondary,
                background: filter === f ? `${colors.accent}22` : "transparent",
              }}
            >
              {f}
            </button>
          ))}
        </div>
        <input
          className="text-[9px] px-2 py-0.5 border outline-none font-mono ml-auto w-24"
          style={{ background: colors.background, color: colors.text, borderColor: colors.border }}
          placeholder="Search…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button
          type="button"
          onClick={() => (isOptions ? loadOptions() : load())}
          disabled={busy}
          className="p-1 hover:opacity-70"
        >
          {busy ? (
            <Loader2 className="h-3 w-3 animate-spin" style={{ color: colors.accent }} />
          ) : (
            <RefreshCw className="h-3 w-3" style={{ color: colors.textSecondary }} />
          )}
        </button>
      </div>
      {(isOptions ? optionErr : loadErr) && (
        <div className="px-3 py-1 text-[10px] text-bb-down-soft" role="alert">
          {isOptions ? "Closed options" : "Trades"} could not be read —{" "}
          {isOptions ? optionErr : loadErr}
          {total > 0 && ". What is below is the last answer."}
        </div>
      )}
      {isOptions && optionEditErr && (
        <div className="px-3 py-1 text-[9px] text-red-400">{optionEditErr}</div>
      )}
      {isOptions ? (
        <div className="overflow-x-auto" style={{ maxHeight: "calc(100vh - 280px)" }}>
          <table className="w-full text-[10px] font-mono" style={{ borderCollapse: "collapse" }}>
            <thead className="sticky top-0">
              <tr style={{ background: "#0a0a0a", borderBottom: `1px solid ${colors.border}` }}>
                {[...OPTION_TRADE_HEADERS, "EDIT"].map((h) => (
                  <th
                    key={h}
                    className="px-2 py-1 text-left whitespace-nowrap text-[9px] font-bold tracking-wider"
                    style={{ color: colors.textSecondary }}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <OptionRoundTripRows rows={filteredOptions} colors={colors} onEdit={editOptionLeg} />
            </tbody>
          </table>
          {filteredOptions.length === 0 && !optionLoading && !optionErr && (
            <div className="py-8 text-center text-[10px]" style={{ color: colors.textSecondary }}>
              No closed options found
            </div>
          )}
        </div>
      ) : (
        <div className="overflow-x-auto" style={{ maxHeight: "calc(100vh - 280px)" }}>
          <table className="w-full text-[10px] font-mono" style={{ borderCollapse: "collapse" }}>
            <thead className="sticky top-0">
              <tr style={{ background: "#0a0a0a", borderBottom: `1px solid ${colors.border}` }}>
                {[
                  "DATE IN",
                  "DATE OUT",
                  "ACCT",
                  "SYMBOL",
                  "SECTOR",
                  "ENTRY",
                  "EXIT",
                  "VOL",
                  "AMOUNT",
                  "P&L",
                  "W/L",
                  "STRATEGY",
                  "NOTE",
                  "",
                ].map((h) => (
                  <th
                    key={h}
                    className="px-2 py-1 text-left whitespace-nowrap text-[9px] font-bold tracking-wider"
                    style={{ color: colors.textSecondary }}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.map((t) => {
                const pnlVal =
                  t.pnl_base ?? (t.pnl_amount != null ? toBase(t.pnl_amount, t.currency) : null);
                const amountVal =
                  t.amount_base ??
                  (t.amount != null ? toBase(Math.abs(t.amount), t.currency) : null);
                const transferHint =
                  transferCostHint([t], (n) => pxText(toBase(n, t.currency)), fmtQty) ?? undefined;
                return (
                  <tr
                    key={t.id}
                    className="hover:bg-[#111]"
                    style={{ borderBottom: "1px solid #1a1a1a" }}
                  >
                    <td
                      className="px-2 py-0.5 whitespace-nowrap"
                      style={{ color: colors.textSecondary }}
                    >
                      {t.date_entry}
                    </td>
                    <td
                      className="px-2 py-0.5 whitespace-nowrap"
                      style={{ color: colors.textSecondary }}
                    >
                      {t.date_exit || "—"}
                    </td>
                    <td className="px-2 py-0.5">
                      {FLAG[t.currency === "USD" ? "US" : "TH"] ?? ""}
                    </td>
                    <td className="px-2 py-0.5 font-bold" style={{ color: colors.accent }}>
                      {t.symbol}
                    </td>
                    <td className="px-2 py-0.5 text-[9px]" style={{ color: colors.textSecondary }}>
                      {t.sector || "—"}
                    </td>
                    <td className="px-2 py-0.5">
                      <span className={transferHint ? TRANSFER_PX : undefined} title={transferHint}>
                        {t.price_entry
                          ? pxText(t.price_entry_base ?? toBase(t.price_entry, t.currency))
                          : "—"}
                      </span>
                    </td>
                    <td className="px-2 py-0.5">
                      {t.price_exit
                        ? pxText(t.price_exit_base ?? toBase(t.price_exit, t.currency))
                        : "—"}
                    </td>
                    <td className="px-2 py-0.5">{fmtQty(t.volume)}</td>
                    <td className="px-2 py-0.5">
                      {amountVal != null ? `${csym}${fmtAmt(amountVal)}` : "—"}
                    </td>
                    <td className="px-2 py-0.5 font-bold" style={{ color: pnlColor(pnlVal) }}>
                      {pnlVal != null
                        ? `${csym}${fmtAmt(Math.abs(pnlVal))} ${pnlVal >= 0 ? "▲" : "▼"}`
                        : "—"}
                    </td>
                    <td className="px-2 py-0.5">
                      <WLBadge wl={t.win_loss} />
                    </td>
                    <td className="px-2 py-0.5 text-[8px]" style={{ color: colors.textSecondary }}>
                      {t.strategy_name || "—"}
                    </td>
                    <td
                      className="px-2 py-0.5 text-[8px] max-w-[120px] truncate"
                      style={{ color: colors.textSecondary }}
                      title={t.note}
                    >
                      {t.note || ""}
                    </td>
                    <td className="px-1 py-0.5">
                      <button
                        type="button"
                        onClick={() => setEditTarget(t)}
                        className="text-[7px] px-1 py-0.5 border font-bold hover:opacity-80"
                        style={{
                          borderColor: "#ff990055",
                          color: "#ff9900",
                          background: "#ff990010",
                        }}
                      >
                        EDIT
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {filtered.length === 0 && !loading && !loadErr && (
            <div className="py-8 text-center text-[10px]" style={{ color: colors.textSecondary }}>
              No trades found
            </div>
          )}
        </div>
      )}
      {editTarget && (
        <TradeEditModal
          trade={editTarget}
          colors={colors}
          onClose={() => setEditTarget(null)}
          onSaved={load}
        />
      )}
      {optionEdit && (
        <OptionTradeEditModal
          trade={optionEdit}
          colors={colors}
          onClose={() => setOptionEdit(null)}
          onSaved={() => loadOptions()}
        />
      )}
    </div>
  );
}
