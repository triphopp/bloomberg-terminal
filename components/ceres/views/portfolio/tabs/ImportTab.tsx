"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSetAtom } from "jotai";
import { AlertTriangle, CheckCircle, Loader2, Upload } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { cashWrittenAtom } from "../../../atoms/quick-cash";
import { apiGet } from "../../../lib/api";
import { type FeeEstimate, feeBreakdown, fetchFeeEstimate } from "../accounting-types";
import {
  BLANK_FORM,
  SECTORS_BY_ACCOUNT,
  SECTORS_BY_CURRENCY,
  STRATEGIES,
  TH_SECTORS,
} from "../constants";
import { type Colors, composeNote, fmtQty, splitNote } from "../helpers";
import { SellModal } from "../modals/SellModal";
import { portfolioQueries } from "../queries";
import {
  LOOKUP_PENDING,
  LatestOnly,
  type ResolveMatch,
  type ResolveState,
  lookupRefusal,
  readMatches,
} from "../symbol-lookup";
import type { Account, Trade } from "../types";
import { EntryValueCheck } from "../ui/EntryValueCheck";
import { GuardSizePicker } from "../ui/GuardSizePicker";
import { NumInput } from "../ui/NumInput";
import { OptionEntryForm, type OptionEntryPrefill } from "../ui/OptionEntryForm";
import {
  type OptionSlipForm,
  type SlipForm,
  SlipReader,
  type SlipResult,
  type TransferHint,
  isOptionSlip,
} from "../ui/SlipReader";
import { SubPortSelect, useSubPorts } from "../ui/SubPortSelect";
import { WalletSelect, useInvalidateLedger } from "../ui/ledger-client";
import { type ExtraField, type ExtraState, useEntryExtras } from "../ui/useEntryExtras";
import { useReserveKept, useReserveUnread } from "../useReserveKept";

const FALLBACK_ACCOUNTS: Account[] = [
  {
    id: "finansia",
    name: "FINANSIA",
    broker: "",
    country: "TH",
    currency: "THB",
    account_type: "equity",
  },
  { id: "dime", name: "DIME", broker: "", country: "US", currency: "USD", account_type: "equity" },
  {
    id: "innovestx",
    name: "INNOVESTX",
    broker: "",
    country: "CRYPTO",
    currency: "THB",
    account_type: "crypto",
  },
];

const COUNTRY_FLAG: Record<string, string> = { TH: "🇹🇭", US: "🇺🇸", CRYPTO: "₿" };

export function ImportTab({
  colors,
  variant = "full",
  optionPrefill = null,
  book,
  onTransferSlip,
  onOptionPrefillDone,
}: {
  colors: Colors;
  variant?: "full" | "manual" | "excel";
  /** The book this form writes into: unset = the personal book, `fund:<id>`
   *  = that fund (FUND view). Only that book's accounts are offered and every
   *  save says which book it was typed in — the server refuses a mismatch. */
  book?: string;
  /** OPTIONS → ADD / CLOSE lands here with the contract filled in. */
  optionPrefill?: (OptionEntryPrefill & { seq: number }) | null;
  /** A bank transfer slip dropped on ENTRY → CASH, pre-filled. */
  onTransferSlip?: (hint: TransferHint) => void;
  /** The option fill `optionPrefill` carried was saved: the parent drops it,
   *  so a remount of the option form does not fill it in a second time. */
  onOptionPrefillDone?: () => void;
}) {
  const [mode, setMode] = useState<"excel" | "manual">(variant === "manual" ? "manual" : "excel");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const kept = useReserveKept(book, side === "sell");
  const reserveUnread = useReserveUnread(book, side === "sell");
  // ENTRY is the one place a fill is typed in: a stock trade or an option fill.
  const [instrument, setInstrument] = useState<"stock" | "option">(
    optionPrefill ? "option" : "stock"
  );
  const [optionSlip, setOptionSlip] = useState<{
    form: OptionSlipForm;
    shas: string[];
    seq: number;
  } | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on seq — each OPTIONS click switches once
  useEffect(() => {
    if (optionPrefill) setInstrument("option");
  }, [optionPrefill?.seq]);
  // A fund never falls back to the personal accounts: no list, no account.
  const [accounts, setAccounts] = useState<Account[]>(book ? [] : FALLBACK_ACCOUNTS);

  useEffect(() => {
    apiGet(`/api/v2/portfolio/accounts${book ? `?account_id=${encodeURIComponent(book)}` : ""}`)
      .then((d) => {
        if (Array.isArray(d) && (d.length || book)) setAccounts(d);
      })
      .catch(() => {});
  }, [book]);

  // ── Excel state ──
  const [dragOver, setDragOver] = useState(false);
  const [xlLoading, setXlLoading] = useState(false);
  const [xlResult, setXlResult] = useState<{
    inserted: Record<string, number>;
    parsed?: Record<string, number>;
  } | null>(null);
  const [xlError, setXlError] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  // ── Manual state ──
  const [form, setForm] = useState({ ...BLANK_FORM });
  const [saving, setSaving] = useState(false);
  const [saveOk, setSaveOk] = useState(false);
  const [saveErr, setSaveErr] = useState("");
  // Something was just saved and the form + slip are empty again. Shown at the
  // top, where the next slip goes: on a phone SAVE is a long scroll below it.
  const [nextReady, setNextReady] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [resolve, setResolve] = useState<ResolveState>({ status: "idle" });
  // One lookup at a time: an answer for a symbol or account that has since been
  // changed is dropped — the trade is priced off what the lookup resolved to.
  const lookups = useRef(new LatestOnly());
  const sectorLookups = useRef(new LatestOnly());
  const clearResolve = useCallback(() => {
    lookups.current.cancel();
    sectorLookups.current.cancel();
    setResolve({ status: "idle" });
  }, []);
  // Line items of the slip that filled the form; sent only while the fee the
  // slip filled is still the one in the field.
  const [slipFees, setSlipFees] = useState<{
    fee: string;
    side: "buy" | "sell";
    items: Record<string, string>;
  } | null>(null);
  // The slip the form came from: saved with the trade as its evidence (order
  // number, fill time, image) while the symbol is still the slip's.
  const [slipSrc, setSlipSrc] = useState<{ sha: string; symbol: string } | null>(null);
  // Ledger v2: the wallet this fill settles in ("" = auto: slip → rule → default)
  // and the account the slip printed, which the auto choice reads.
  const [wallet, setWallet] = useState("");
  const [slipWallet, setSlipWallet] = useState<string | null>(null);
  const invalidateLedger = useInvalidateLedger();
  const qc = useQueryClient();
  const setWritten = useSetAtom(cashWrittenAtom);
  // Optional fields start hidden: a trade needs account, symbol, date, price,
  // volume and strategy, and showing the other seven at once buries those six.
  const { extras, toggleExtra, showExtra } = useEntryExtras();

  // Keep form.account_id valid once real accounts load
  useEffect(() => {
    if (accounts.length && !accounts.some((a) => a.id === form.account_id)) {
      setForm((f) => ({ ...f, account_id: accounts[0].id }));
      clearResolve();
    }
  }, [accounts, form.account_id, clearResolve]);

  const activeAccount = accounts.find((a) => a.id === form.account_id);
  // TRADE GUARD: every new long carries a stop. It is filled for the user from
  // the guard's auto stop (GuardSizePicker) and stays editable; a DRIP buy is
  // not a trade and is exempt.
  const stopRequired = side === "buy" && instrument === "stock" && !form.is_reinvest;
  const showStop = extras.stop_loss || stopRequired;
  // Its cash follows the tag, so an account that is split always asks for it.
  const isSplit = useSubPorts(form.account_id).length > 1;
  // Last value the guard wrote into STOP LOSS — while the field still holds it,
  // a new auto stop (price or symbol changed) replaces it; a typed stop is kept.
  const autoStop = useRef<string | null>(null);
  // Same for VOLUME: the RISK budget fills it until the user (or a slip) types one.
  const autoVolume = useRef<string | null>(null);
  // Per account, not per render: a slip switches the account and then looks the
  // sector up in the same tick — the render-time list was still the previous
  // account's (a Dime slip over FINANSIA got the SET code ETRON).
  const sectorListFor = (accountId: string) =>
    SECTORS_BY_ACCOUNT[accountId] ??
    SECTORS_BY_CURRENCY[accounts.find((a) => a.id === accountId)?.currency ?? ""] ??
    TH_SECTORS;
  const sectorList = sectorListFor(form.account_id);

  // The slip screenshots, shown large beside the form while they are being checked.
  const [slipPages, setSlipPages] = useState<File[]>([]);
  const [slipResetSeq, setSlipResetSeq] = useState(0);
  // Bumped when the slip on screen is done (saved or skipped): SlipReader reads
  // the next one of its queue (several pictures picked at once).
  const [slipNextSeq, setSlipNextSeq] = useState(0);
  // A skipped option slip: the option form empties itself only on its own save.
  const [optionFormKey, setOptionFormKey] = useState(0);
  const [slipZoom, setSlipZoom] = useState(false);
  const slipUrls = useMemo(() => slipPages.map((f) => URL.createObjectURL(f)), [slipPages]);
  useEffect(
    () => () => {
      for (const u of slipUrls) URL.revokeObjectURL(u);
    },
    [slipUrls]
  );

  const switchSide = (s: "buy" | "sell") => {
    setSide(s);
    if (s === "buy")
      setForm((f) => ({
        ...f,
        date_exit: "",
        price_exit: "",
        pnl_amount: "",
        pnl_percent: "",
        exit_trigger: "",
        win_loss: "P",
      }));
  };

  const iField = "text-[10px] font-mono px-2 py-1 border outline-none w-full";
  const iStyle = { background: "#0a0a0a", color: colors.text, borderColor: colors.border };

  const set =
    (k: string) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
      setForm((f) => ({ ...f, [k]: e.target.value }));

  // Broker fee estimate for what is typed. The backend applies the same
  // estimate when a fee field is left blank, so the placeholder is exactly
  // what will be charged; a typed number (from the confirmation) wins.
  const [feeEst, setFeeEst] = useState<{ buy: FeeEstimate | null; sell: FeeEstimate | null }>({
    buy: null,
    sell: null,
  });
  const pickedMarket = resolve.status === "resolved" ? (resolve.picked?.market ?? "") : "";
  const pickedCcy = resolve.status === "resolved" ? (resolve.picked?.currency ?? "") : "";
  useEffect(() => {
    const vol = Number.parseFloat(form.volume);
    const pe = Number.parseFloat(form.price_entry);
    const px = Number.parseFloat(form.price_exit);
    if (!form.account_id || !form.symbol || !(vol > 0)) {
      setFeeEst({ buy: null, sell: null });
      return;
    }
    const ctl = new AbortController();
    const base = {
      account_id: form.account_id,
      symbol: form.symbol.toUpperCase(),
      qty: vol,
      ...(pickedMarket ? { market: pickedMarket } : {}),
      ...(pickedCcy ? { currency: pickedCcy } : {}),
    };
    const t = setTimeout(async () => {
      const [buy, sell] = await Promise.all([
        pe > 0 ? fetchFeeEstimate({ ...base, side: "BUY", price: pe }, ctl.signal) : null,
        side === "sell" && px > 0
          ? fetchFeeEstimate({ ...base, side: "SELL", price: px }, ctl.signal)
          : null,
      ]);
      if (!ctl.signal.aborted) setFeeEst({ buy, sell });
    }, 300);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [
    form.account_id,
    form.symbol,
    form.volume,
    form.price_entry,
    form.price_exit,
    side,
    pickedMarket,
    pickedCcy,
  ]);
  const feePlaceholder = (f: FeeEstimate | null) =>
    f?.total != null ? `auto ${f.total.toFixed(2)}` : "0.00";

  const calcPnl = (f: typeof BLANK_FORM) => {
    const pe = Number.parseFloat(f.price_entry);
    const px = Number.parseFloat(f.price_exit);
    const vol = Number.parseFloat(f.volume);
    if (!Number.isNaN(pe) && !Number.isNaN(px) && !Number.isNaN(vol) && pe > 0) {
      const pnl = (px - pe) * vol;
      const pct = ((px - pe) / pe) * 100;
      const autoWL = f.win_loss === "P" ? (pnl >= 0 ? "W" : "L") : f.win_loss;
      return { ...f, pnl_amount: pnl.toFixed(2), pnl_percent: pct.toFixed(4), win_loss: autoWL };
    }
    if (!f.price_exit && f.win_loss !== "P") return { ...f, win_loss: "P" };
    return f;
  };

  const handleNumBlur = () => setForm((f) => calcPnl(f));

  const autoFillSector = async (sym: string, accountId: string) => {
    const isCurrent = sectorLookups.current.start();
    const list = sectorListFor(accountId);
    try {
      const r = await fetch(`/api/stock/sector/${encodeURIComponent(sym)}`);
      if (!r.ok) return;
      const d = await r.json();
      if (!isCurrent()) return;
      // The backend answers in both vocabularies (SET codes and GICS labels)
      // plus the asset class, because a symbol alone cannot say which list the
      // account uses. Whichever candidate this account offers is the answer —
      // the two lists share only ETF and Other, so there is no ambiguity.
      const candidates: string[] = [d.set_sector, d.us_sector].filter(
        (x): x is string => typeof x === "string" && x.length > 0
      );
      const match = candidates.find((c) => list.includes(c));
      // Nothing decisive → leave it blank for the user rather than filing the
      // trade under a sector nobody chose.
      setForm((f) => ({ ...f, sector: match && match !== "Other" ? match : "" }));
    } catch {
      /* the picker stays on screen either way */
    }
  };

  const handleSymbolBlur = () => {
    // Leaving the field without an edit keeps the answer (or the pick) it has.
    if (resolve.status === "idle" || (resolve.status === "none" && !resolve.override))
      resolveSymbol(form.symbol, form.account_id);
  };

  const resolveSymbol = async (raw: string, accountId: string, fromSlip = false) => {
    clearResolve();
    const sym = raw.trim().toUpperCase();
    if (!sym) return;
    const isCurrent = lookups.current.start();
    setResolve({ status: "loading" });
    try {
      const d = await apiGet<{ matches?: ResolveMatch[] }>(
        `/api/v2/portfolio/resolve-symbol?q=${encodeURIComponent(sym)}&account_id=${encodeURIComponent(accountId)}`
      );
      if (!isCurrent()) return;
      const next = readMatches(Array.isArray(d.matches) ? d.matches : [], sym, fromSlip);
      setResolve(next);
      if (next.status === "resolved") autoFillSector(next.picked.resolved_symbol, accountId);
    } catch {
      if (!isCurrent()) return;
      // Resolver down or refused → don't block the form. It is not "not found":
      // the symbol is saved as typed, and the line under the field says so.
      setResolve({ status: "none", override: true, unasked: true });
      autoFillSector(sym, accountId);
    }
    setSaveErr((e) => (e === LOOKUP_PENDING ? "" : e));
  };

  const fillFromSlip = (res: SlipResult) => {
    if (isOptionSlip(res.form)) {
      setInstrument("option");
      setOptionSlip({
        form: res.form,
        shas: res.image_sha256s ?? (res.image_sha256 ? [res.image_sha256] : []),
        seq: Date.now(),
      });
      return;
    }
    const s = res.form as SlipForm | null;
    if (!s) return;
    setInstrument("stock");
    const accountId =
      s.account_hint && accounts.some((a) => a.id === s.account_hint)
        ? s.account_hint
        : form.account_id;
    setSide(s.side);
    setForm({
      ...BLANK_FORM,
      account_id: accountId,
      symbol: s.symbol,
      volume: s.volume,
      note: s.note,
      date_entry: s.date_entry ?? "",
      price_entry: s.price_entry ?? "",
      fee_entry: s.fee_entry ?? "",
      date_exit: s.date_exit ?? "",
      price_exit: s.price_exit ?? "",
      fee_exit: s.fee_exit ?? "",
    });
    const fee = (s.side === "buy" ? s.fee_entry : s.fee_exit) ?? "";
    setSlipFees(s.fee_breakdown && fee ? { fee, side: s.side, items: s.fee_breakdown } : null);
    setSlipSrc(res.image_sha256 ? { sha: res.image_sha256, symbol: s.symbol } : null);
    setSlipWallet(s.settlement_wallet ?? null);
    setWallet("");
    setSaveOk(false);
    setSaveErr("");
    // What the slip filled is on screen to be checked, not behind a toggle.
    if (fee) showExtra("vat");
    if (s.note) showExtra("note");
    if (s.symbol) resolveSymbol(s.symbol, accountId, true);
    else clearResolve();
  };

  // A stock SELL of something the account holds is a sale from its lots —
  // the same /sell path as POSITIONS, so average cost and the lot history stay
  // one story. Typing the whole round trip is only for a position the book
  // never had.
  const heldQ = useQuery({
    ...portfolioQueries.openPositions("USD", form.account_id),
    enabled: instrument === "stock" && side === "sell" && !!form.symbol,
  });
  const heldLots: Trade[] = (heldQ.data?.positions ?? []).filter(
    (t) => t.symbol.toUpperCase() === form.symbol.trim().toUpperCase()
  );
  const heldQty = heldLots.reduce((s, l) => s + l.volume, 0);
  const heldAvg = heldQty
    ? heldLots.reduce((s, l) => s + l.volume * l.price_entry, 0) / heldQty
    : undefined;
  const [sellFromLots, setSellFromLots] = useState(false);

  const pickMatch = (m: ResolveMatch) => {
    setResolve((r) => ({
      status: "resolved",
      picked: m,
      matches: r.status === "multi" || r.status === "resolved" ? r.matches : [m],
    }));
    autoFillSector(m.resolved_symbol, form.account_id);
  };

  const doImport = async (file: File) => {
    if (!file.name.endsWith(".xlsx")) {
      setXlError("Please upload an .xlsx file");
      return;
    }
    setXlLoading(true);
    setXlResult(null);
    setXlError("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const r = await fetch("/api/v2/portfolio/import/excel", { method: "POST", body: fd });
      const d = await r.json();
      if (!r.ok) setXlError(d.detail || d.error || "Import failed");
      else setXlResult(d);
    } catch (e: unknown) {
      setXlError(e instanceof Error ? e.message : "Network error");
    } finally {
      setXlLoading(false);
    }
  };

  /** Empty the stock form and the slip, for the next order. `saved`: it was
   *  kept — say so at the top and go back up to the slip box (on a phone SAVE /
   *  ยืนยัน sits a long scroll below it, and the page looked unchanged). */
  const startNextEntry = (saved: boolean, advance = saved) => {
    if (advance) setSlipNextSeq((n) => n + 1);
    setForm({ ...BLANK_FORM, account_id: form.account_id });
    clearResolve();
    setSlipFees(null);
    setSlipSrc(null);
    setWallet("");
    setSlipWallet(null);
    setOptionSlip(null);
    setSlipResetSeq((n) => n + 1);
    autoVolume.current = null;
    setSaveOk(saved);
    setSaveErr("");
    setNextReady(saved);
    // The form also opens over other pages: what they show of the book is read again.
    if (saved) {
      void qc.invalidateQueries({ queryKey: ["portfolio"] });
      setWritten((n) => n + 1);
    }
    if (saved) scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  };

  const doSave = async () => {
    if (!form.symbol || !form.date_entry || !form.price_entry || !form.volume) {
      setSaveErr("Symbol, Date Entry, Price Entry and Volume are required");
      return;
    }
    if (stopRequired && !form.strategy_name) {
      // TRADE GUARD report: untagged buys held 18 of 21 rule breaks, and the
      // time stop needs the tag to know a Value/Core hold from a swing trade.
      setSaveErr("A buy needs a STRATEGY — Value or Core for a long hold");
      return;
    }
    if (stopRequired) {
      const sl = Number.parseFloat(form.price_stoploss);
      const px = Number.parseFloat(form.price_entry);
      if (!(sl > 0)) {
        setSaveErr("A buy needs a STOP LOSS — pick the symbol to fill it, or type one");
        return;
      }
      if (px > 0 && sl >= px) {
        setSaveErr("STOP LOSS must be below the buy price");
        return;
      }
    }
    if (side === "sell" && (!form.date_exit || !form.price_exit)) {
      setSaveErr("SELL trade requires Date Exit and Price Exit");
      return;
    }
    const notReady = lookupRefusal(resolve);
    if (notReady) {
      setSaveErr(notReady);
      if (resolve.status === "idle") resolveSymbol(form.symbol, form.account_id);
      return;
    }
    setSaving(true);
    setSaveOk(false);
    setSaveErr("");
    try {
      const picked = resolve.status === "resolved" ? resolve.picked : null;
      const body: Record<string, unknown> = {
        ...(book ? { book } : {}),
        account_id: form.account_id,
        symbol: form.symbol.toUpperCase(),
        resolved_symbol: picked?.resolved_symbol ?? null,
        market: picked?.market ?? null,
        currency: picked?.currency ?? null,
        sector: form.sector,
        date_entry: form.date_entry,
        date_exit: form.date_exit || null,
        price_entry: Number.parseFloat(form.price_entry) || 0,
        price_exit: form.price_exit ? Number.parseFloat(form.price_exit) : null,
        price_stoploss: form.price_stoploss ? Number.parseFloat(form.price_stoploss) : null,
        price_target: form.price_target ? Number.parseFloat(form.price_target) : null,
        volume: Number.parseFloat(form.volume) || 0,
        pnl_amount: form.pnl_amount ? Number.parseFloat(form.pnl_amount) : null,
        win_loss: form.win_loss,
        pnl_percent: form.pnl_percent ? Number.parseFloat(form.pnl_percent) : null,
        strategy_name: form.strategy_name,
        entry_trigger: form.entry_trigger,
        exit_trigger: form.exit_trigger,
        is_reinvest: form.is_reinvest,
        note: form.note,
        // Blank → the backend applies the broker estimate shown as placeholder.
        ...(form.fee_entry !== "" ? { fee_entry: Number.parseFloat(form.fee_entry) || 0 } : {}),
        ...(side === "sell" && form.fee_exit !== ""
          ? { fee_exit: Number.parseFloat(form.fee_exit) || 0 }
          : {}),
        ...(slipFees?.side === "buy" && slipFees.fee === form.fee_entry
          ? { fee_entry_breakdown: slipFees.items }
          : {}),
        ...(slipFees?.side === "sell" && side === "sell" && slipFees.fee === form.fee_exit
          ? { fee_exit_breakdown: slipFees.items }
          : {}),
        ...(slipSrc && slipSrc.symbol === form.symbol.toUpperCase()
          ? { slip_sha256: slipSrc.sha }
          : {}),
        ...(wallet ? { [side === "sell" ? "wallet_exit" : "wallet_entry"]: wallet } : {}),
        ...(slipWallet ? { settlement_label: slipWallet } : {}),
      };
      const r = await fetch("/api/v2/portfolio/trades", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const d = await r.json();
      if (!r.ok) {
        // A refusal can be `{detail: {code, detail}}` (wrong book) — show its sentence.
        const why = typeof d.detail === "object" && d.detail ? d.detail.detail : d.detail;
        setSaveErr(String(why || d.error || "Save failed"));
        return;
      }
      startNextEntry(true);
      invalidateLedger();
    } catch (e: unknown) {
      setSaveErr(e instanceof Error ? e.message : "Network error");
    } finally {
      setSaving(false);
    }
  };

  const inputCls = `${iField} border`;

  return (
    // Fills the PORT content box and scrolls inside it. A fixed
    // `calc(100vh - 200px)` cut SAVE off on a phone, where the header rows are
    // taller than 200px and 100vh counts the browser's own toolbar; the bottom
    // pad keeps SAVE clear of the home indicator. On a phone the entry form is a
    // flex column whose SAVE row sticks to the bottom edge (so no pad there), and
    // `touch-form` (globals.css) gives its controls finger sizes.
    <div
      ref={scrollRef}
      className={`touch-form h-full overflow-y-auto overscroll-contain pb-[max(env(safe-area-inset-bottom),64px)] ${
        mode === "manual" ? "max-md:pb-0" : ""
      }`}
    >
      {variant === "full" && (
        <div
          className="flex items-center gap-px px-3 pt-2 pb-0 border-b"
          style={{ borderColor: colors.border }}
        >
          {(["excel", "manual"] as const).map((m) => (
            <button
              aria-pressed={mode === m}
              type="button"
              key={m}
              onClick={() => setMode(m)}
              className="text-[9px] px-3 py-1 font-bold uppercase tracking-widest"
              style={{
                color: mode === m ? colors.accent : colors.textSecondary,
                borderBottom: mode === m ? `2px solid ${colors.accent}` : "2px solid transparent",
              }}
            >
              {m === "excel" ? "📥 EXCEL" : "✏️ MANUAL"}
            </button>
          ))}
        </div>
      )}

      {/* ── EXCEL MODE ── */}
      {mode === "excel" && (
        <div className="p-4 space-y-3">
          <div className="text-[9px]" style={{ color: colors.textSecondary }}>
            Supports:{" "}
            <span style={{ color: colors.text }}>
              Finansia · Dime · InnovestX · Income&amp;expenses
            </span>
            <span className="ml-2 opacity-60">— Idempotent, safe to re-run</span>
          </div>
          <button
            type="button"
            className="border-2 border-dashed flex flex-col items-center justify-center py-10 w-full cursor-pointer transition-all"
            style={{
              borderColor: dragOver ? colors.accent : colors.border,
              background: dragOver ? `${colors.accent}08` : "transparent",
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              const f = e.dataTransfer.files[0];
              if (f) doImport(f);
            }}
            onClick={() => fileRef.current?.click()}
          >
            {xlLoading ? (
              <Loader2 className="h-8 w-8 animate-spin mb-2" style={{ color: colors.accent }} />
            ) : (
              <Upload
                className="h-8 w-8 mb-2"
                style={{ color: dragOver ? colors.accent : colors.textSecondary }}
              />
            )}
            <div
              className="text-[11px] font-bold"
              style={{ color: dragOver ? colors.accent : colors.text }}
            >
              {xlLoading ? "Importing…" : "Drop Portfolio Performance.xlsx here"}
            </div>
            <div className="text-[9px] mt-1" style={{ color: colors.textSecondary }}>
              {xlLoading ? "Parsing sheets, please wait…" : "or click to browse"}
            </div>
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".xlsx"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) doImport(f);
            }}
          />
          {xlResult && (
            <div
              className="border p-3"
              style={{ borderColor: "#22c55e44", background: "#22c55e08" }}
            >
              <div
                className="flex items-center gap-1.5 text-[10px] font-bold mb-1"
                style={{ color: "#4ade80" }}
              >
                <CheckCircle className="h-3.5 w-3.5" /> Import successful
              </div>
              <div className="text-[9px] font-mono grid grid-cols-2 gap-x-4">
                {Object.entries(xlResult.inserted as Record<string, number>).map(([k, v]) => (
                  <span key={k} style={{ color: colors.textSecondary }}>
                    {k}: <span style={{ color: colors.text }}>{v} new</span>
                    {xlResult.parsed?.[k] !== undefined && (
                      <span> / {xlResult.parsed[k]} parsed</span>
                    )}
                  </span>
                ))}
              </div>
            </div>
          )}
          {xlError && (
            <div
              className="border p-3"
              style={{ borderColor: "#ef444444", background: "#ef444408" }}
            >
              <div className="flex items-center gap-1.5 text-[10px]" style={{ color: "#f87171" }}>
                <AlertTriangle className="h-3 w-3" /> {xlError}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── MANUAL MODE ── */}
      {mode === "manual" && (
        <div
          className={`p-3 gap-4 max-md:flex max-md:min-h-full max-md:flex-col max-md:gap-0 max-md:pb-0 ${
            slipUrls.length
              ? "grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(320px,44%)] items-start"
              : ""
          }`}
        >
          <div className="space-y-3 min-w-0 max-md:contents">
            {nextReady && (
              <div className="text-[10px] font-bold flex items-center gap-1 text-bb-up-soft">
                <CheckCircle className="h-3 w-3" /> Saved — form cleared, ready for the next
              </div>
            )}
            <SlipReader
              colors={colors}
              onFill={(r) => {
                setNextReady(false);
                fillFromSlip(r);
              }}
              onPages={setSlipPages}
              onTransfer={onTransferSlip}
              resetSeq={slipResetSeq}
              nextSeq={slipNextSeq}
              onSkip={() => {
                setOptionFormKey((n) => n + 1);
                startNextEntry(false, true);
              }}
            />

            {/* What is being entered: instrument, then side */}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <div className="flex items-center gap-3">
                {/* Options are not entered for a fund yet (plans/fund-book.md). */}
                {(book ? (["stock"] as const) : (["stock", "option"] as const)).map((k) => (
                  <button
                    aria-pressed={instrument === k}
                    type="button"
                    key={k}
                    onClick={() => setInstrument(k)}
                    className="text-[10px] font-bold tracking-widest"
                    style={{
                      color: instrument === k ? colors.accent : colors.textSecondary,
                      textDecoration: instrument === k ? "underline" : "none",
                      textUnderlineOffset: 3,
                    }}
                  >
                    {k === "stock" ? "STOCK" : "OPTION"}
                  </button>
                ))}
              </div>
              {instrument === "stock" && (
                <div className="flex items-center gap-1">
                  {(["buy", "sell"] as const).map((s) => {
                    const active = side === s;
                    const c = s === "buy" ? "#4ade80" : "#f87171";
                    return (
                      <button
                        type="button"
                        key={s}
                        onClick={() => switchSide(s)}
                        className="text-[10px] px-4 py-1 border font-bold tracking-widest"
                        style={{
                          borderColor: active ? c : colors.border,
                          color: active ? c : colors.textSecondary,
                          background: active ? `${c}18` : "transparent",
                        }}
                      >
                        {s === "buy" ? "▲ BUY" : "▼ SELL"}
                      </button>
                    );
                  })}
                  <span className="text-[8px] ml-2" style={{ color: colors.textSecondary }}>
                    {side === "buy"
                      ? ""
                      : heldQty > 0
                        ? "or record a past round trip below"
                        : "a closed round trip — needs the sell date and price"}
                  </span>
                </div>
              )}
            </div>

            {instrument === "option" && (
              <OptionEntryForm
                key={optionFormKey}
                colors={colors}
                accounts={accounts}
                defaultAccountId={accounts.find((a) => a.currency === "USD")?.id ?? form.account_id}
                slip={optionSlip}
                prefill={optionPrefill}
                onSaved={() => {
                  // The form empties itself; the slip pictures, the reading and a
                  // prefill held up here go too — or the next screenshot is read
                  // as the other half of the order just saved.
                  startNextEntry(true);
                  onOptionPrefillDone?.();
                }}
              />
            )}

            {instrument === "stock" && (
              <>
                {side === "sell" && heldQty > 0 && (
                  <div className="flex items-center gap-3 text-[9px] font-mono">
                    <span style={{ color: colors.text }}>
                      Holding {fmtQty(heldQty)} {form.symbol.toUpperCase()} · {heldLots.length} lot
                      {heldLots.length > 1 ? "s" : ""}
                    </span>
                    <button
                      type="button"
                      className="font-bold hover:opacity-80"
                      style={{ color: "#f87171" }}
                      onClick={() => setSellFromLots(true)}
                    >
                      ▼ SELL FROM LOTS
                    </button>
                  </div>
                )}
                {sellFromLots && heldLots.length > 0 && (
                  <SellModal
                    target={heldLots[0]}
                    avgEntry={heldAvg}
                    allLots={heldLots}
                    settlementLabel={slipWallet}
                    kept={kept.get(heldLots[0].yf_symbol ?? "")}
                    reserveUnread={reserveUnread}
                    fromEntry={{
                      price: form.price_exit,
                      date: form.date_exit,
                      volume: form.volume,
                      fee: form.fee_exit,
                      sha256:
                        slipSrc && slipSrc.symbol === form.symbol.toUpperCase()
                          ? slipSrc.sha
                          : null,
                      feeItems:
                        slipFees?.side === "sell" && slipFees.fee === form.fee_exit
                          ? slipFees.items
                          : null,
                    }}
                    colors={colors}
                    onClose={() => setSellFromLots(false)}
                    onSold={() => {
                      setSellFromLots(false);
                      heldQ.refetch();
                      // The sale is kept: the slip and the SELL form were for it.
                      startNextEntry(true);
                    }}
                  />
                )}

                {/* 1 · WHAT */}
                <Section
                  n={1}
                  title="WHAT"
                  hint="sector fills itself from the symbol"
                  colors={colors}
                  right={
                    <AddToggles
                      ids={isSplit ? [] : ["sub_port"]}
                      extras={extras}
                      onToggle={toggleExtra}
                      colors={colors}
                    />
                  }
                >
                  <div className="grid gap-2 grid-cols-1 sm:grid-cols-3">
                    <Field label="ACCOUNT" required colors={colors}>
                      <select
                        className={inputCls}
                        style={iStyle}
                        value={form.account_id}
                        onChange={(e) => {
                          const acc = e.target.value;
                          // The sector came from the old account's list (ETRON vs
                          // Information Technology): drop it if the new list lacks
                          // it, and look the symbol up again in the new market.
                          setForm((f) => ({
                            ...f,
                            account_id: acc,
                            sector: sectorListFor(acc).includes(f.sector) ? f.sector : "",
                            // The tag names a sub-account of the account left behind.
                            note: splitNote(f.note).rest,
                          }));
                          clearResolve();
                          if (form.symbol.trim()) resolveSymbol(form.symbol, acc);
                        }}
                      >
                        {accounts.map((a) => (
                          <option key={a.id} value={a.id}>
                            {COUNTRY_FLAG[a.country] ?? "🌐"} {a.name.toUpperCase()}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="SYMBOL" required colors={colors}>
                      <input
                        className={inputCls}
                        style={iStyle}
                        placeholder="SCB, AAPL, BTCTHB"
                        value={form.symbol}
                        onChange={(e) => {
                          clearResolve();
                          set("symbol")(e);
                        }}
                        onBlur={handleSymbolBlur}
                      />
                    </Field>
                    <Field label="SECTOR" note="auto" colors={colors}>
                      <select
                        className={inputCls}
                        style={iStyle}
                        value={form.sector}
                        onChange={set("sector")}
                      >
                        <option value="">—</option>
                        {sectorList.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </Field>
                  </div>

                  {/* Symbol resolver status */}
                  {resolve.status !== "idle" && (
                    <div className="space-y-1">
                      {resolve.status === "loading" && (
                        <span
                          className="inline-flex items-center gap-1 text-[9px]"
                          style={{ color: colors.textSecondary }}
                        >
                          <Loader2 className="h-3 w-3 animate-spin" /> looking up symbol…
                        </span>
                      )}
                      {resolve.status === "resolved" && (
                        <span
                          className="inline-flex items-center gap-1.5 text-[9px] font-mono px-2 py-0.5 border"
                          style={{
                            borderColor: "#22c55e44",
                            background: "#22c55e10",
                            color: "#4ade80",
                          }}
                        >
                          <CheckCircle className="h-3 w-3" />
                          {resolve.picked.resolved_symbol} · {resolve.picked.market}
                          {resolve.picked.currency ? ` · ${resolve.picked.currency}` : ""}
                          {resolve.picked.name ? ` — ${resolve.picked.name}` : ""}
                        </span>
                      )}
                      {resolve.status === "multi" && (
                        <div
                          className="border"
                          style={{ borderColor: colors.border, maxWidth: 420 }}
                        >
                          <div
                            className="text-[8px] px-2 py-1 font-bold"
                            style={{ color: "#facc15", borderBottom: `1px solid ${colors.border}` }}
                          >
                            on {resolve.matches.length} markets — pick one
                          </div>
                          {resolve.matches.map((m) => (
                            <button
                              type="button"
                              key={m.resolved_symbol}
                              onClick={() => pickMatch(m)}
                              className="flex w-full items-center justify-between px-2 py-1 text-[9px] font-mono hover:opacity-70"
                              style={{
                                color: colors.text,
                                borderBottom: `1px solid ${colors.border}`,
                              }}
                            >
                              <span>
                                {m.resolved_symbol}
                                <span className="ml-2" style={{ color: colors.textSecondary }}>
                                  {m.name}
                                </span>
                              </span>
                              <span style={{ color: colors.textSecondary }}>
                                {m.exchange || m.market}
                                {m.currency ? ` · ${m.currency}` : ""}
                              </span>
                            </button>
                          ))}
                        </div>
                      )}
                      {resolve.status === "none" && (
                        <span className="inline-flex items-center gap-2 text-[9px]">
                          <span
                            className="inline-flex items-center gap-1 px-2 py-0.5 border"
                            style={{
                              borderColor: "#facc1544",
                              background: "#facc1510",
                              color: "#facc15",
                            }}
                          >
                            <AlertTriangle className="h-3 w-3" />
                            {resolve.override
                              ? `${resolve.unasked ? "symbol lookup did not answer — " : ""}saved as "${form.symbol.toUpperCase()}", as typed`
                              : "not found on this account's market"}
                          </span>
                          {!resolve.override && (
                            <button
                              type="button"
                              className="px-2 py-0.5 border text-[9px] hover:opacity-80"
                              style={{ borderColor: colors.border, color: colors.textSecondary }}
                              onClick={() => setResolve({ status: "none", override: true })}
                            >
                              USE AS TYPED
                            </button>
                          )}
                        </span>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-end gap-3">
                    {form.account_id && (
                      <div className="w-full max-w-xs">
                        <WalletSelect
                          accountId={form.account_id}
                          currency={
                            (resolve.status === "resolved" ? resolve.picked.currency : null) ??
                            activeAccount?.currency
                          }
                          symbol={form.symbol}
                          label={slipWallet}
                          value={wallet}
                          onChange={setWallet}
                          colors={colors}
                          caption={side === "sell" ? "WALLET (proceeds to)" : "WALLET (paid from)"}
                        />
                      </div>
                    )}
                    {(extras.sub_port || isSplit) && (
                      <div style={{ width: 220 }}>
                        <Field label="SUB-PORT" colors={colors}>
                          <SubPortSelect
                            accountId={form.account_id}
                            value={splitNote(form.note).subPort}
                            onChange={(v) =>
                              setForm((f) => ({
                                ...f,
                                note: composeNote(v, splitNote(f.note).rest),
                              }))
                            }
                            colors={colors}
                            inputStyle={{
                              ...iStyle,
                              padding: "3px 6px",
                              fontSize: 10,
                              width: "100%",
                              border: `1px solid ${colors.border}`,
                            }}
                          />
                        </Field>
                      </div>
                    )}
                    <label
                      className="flex items-center gap-1.5 cursor-pointer text-[9px] font-bold select-none pb-1"
                      style={{ color: form.is_reinvest ? "#c084fc" : colors.textSecondary }}
                      title="Bought with a dividend (DRIP) — shown in CASH as ลงทุนต่อ, needs no stop"
                    >
                      <input
                        type="checkbox"
                        className="w-3 h-3 accent-purple-400"
                        checked={form.is_reinvest}
                        onChange={(e) => setForm((f) => ({ ...f, is_reinvest: e.target.checked }))}
                      />
                      REINVEST
                    </label>
                  </div>
                </Section>

                {/* 2 · PRICE & SIZE */}
                <Section
                  n={2}
                  title={side === "sell" ? "PRICE, SIZE, RESULT" : "PRICE & SIZE"}
                  hint="empty fee = broker estimate"
                  colors={colors}
                  right={
                    <AddToggles
                      ids={["vat"]}
                      extras={extras}
                      onToggle={toggleExtra}
                      colors={colors}
                    />
                  }
                >
                  <div className="grid gap-2 grid-cols-1 sm:grid-cols-3">
                    <Field label="BUY DATE" required colors={colors}>
                      <input
                        type="date"
                        className={inputCls}
                        style={iStyle}
                        value={form.date_entry}
                        onChange={set("date_entry")}
                      />
                    </Field>
                    <Field label="BUY PRICE" required colors={colors}>
                      <NumInput
                        className={inputCls}
                        style={iStyle}
                        placeholder="0.00"
                        step="any"
                        value={form.price_entry}
                        onChange={set("price_entry")}
                        onBlur={handleNumBlur}
                      />
                    </Field>
                    <Field
                      label="VOLUME"
                      required
                      note={
                        autoVolume.current != null && form.volume === autoVolume.current
                          ? "from SIZE / RISK"
                          : undefined
                      }
                      colors={colors}
                    >
                      <NumInput
                        className={inputCls}
                        style={iStyle}
                        placeholder="0"
                        step="any"
                        value={form.volume}
                        onChange={set("volume")}
                        onBlur={handleNumBlur}
                      />
                    </Field>
                  </div>
                  {side === "sell" && (
                    <div className="grid gap-2 grid-cols-2 sm:grid-cols-4">
                      <Field label="SELL DATE" required colors={colors}>
                        <input
                          type="date"
                          className={inputCls}
                          style={iStyle}
                          value={form.date_exit}
                          onChange={set("date_exit")}
                        />
                      </Field>
                      <Field label="SELL PRICE" required colors={colors}>
                        <NumInput
                          className={inputCls}
                          style={iStyle}
                          placeholder="0.00"
                          step="any"
                          value={form.price_exit}
                          onChange={set("price_exit")}
                          onBlur={handleNumBlur}
                        />
                      </Field>
                      <Field label="P&L" note="auto" colors={colors}>
                        <NumInput
                          allowNegative
                          className={inputCls}
                          style={{
                            ...iStyle,
                            color: form.pnl_amount
                              ? Number.parseFloat(form.pnl_amount) >= 0
                                ? "#4ade80"
                                : "#f87171"
                              : colors.text,
                          }}
                          placeholder="auto"
                          step="any"
                          value={form.pnl_amount}
                          onChange={set("pnl_amount")}
                        />
                      </Field>
                      <Field label="RESULT" required colors={colors}>
                        <select
                          className={inputCls}
                          style={iStyle}
                          value={form.win_loss}
                          onChange={set("win_loss")}
                        >
                          <option value="P">P — open</option>
                          <option value="W">W — win</option>
                          <option value="L">L — loss</option>
                        </select>
                      </Field>
                    </div>
                  )}
                  {extras.vat && (
                    <div className="grid gap-2 grid-cols-2 sm:grid-cols-3">
                      <Field
                        label="BUY FEE"
                        title={feeBreakdown(feeEst.buy)}
                        color="#facc15"
                        colors={colors}
                      >
                        <NumInput
                          className={inputCls}
                          style={{ ...iStyle, color: "#facc15" }}
                          placeholder={feePlaceholder(feeEst.buy)}
                          step="any"
                          value={form.fee_entry}
                          onChange={set("fee_entry")}
                        />
                      </Field>
                      {side === "sell" && (
                        <Field
                          label="SELL FEE"
                          title={feeBreakdown(feeEst.sell)}
                          color="#facc15"
                          colors={colors}
                        >
                          <NumInput
                            className={inputCls}
                            style={{ ...iStyle, color: "#facc15" }}
                            placeholder={feePlaceholder(feeEst.sell)}
                            step="any"
                            value={form.fee_exit}
                            onChange={set("fee_exit")}
                          />
                        </Field>
                      )}
                    </div>
                  )}
                  {(feeEst.buy?.total != null || feeEst.sell?.total != null) && (
                    <div className="text-[8px] font-mono" style={{ color: colors.textSecondary }}>
                      FEES · {feeEst.buy?.basis ?? feeEst.sell?.basis}
                      {feeEst.buy?.total != null &&
                        ` · buy ${(form.fee_entry !== "" ? Number.parseFloat(form.fee_entry) || 0 : feeEst.buy.total).toFixed(2)} (${form.fee_entry !== "" ? "typed" : feeBreakdown(feeEst.buy)})`}
                      {side === "sell" &&
                        feeEst.sell?.total != null &&
                        ` · sell ${(form.fee_exit !== "" ? Number.parseFloat(form.fee_exit) || 0 : feeEst.sell.total).toFixed(2)} (${form.fee_exit !== "" ? "typed" : feeBreakdown(feeEst.sell)})`}
                      {" · "}not in cost; P&amp;L is after the sell fee
                    </div>
                  )}
                  {form.pnl_amount && (
                    <div
                      className="text-[10px] font-mono text-right"
                      style={{
                        color: Number.parseFloat(form.pnl_amount) >= 0 ? "#4ade80" : "#f87171",
                      }}
                    >
                      P&L: {Number.parseFloat(form.pnl_amount) >= 0 ? "+" : ""}
                      {Number.parseFloat(form.pnl_amount).toFixed(2)}
                      {form.pnl_percent &&
                        ` (${Number.parseFloat(form.pnl_percent) >= 0 ? "+" : ""}${Number.parseFloat(form.pnl_percent).toFixed(2)}%)`}
                    </div>
                  )}
                </Section>

                {/* 3 · RISK */}
                {(side === "buy" || showStop || extras.target) && (
                  <Section
                    n={3}
                    title="RISK & SIZE"
                    hint={
                      stopRequired
                        ? "a buy needs a stop — the ATR stop is filled in · max loss sizes the volume"
                        : undefined
                    }
                    colors={colors}
                    right={
                      <AddToggles
                        ids={stopRequired ? ["target"] : ["stop_loss", "target"]}
                        extras={extras}
                        onToggle={toggleExtra}
                        colors={colors}
                      />
                    }
                  >
                    {(showStop || extras.target) && (
                      <div className="grid gap-2 grid-cols-2 sm:grid-cols-3">
                        {showStop && (
                          <Field
                            label="STOP LOSS"
                            required={stopRequired}
                            note={
                              stopRequired &&
                              autoStop.current != null &&
                              form.price_stoploss === autoStop.current
                                ? "auto"
                                : undefined
                            }
                            color="#f87171"
                            colors={colors}
                          >
                            <NumInput
                              className={inputCls}
                              style={{ ...iStyle, color: "#f87171" }}
                              placeholder="0.00"
                              step="any"
                              value={form.price_stoploss}
                              onChange={set("price_stoploss")}
                            />
                          </Field>
                        )}
                        {extras.target && (
                          <Field label="TARGET" color="#4ade80" colors={colors}>
                            <NumInput
                              className={inputCls}
                              style={{ ...iStyle, color: "#4ade80" }}
                              placeholder="0.00"
                              step="any"
                              value={form.price_target}
                              onChange={set("price_target")}
                            />
                          </Field>
                        )}
                      </div>
                    )}
                    {side === "buy" && resolve.status !== "resolved" && (
                      <div className="text-[9px]" style={{ color: colors.textSecondary }}>
                        SIZE / RISK shows here once the symbol is found (✓)
                      </div>
                    )}
                    {side === "buy" && resolve.status === "resolved" && (
                      <GuardSizePicker
                        symbol={resolve.picked.resolved_symbol}
                        price={Number.parseFloat(form.price_entry) || null}
                        currency={pickedCcy || activeAccount?.currency || null}
                        accountId={form.account_id}
                        manualStop={
                          form.price_stoploss !== autoStop.current
                            ? Number.parseFloat(form.price_stoploss) || null
                            : null
                        }
                        formStop={Number.parseFloat(form.price_stoploss) || null}
                        colors={colors}
                        onVolume={(v) => {
                          // A picked volume (S/M/L, a RISK row) is still the picker's, not
                          // typed — so a later RISK answer may replace it.
                          const val = String(Number(v.toFixed(7)));
                          autoVolume.current = val;
                          setForm((f) => calcPnl({ ...f, volume: val }));
                        }}
                        onAutoVolume={(v) => {
                          const val = String(Number(v.toFixed(7)));
                          setForm((f) => {
                            const typed =
                              f.volume !== "" &&
                              f.volume !== "0" &&
                              f.volume !== autoVolume.current;
                            if (typed) return f;
                            autoVolume.current = val;
                            return calcPnl({ ...f, volume: val });
                          });
                        }}
                        onStop={(stop) => {
                          showExtra("stop_loss");
                          const v = String(Number(stop.toFixed(4)));
                          autoStop.current = v;
                          setForm((f) => ({ ...f, price_stoploss: v }));
                        }}
                        onAutoStop={(stop) => {
                          const v = String(Number(stop.toFixed(4)));
                          setForm((f) => {
                            if (f.price_stoploss !== "" && f.price_stoploss !== autoStop.current)
                              return f;
                            autoStop.current = v;
                            return { ...f, price_stoploss: v };
                          });
                        }}
                      />
                    )}
                  </Section>
                )}

                {/* 4 · WHY */}
                <Section
                  n={side === "buy" || showStop || extras.target ? 4 : 3}
                  title="WHY"
                  colors={colors}
                  right={
                    <AddToggles
                      ids={["entry_trigger", "note"]}
                      extras={extras}
                      onToggle={toggleExtra}
                      colors={colors}
                    />
                  }
                >
                  <div className="grid gap-2 grid-cols-1 sm:grid-cols-3">
                    <Field
                      label="STRATEGY"
                      required={stopRequired}
                      note={stopRequired ? "long hold = Value / Core" : undefined}
                      colors={colors}
                    >
                      <select
                        className={inputCls}
                        style={iStyle}
                        value={form.strategy_name}
                        onChange={set("strategy_name")}
                      >
                        <option value="">—</option>
                        {STRATEGIES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </Field>
                    {extras.entry_trigger && (
                      <Field label="ENTRY TRIGGER" colors={colors}>
                        <input
                          className={inputCls}
                          style={iStyle}
                          placeholder="broke the 52-week high"
                          value={form.entry_trigger}
                          onChange={set("entry_trigger")}
                        />
                      </Field>
                    )}
                    {side === "sell" && (
                      <Field label="EXIT TRIGGER" colors={colors}>
                        <input
                          className={inputCls}
                          style={iStyle}
                          placeholder="hit target, stopped out"
                          value={form.exit_trigger}
                          onChange={set("exit_trigger")}
                        />
                      </Field>
                    )}
                  </div>
                  {extras.note && (
                    <Field label="NOTE" colors={colors}>
                      <textarea
                        className="text-[10px] font-mono px-2 py-1 border outline-none w-full resize-none"
                        style={{ ...iStyle, height: 48 }}
                        placeholder="note…"
                        value={splitNote(form.note).rest}
                        onChange={(e) =>
                          setForm((f) => ({
                            ...f,
                            note: composeNote(splitNote(f.note).subPort, e.target.value),
                          }))
                        }
                      />
                    </Field>
                  )}
                </Section>

                <EntryValueCheck
                  side={side}
                  symbol={form.symbol}
                  price={side === "sell" ? form.price_exit : form.price_entry}
                  qty={form.volume}
                  fee={side === "sell" ? form.fee_exit : form.fee_entry}
                  estimate={side === "sell" ? feeEst.sell : feeEst.buy}
                  slipItems={
                    slipFees &&
                    slipFees.side === side &&
                    slipFees.fee === (side === "sell" ? form.fee_exit : form.fee_entry)
                      ? slipFees.items
                      : null
                  }
                  currency={pickedCcy || activeAccount?.currency || ""}
                  colors={colors}
                />

                <div className="flex flex-wrap items-center gap-2 pt-1 max-md:sticky max-md:bottom-0 max-md:z-10 max-md:order-last max-md:-mx-3 max-md:!mt-auto max-md:border-t max-md:border-bb-border max-md:bg-bb-bg max-md:px-3 max-md:py-2">
                  <button
                    type="button"
                    onClick={doSave}
                    disabled={saving}
                    className="flex items-center gap-1.5 text-[10px] px-4 py-1.5 border font-bold hover:opacity-80 disabled:opacity-40 max-md:text-[15px]"
                    style={{
                      borderColor: colors.accent,
                      color: colors.accent,
                      background: `${colors.accent}18`,
                    }}
                  >
                    {saving ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <CheckCircle className="h-3 w-3" />
                    )}
                    {saving ? "SAVING…" : "SAVE TRADE"}
                  </button>
                  <button
                    type="button"
                    onClick={() => startNextEntry(false)}
                    className="text-[9px] px-3 py-1.5 border hover:opacity-80"
                    style={{ borderColor: colors.border, color: colors.textSecondary }}
                    title="Clear the form and the slip"
                  >
                    CLEAR
                  </button>
                  {saveOk && (
                    <span
                      className="text-[10px] font-bold flex items-center gap-1"
                      style={{ color: "#4ade80" }}
                    >
                      <CheckCircle className="h-3 w-3" /> Saved
                    </span>
                  )}
                  {saveErr && (
                    <span
                      className="text-[9px] flex items-center gap-1"
                      style={{ color: "#f87171" }}
                    >
                      <AlertTriangle className="h-3 w-3" /> {saveErr}
                    </span>
                  )}
                </div>
              </>
            )}
          </div>

          {/* The slip, large, beside the form — only while one is loaded */}
          {slipUrls.length > 0 && (
            <aside
              className="lg:sticky lg:top-0 border min-w-0 max-md:my-3"
              style={{ borderColor: colors.border, background: "#050505" }}
            >
              <div
                className="flex items-center justify-between gap-2 px-2 py-1 border-b text-[9px]"
                style={{ borderColor: colors.border }}
              >
                <span className="font-bold tracking-widest" style={{ color: colors.accent }}>
                  SLIP{slipUrls.length > 1 ? ` · ${slipUrls.length}` : ""}
                </span>
                <span style={{ color: colors.textSecondary }}>check against the form</span>
                <button
                  aria-pressed={slipZoom}
                  type="button"
                  onClick={() => setSlipZoom((z) => !z)}
                  className="hover:opacity-80"
                  style={{ color: colors.accent }}
                >
                  {slipZoom ? "FIT" : "100%"}
                </button>
              </div>
              <div
                className="overflow-auto p-2 space-y-2"
                style={{ maxHeight: "calc(100vh - 160px)" }}
              >
                {slipUrls.map((u, i) => (
                  <img
                    key={u}
                    src={u}
                    alt={`Slip ${i + 1}`}
                    className={slipZoom ? "max-w-none" : "w-full h-auto object-contain"}
                  />
                ))}
              </div>
            </aside>
          )}
        </div>
      )}
    </div>
  );
}

/** One numbered block of the ENTRY form: what it is for, then its fields. */
function Section({
  n,
  title,
  hint,
  right,
  colors,
  children,
}: {
  n: number;
  title: string;
  hint?: string;
  right?: ReactNode;
  colors: Colors;
  children: ReactNode;
}) {
  return (
    <section className="border" style={{ borderColor: colors.border }}>
      <header
        className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-2 py-1 border-b max-md:flex-nowrap"
        style={{ borderColor: colors.border, background: "#0d0d0d" }}
      >
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="text-[9px] font-bold tracking-widest" style={{ color: colors.accent }}>
            {n} · {title}
          </span>
          {hint && (
            <span className="text-[8px]" style={{ color: colors.textSecondary }}>
              {hint}
            </span>
          )}
        </div>
        {right}
      </header>
      <div className="p-2 space-y-2">{children}</div>
    </section>
  );
}

/** A labelled input. `required` adds the red star; `note` a dim remark. */
function Field({
  label,
  required,
  note,
  title,
  color,
  colors,
  children,
}: {
  label: string;
  required?: boolean;
  note?: string;
  title?: string;
  color?: string;
  colors: Colors;
  children: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <div
        className="text-[8px] mb-0.5 font-bold tracking-wider"
        style={{ color: color ?? colors.textSecondary }}
        title={title}
      >
        {label}
        {required && <span style={{ color: "#f87171" }}> *</span>}
        {note && (
          <span className="font-normal" style={{ color: colors.textDimmed }}>
            {" "}
            · {note}
          </span>
        )}
      </div>
      {children}
    </div>
  );
}

const EXTRA_LABEL: Partial<Record<ExtraField, string>> = {
  stop_loss: "STOP LOSS",
  target: "TARGET",
  entry_trigger: "ENTRY TRIGGER",
  vat: "FEES",
  sub_port: "SUB-PORT",
  note: "NOTE",
};

/** The optional fields that belong to one section, as + / − switches. */
function AddToggles({
  ids,
  extras,
  onToggle,
  colors,
}: {
  ids: ExtraField[];
  extras: ExtraState;
  onToggle: (id: ExtraField) => void;
  colors: Colors;
}) {
  return (
    <div className="flex items-center gap-3 max-md:shrink-0 max-md:whitespace-nowrap">
      {ids.map((id) => (
        <button
          type="button"
          key={id}
          onClick={() => onToggle(id)}
          className="text-[8px] font-bold tracking-wider hover:opacity-80"
          style={{ color: extras[id] ? colors.accent : colors.textSecondary }}
        >
          {extras[id] ? "−" : "+"} {EXTRA_LABEL[id] ?? id}
        </button>
      ))}
    </div>
  );
}
