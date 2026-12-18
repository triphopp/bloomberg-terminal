"use client";
import { Loader2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiGet, errorText } from "../../../lib/api";
import { localDay } from "../../../lib/trade-day";
import { newRequestId, sendWrite, transferAccounts } from "../cash-write";
import { BLANK_CASH, BLANK_DIV } from "../constants";
import { type Colors, fmtAmt, pnlColor } from "../helpers";
import { BLANK_FILTER, type LedgerFilter, applyFilter, yearsOf } from "../ledger-filter";
import { CashReconcileModal } from "../modals/CashReconcileModal";
import { ConfirmDeleteModal } from "../modals/ConfirmDeleteModal";
import { LatestOnly } from "../symbol-lookup";
import type { CashEntry, CashFlowForm, CashFlowType, Dividend, Summary, Trade } from "../types";
import { AutoDividendStrip } from "../ui/AutoDividendStrip";
import { LedgerFilterBar } from "../ui/LedgerFilterBar";
import { NumInput } from "../ui/NumInput";
import type { TransferHint } from "../ui/SlipReader";
import { SubPortSelect } from "../ui/SubPortSelect";
import { LedgerWalletStrip, useCashChanged } from "../ui/ledger-client";

type SubTab = "cash" | "dividends" | "reinvest";

/** POST /api/v2/portfolio/dividends/check — see backend/dividend_check.py */
interface DivCheckIssue {
  level: "error" | "warn" | "info";
  code: string;
  message: string;
  fix?: { currency?: string; amount_per_unit?: number; total_received?: number; label: string };
  alt_fix?: { currency?: string; label: string };
}
interface DivCheck {
  instrument_currency: string | null;
  entered_currency: string;
  expected_per_unit: number | null;
  expected_ex_date: string | null;
  held_units: number | null;
  gross_expected: number | null;
  issues: DivCheckIssue[];
}
const FILTER_KEY = "bloomberg_cash_filters";

/** The three lists, and the account they were read for: rows of another account
 *  are never shown (or summed) under this one while its own are on the way. */
interface Ledger {
  scope: string;
  cash: CashEntry[];
  dividends: Dividend[];
  reinvestTrades: Trade[];
}
const NOTHING_READ: Omit<Ledger, "scope"> = { cash: [], dividends: [], reinvestTrades: [] };

export function CashTab({
  accountId,
  summary,
  colors,
  prefill = null,
}: {
  accountId: string;
  summary?: Summary | null;
  colors: Colors;
  /** A bank transfer slip read on ENTRY: open ADD CASH FLOW with it filled in. */
  prefill?: (TransferHint & { seq: number }) | null;
}) {
  const [book, setBook] = useState<Ledger | null>(null);
  const ready = book?.scope === accountId;
  const { cash, dividends, reinvestTrades } = ready ? book : NOTHING_READ;
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const loads = useRef(new LatestOnly());
  const cashChanged = useCashChanged();
  const [subTab, setSubTab] = useState<SubTab>("cash");
  // One filter per ledger, remembered across visits (read in the initializer,
  // written by the effect below — CLAUDE.md localStorage pattern).
  const [filters, setFilters] = useState<Record<SubTab, LedgerFilter>>(() => {
    const blank = { cash: BLANK_FILTER, dividends: BLANK_FILTER, reinvest: BLANK_FILTER };
    if (typeof window === "undefined") return blank;
    try {
      const saved = JSON.parse(localStorage.getItem(FILTER_KEY) || "{}");
      return {
        cash: { ...BLANK_FILTER, ...saved.cash },
        dividends: { ...BLANK_FILTER, ...saved.dividends },
        reinvest: { ...BLANK_FILTER, ...saved.reinvest },
      };
    } catch {
      return blank;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(FILTER_KEY, JSON.stringify(filters));
    } catch {
      /* storage unavailable — filters just won't persist */
    }
  }, [filters]);
  const updateFilter = (tab: SubTab) => (fn: (f: LedgerFilter) => LedgerFilter) =>
    setFilters((all) => ({ ...all, [tab]: fn(all[tab]) }));
  const [showForm, setShowForm] = useState(false);
  const [showTransferForm, setShowTransferForm] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [cashForm, setCashForm] = useState<CashFlowForm>(BLANK_CASH);
  const [cashError, setCashError] = useState<string | null>(null);
  const [transferForm, setTransferForm] = useState({
    from_account_id: "",
    to_account_id: "",
    date: localDay(),
    amount: 0,
    note: "",
  });
  const [divForm, setDivForm] = useState<Omit<Dividend, "id">>(BLANK_DIV);
  // Unit check of the dividend being typed. Until the user picks a currency
  // themselves, it follows the asset's (the old silent server override).
  const [divCheck, setDivCheck] = useState<DivCheck | null>(null);
  const [currencyTouched, setCurrencyTouched] = useState(false);
  // `force`: refused by the unit check, which the user may overrule.
  const [divSaveError, setDivSaveError] = useState<{ text: string; force: boolean } | null>(null);
  const [transferError, setTransferError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  // The id of the entry each form is about to make: one per opening, the same
  // for every press of SAVE, so a press after "no answer" cannot book it twice.
  const entryId = useRef("");
  const transferId = useRef("");
  const [saving, setSaving] = useState(false);
  const [cashEditOpen, setCashEditOpen] = useState(false);
  const [deleteCashTarget, setDeleteCashTarget] = useState<CashEntry | null>(null);
  const [deleteDivTarget, setDeleteDivTarget] = useState<Dividend | null>(null);
  const [suggestions, setSuggestions] = useState<
    {
      asset: string;
      account_id: string;
      amount_per_unit: number;
      ex_date: string;
      pay_date: string;
      currency: string;
    }[]
  >([]);
  const [suggestLoading, setSuggestLoading] = useState(false);

  const load = useCallback(async () => {
    const current = loads.current.start();
    setLoading(true);
    const scope = accountId !== "all" ? `account_id=${encodeURIComponent(accountId)}` : "";
    try {
      const [cashRows, divs, tagged] = await Promise.all([
        apiGet<CashEntry[]>(`/api/v2/portfolio/cash?${scope}`),
        apiGet<Dividend[]>(`/api/v2/portfolio/dividends?${scope}`),
        apiGet<{ trades?: Trade[] }>(`/api/v2/portfolio/trades?${scope}&is_reinvest=true`),
      ]);
      if (!current()) return;
      setBook({
        scope: accountId,
        cash: cashRows,
        dividends: divs,
        reinvestTrades: tagged.trades ?? [],
      });
      setLoadError(null);
    } catch (e) {
      if (current()) setLoadError(errorText(e));
    } finally {
      if (current()) setLoading(false);
    }
  }, [accountId]);

  useEffect(() => {
    const guard = loads.current;
    setLoadError(null);
    setRowError(null);
    void load();
    return () => guard.cancel();
  }, [load]);

  /** After any write, answered or not: the rows here, CASH in the header, the wallets. */
  const reread = () => {
    void load();
    void cashChanged();
  };

  const suggestionLoads = useRef(new LatestOnly());
  const fetchSuggestions = useCallback(async () => {
    const current = suggestionLoads.current.start();
    setSuggestLoading(true);
    try {
      const qs = accountId !== "all" ? `?account_id=${encodeURIComponent(accountId)}` : "";
      const data = await apiGet<{ suggestions?: typeof suggestions }>(
        `/api/v2/portfolio/dividend-suggestions${qs}`
      );
      if (current()) setSuggestions(data.suggestions ?? []);
    } catch {
      // Chips are a shortcut; without them the form still works.
      if (current()) setSuggestions([]);
    } finally {
      if (current()) setSuggestLoading(false);
    }
  }, [accountId]);

  useEffect(() => {
    const guard = suggestionLoads.current;
    void fetchSuggestions();
    return () => guard.cancel();
  }, [fetchSuggestions]);

  // The slip's guess (DEPOSIT / WITHDRAW, which account) is shown pre-picked,
  // never saved — the person checks it against the slip and presses SAVE.
  const [fromSlip, setFromSlip] = useState<(TransferHint & { seq: number }) | null>(null);
  useEffect(() => {
    if (!prefill) return;
    setSubTab("cash");
    setEditId(null);
    setCashError(null);
    entryId.current = newRequestId();
    setCashForm({
      ...BLANK_CASH,
      account_id: prefill.account_id ?? "",
      date: prefill.date ?? "",
      flow_type: prefill.flow_type ?? "DEPOSIT",
      amount: Math.abs(Number(prefill.amount) || 0),
    });
    setFromSlip(prefill);
    setShowForm(true);
  }, [prefill]);
  // Drop the slip note once the form closes (SAVE / CANCEL) — not on mount,
  // where the form starts closed in the same render the prefill opens it.
  const [formWasOpen, setFormWasOpen] = useState(false);
  if (showForm !== formWasOpen) {
    setFormWasOpen(showForm);
    if (!showForm) setFromSlip(null);
  }

  const applySuggestion = useCallback((s: (typeof suggestions)[0]) => {
    setSubTab("dividends");
    setShowForm(true);
    setEditId(null);
    entryId.current = newRequestId();
    setCurrencyTouched(false);
    setDivForm({
      account_id: s.account_id,
      asset: s.asset,
      ex_date: s.ex_date,
      pay_date: s.pay_date,
      amount_per_unit: s.amount_per_unit,
      total_received: 0,
      reinvested_amount: 0,
      reinvest_asset: "",
      reinvest_price: 0,
      reinvest_units: 0,
      currency: s.currency || "THB",
    });
  }, []);

  const untagTrade = async (tradeId: string) => {
    setRowError(null);
    const r = await sendWrite(`/api/v2/portfolio/trades/${tradeId}`, "PATCH", {
      is_reinvest: false,
      adjustment_reason: "Untagged from REINVEST",
    });
    if (r.status !== "done") setRowError(`UNTAG: ${r.message}`);
    reread();
  };

  // Two different numbers on purpose: IN/INV are what was typed into this
  // ledger; CASH~ also folds in realized P&L from closed positions. Labelling
  // them apart is the point — a reader who assumes they should match will read
  // the difference as a bug.
  const derivedCash =
    accountId === "all"
      ? summary?.total_cash_base
      : summary?.accounts.find((a) => a.account.id === accountId)?.cash_base;
  const cashReconciled =
    accountId === "all"
      ? summary?.cash_is_estimate === false
      : !!summary?.accounts.find((a) => a.account.id === accountId)?.cash_reconciled_at;
  const summaryCcy: "THB" | "USD" = summary?.base_currency === "USD" ? "USD" : "THB";

  const accountOptions = (summary?.accounts ?? []).map((a) => a.account);
  const defaultAccount = accountId !== "all" ? accountId : (accountOptions[0]?.id ?? "");
  const flowOf = (c: CashEntry): CashFlowType =>
    c.flow_type ??
    (c.entry_type === "TRANSFER"
      ? c.investment < 0
        ? "TRANSFER_OUT"
        : "TRANSFER_IN"
      : c.investment < 0
        ? "WITHDRAW"
        : "DEPOSIT");
  // Capital in / out of the portfolio. Transfers move money between accounts,
  // so they are counted apart — inside ALL they net to zero.
  const totalDeposit = cash
    .filter((c) => flowOf(c) === "DEPOSIT")
    .reduce((a, c) => a + c.investment, 0);
  const totalWithdraw = cash
    .filter((c) => flowOf(c) === "WITHDRAW")
    .reduce((a, c) => a - c.investment, 0);
  const totalTransfer = cash
    .filter((c) => c.entry_type === "TRANSFER")
    .reduce((a, c) => a + c.investment, 0);
  const netCapital = cash.reduce((a, c) => a + c.investment, 0);
  // Running net capital, oldest first — the balance column of a ledger. The
  // list arrives newest first, so walk it backwards.
  const runningCapital = new Map<string, number>();
  {
    let bal = 0;
    for (let i = cash.length - 1; i >= 0; i--) {
      bal += cash[i].investment;
      runningCapital.set(cash[i].id, bal);
    }
  }
  const totalDiv = dividends.reduce<Record<string, number>>((a, d) => {
    a[d.currency || "THB"] = (a[d.currency || "THB"] || 0) + d.total_received;
    return a;
  }, {});
  // REINVEST view merges two sources: dividend rows carrying reinvest fields,
  // and trades ticked "REINVEST?" in ENTRY. Trade rows are a label only — they
  // are already counted in positions/cost basis, so nothing else is adjusted.
  type ReinvestRow = {
    key: string;
    source: string;
    account_id: string;
    date: string;
    divAmount: number | null;
    reinvestAmount: number;
    asset: string;
    price: number;
    units: number;
    currency: string;
    dividend?: Dividend;
    trade?: Trade;
  };

  const reinvestRows: ReinvestRow[] = [
    ...dividends
      .filter((d) => d.reinvested_amount > 0)
      .map((d) => ({
        key: `div-${d.id}`,
        source: d.asset,
        account_id: d.account_id,
        date: d.pay_date || "",
        divAmount: d.total_received,
        reinvestAmount: d.reinvested_amount,
        asset: d.reinvest_asset || "",
        price: d.reinvest_price || 0,
        units: d.reinvest_units || 0,
        currency: d.currency || "THB",
        dividend: d,
      })),
    ...reinvestTrades.map((t) => ({
      key: `trade-${t.id}`,
      source: "TRADE",
      account_id: t.account_id,
      date: t.date_entry || "",
      divAmount: null,
      reinvestAmount: Math.abs(t.amount ?? t.price_entry * t.volume),
      asset: t.symbol,
      price: t.price_entry,
      units: t.volume,
      currency: t.currency || "THB",
      trade: t,
    })),
  ].sort((a, b) => b.date.localeCompare(a.date));

  const today = localDay();
  const filteredCash = applyFilter(
    cash,
    filters.cash,
    {
      date: (c) => c.date,
      amount: (c) => c.investment,
      account: (c) => c.account_id,
      // IN and OUT legs share one chip: "show me the transfers".
      type: (c) => (c.entry_type === "TRANSFER" ? "TRANSFER" : flowOf(c)),
      text: (c) => [c.note, c.account_id, flowOf(c)],
    },
    today
  );
  const filteredDivs = useMemo(
    () =>
      applyFilter(
        dividends,
        filters.dividends,
        {
          date: (d) => d.pay_date || d.ex_date || "",
          amount: (d) => d.total_received,
          account: (d) => d.account_id,
          type: (d) => d.currency || "THB",
          text: (d) => [d.asset, d.account_id],
        },
        today
      ),
    [dividends, filters.dividends, today]
  );
  const filteredReinvest = applyFilter(
    reinvestRows,
    filters.reinvest,
    {
      date: (r) => r.date,
      amount: (r) => r.reinvestAmount,
      account: (r) => r.account_id,
      type: (r) => (r.trade ? "TRADE" : "DIV"),
      text: (r) => [r.source, r.asset, r.account_id],
    },
    today
  );
  const shownOf = (n: number, total: number) =>
    n === total ? `${total} rows` : `${n} / ${total} rows`;
  const sumBy = <T,>(rows: T[], ccy: (r: T) => string, amt: (r: T) => number) =>
    rows.reduce<Record<string, number>>((a, r) => {
      a[ccy(r)] = (a[ccy(r)] || 0) + amt(r);
      return a;
    }, {});

  const totalReinvest = reinvestRows.reduce<Record<string, number>>((a, r) => {
    a[r.currency] = (a[r.currency] || 0) + r.reinvestAmount;
    return a;
  }, {});
  const money = (amount: number, ccy: string) => `${ccy === "THB" ? "฿" : "$"}${fmtAmt(amount)}`;
  const mixedMoney = (values: Record<string, number>) =>
    Object.entries(values)
      .filter(([, value]) => value !== 0)
      .map(([ccy, value]) => money(value, ccy))
      .join(" / ") || "—";

  const saveCash = async () => {
    const account = cashForm.account_id || defaultAccount;
    if (!cashForm.date || !account || cashForm.amount <= 0) return;
    setSaving(true);
    setCashError(null);
    const entry = { ...cashForm, account_id: account };
    const r = editId
      ? await sendWrite(`/api/v2/portfolio/cash/${editId}`, "PUT", entry)
      : await sendWrite("/api/v2/portfolio/cash", "POST", {
          ...entry,
          request_id: entryId.current,
        });
    setSaving(false);
    reread();
    if (r.status !== "done") {
      setCashError(r.message);
      return;
    }
    // A server that predates typed flows drops flow_type/amount and posts a
    // zero row without complaint — its reply has no entry_type to echo.
    if (!r.body.entry_type) {
      setCashError("Backend is running old code — restart it, then delete any ฿0 row");
      return;
    }
    setShowForm(false);
    setEditId(null);
    setCashForm(BLANK_CASH);
  };

  /** For the delete dialog, which shows what is thrown and stays open. */
  const deleteRow = async (url: string) => {
    const r = await sendWrite(url, "DELETE");
    reread();
    if (r.status !== "done") throw new Error(r.message);
  };

  const openTransfer = () => {
    transferId.current = newRequestId();
    setTransferError(null);
    setTransferForm({
      ...transferAccounts(
        accountOptions.map((a) => a.id),
        accountId
      ),
      date: localDay(),
      amount: 0,
      note: "",
    });
  };

  const saveTransfer = async () => {
    if (!transferForm.date || transferForm.amount <= 0) return;
    if (transferForm.from_account_id === transferForm.to_account_id) return;
    setSaving(true);
    setTransferError(null);
    const r = await sendWrite("/api/v2/portfolio/cash/transfer", "POST", {
      ...transferForm,
      request_id: transferId.current,
    });
    setSaving(false);
    reread();
    if (r.status === "done") setShowTransferForm(false);
    else setTransferError(r.message);
  };

  const editCash = (c: CashEntry) => {
    const amount = Math.abs(c.investment);
    setCashForm({
      account_id: c.account_id,
      date: c.date,
      flow_type: c.investment < 0 ? "WITHDRAW" : "DEPOSIT",
      amount,
      note: c.note,
      // Excel-imported rows can carry a gross that differs from the capital
      // flow; keep it rather than overwrite it with the amount.
      ...(Math.abs(c.income) !== amount ? { income: c.income } : {}),
    });
    setCashError(null);
    setEditId(c.id);
    setShowForm(true);
    setSubTab("cash");
  };

  const saveDiv = async (force = false) => {
    if (!divForm.asset) return;
    setSaving(true);
    setDivSaveError(null);
    // Until the user picks a currency, the server says what the asset trades in —
    // as the check below does, whose answer may not be in the form yet.
    const currency = currencyTouched || !divDay ? divForm.currency : null;
    const entry = { ...divForm, currency, force };
    const r = editId
      ? await sendWrite(`/api/v2/portfolio/dividends/${editId}`, "PUT", entry)
      : await sendWrite("/api/v2/portfolio/dividends", "POST", {
          ...entry,
          request_id: entryId.current,
        });
    setSaving(false);
    reread();
    if (r.status !== "done") {
      // 422 with a check = a unit problem; the panel shows it with a fix, and
      // SAVE ANYWAY re-sends with force. Nothing else can be forced.
      const check =
        r.status === "refused"
          ? (r.body.detail as { check?: DivCheck } | undefined)?.check
          : undefined;
      if (check) setDivCheck(check);
      setDivSaveError({ text: r.message, force: !!check });
      return;
    }
    setShowForm(false);
    setEditId(null);
    setDivForm(BLANK_DIV);
    setDivCheck(null);
  };

  // Live unit check while the dividend form is open (debounced).
  const divDay = divForm.ex_date || divForm.pay_date;
  const divFormOpen = showForm && (subTab === "dividends" || subTab === "reinvest");
  useEffect(() => {
    // Any edit makes the last save's rejection stale.
    setDivSaveError(null);
    if (!divFormOpen || !divForm.asset || !(divForm.ex_date || divForm.pay_date)) {
      setDivCheck(null);
      return;
    }
    const ac = new AbortController();
    const t = setTimeout(async () => {
      try {
        const r = await fetch("/api/v2/portfolio/dividends/check", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          // Untouched currency → let the server say what the asset trades in.
          body: JSON.stringify({ ...divForm, currency: currencyTouched ? divForm.currency : null }),
          signal: ac.signal,
        });
        if (!r.ok) return;
        const d: DivCheck = await r.json();
        setDivCheck(d);
        if (!currencyTouched && d.entered_currency && d.entered_currency !== divForm.currency) {
          setDivForm((f) => ({ ...f, currency: d.entered_currency }));
        }
      } catch {
        /* aborted or offline — no check shown */
      }
    }, 500);
    return () => {
      clearTimeout(t);
      ac.abort();
    };
  }, [divFormOpen, divForm, currencyTouched]);

  const editDiv = (d: Dividend) => {
    setDivForm({
      account_id: d.account_id,
      asset: d.asset,
      ex_date: d.ex_date,
      pay_date: d.pay_date,
      amount_per_unit: d.amount_per_unit,
      total_received: d.total_received,
      reinvested_amount: d.reinvested_amount || 0,
      reinvest_asset: d.reinvest_asset || "",
      reinvest_price: d.reinvest_price || 0,
      reinvest_units: d.reinvest_units || 0,
      currency: d.currency || "THB",
    });
    setEditId(d.id);
    setCurrencyTouched(true);
    setDivSaveError(null);
    setShowForm(true);
    setSubTab("dividends");
  };

  const inputStyle: React.CSSProperties = {
    background: "#111",
    border: `1px solid ${colors.border}`,
    color: colors.text,
    padding: "3px 6px",
    fontSize: "10px",
    fontFamily: "monospace",
    width: "100%",
  };

  return (
    <div>
      <LedgerWalletStrip accountId={accountId} thbPerUsd={summary?.thb_per_usd} colors={colors} />
      {/* Header bar */}
      <div
        className="flex items-center gap-2 px-3 py-1.5 border-b flex-wrap"
        style={{ borderColor: colors.border }}
      >
        {(["cash", "dividends", "reinvest"] as const).map((t) => (
          <button
            type="button"
            key={t}
            onClick={() => {
              setSubTab(t);
              setShowForm(false);
              setEditId(null);
            }}
            className="text-[9px] px-2 py-0.5 border font-bold uppercase"
            style={{
              borderColor: subTab === t ? colors.accent : colors.border,
              color: subTab === t ? colors.accent : colors.textSecondary,
              background: subTab === t ? `${colors.accent}22` : "transparent",
            }}
          >
            {t === "reinvest" ? "REINVEST" : t}
          </button>
        ))}
        <button
          type="button"
          onClick={() => {
            setShowForm(!showForm);
            setShowTransferForm(false);
            setEditId(null);
            entryId.current = newRequestId();
            setCashForm({ ...BLANK_CASH, account_id: defaultAccount });
            setCashError(null);
            setDivForm({ ...BLANK_DIV, account_id: defaultAccount });
            setCurrencyTouched(false);
            setDivCheck(null);
            setDivSaveError(null);
          }}
          className="text-[9px] px-2 py-0.5 border font-bold"
          style={{ borderColor: colors.accent, color: "#000", background: colors.accent }}
        >
          + ADD
        </button>
        {subTab === "cash" && (
          <button
            type="button"
            disabled={accountOptions.length < 2}
            onClick={() => {
              if (!showTransferForm) openTransfer();
              setShowTransferForm(!showTransferForm);
              setShowForm(false);
              setEditId(null);
            }}
            className="text-[9px] px-2 py-0.5 border font-bold"
            style={{
              borderColor: "#60a5fa",
              color: showTransferForm ? "#000" : "#60a5fa",
              background: showTransferForm ? "#60a5fa" : "transparent",
            }}
          >
            ⇄ TRANSFER
          </button>
        )}
        <div className="ml-auto flex gap-3 text-[9px] font-mono flex-wrap">
          {derivedCash != null && (
            <button
              type="button"
              onClick={() => setCashEditOpen(true)}
              className="hover:opacity-80"
              style={{ color: colors.textSecondary }}
              title={
                "invested + realized P&L (equities and options) + dividends − open cost basis, " +
                "plus any EDIT you made. It will NOT equal NET below: that is what " +
                "you typed into this ledger, while this also folds in every position you have " +
                "closed. Click to set it to the broker balance."
              }
            >
              CASH{cashReconciled ? "" : "~"}{" "}
              <span style={{ color: derivedCash >= 0 ? "#facc15" : "#f87171" }}>
                {derivedCash < 0 ? "-" : ""}
                {summaryCcy === "THB" ? "฿" : "$"}
                {fmtAmt(Math.abs(derivedCash))}
              </span>
              {!cashReconciled && <span className="ml-0.5 text-[8px]">est</span>}
              <span className="ml-1 text-[8px] border px-1" style={{ borderColor: colors.border }}>
                EDIT
              </span>
            </button>
          )}
          {cashEditOpen && summary && (
            <CashReconcileModal
              summary={summary}
              currency={summaryCcy}
              colors={colors}
              accountId={accountId}
              onClose={() => setCashEditOpen(false)}
            />
          )}
          <span style={{ color: colors.textSecondary }} title="Capital deposited (ledger, THB)">
            DEP:{" "}
            <span style={{ color: "#4ade80" }}>{ready ? `฿${fmtAmt(totalDeposit)}` : "—"}</span>
          </span>
          <span style={{ color: colors.textSecondary }} title="Capital withdrawn (ledger, THB)">
            WD:{" "}
            <span style={{ color: "#f87171" }}>{ready ? `฿${fmtAmt(totalWithdraw)}` : "—"}</span>
          </span>
          {totalTransfer !== 0 && (
            <span style={{ color: colors.textSecondary }} title="Net transfers into this scope">
              XFER:{" "}
              <span style={{ color: "#60a5fa" }}>
                {totalTransfer < 0 ? "-" : ""}฿{fmtAmt(Math.abs(totalTransfer))}
              </span>
            </span>
          )}
          <span
            style={{ color: colors.textSecondary }}
            title="DEP − WD ± transfers = invested capital. CASH above differs: it also folds in realized P&L, dividends and what is still deployed."
          >
            NET:{" "}
            <span style={{ color: colors.text }}>
              {ready ? `${netCapital < 0 ? "-" : ""}฿${fmtAmt(Math.abs(netCapital))}` : "—"}
            </span>
          </span>
          <span style={{ color: colors.textSecondary }}>
            DIV: <span style={{ color: "#60a5fa" }}>{mixedMoney(totalDiv)}</span>
          </span>
          {Object.values(totalReinvest).some((value) => value > 0) && (
            <span style={{ color: colors.textSecondary }}>
              REINV: <span style={{ color: "#c084fc" }}>{mixedMoney(totalReinvest)}</span>
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => load()}
          disabled={loading}
          className="p-1 hover:opacity-70"
        >
          {loading ? (
            <Loader2 className="h-3 w-3 animate-spin" style={{ color: colors.accent }} />
          ) : (
            <RefreshCw className="h-3 w-3" style={{ color: colors.textSecondary }} />
          )}
        </button>
      </div>

      {(loadError || rowError) && (
        <div role="alert" className="px-3 py-1 text-[9px] font-mono text-bb-down-soft">
          {loadError &&
            `อ่านรายการไม่ได้: ${loadError} — ${ready ? "ที่เห็นคือข้อมูลก่อนหน้า" : "ยังไม่มีข้อมูลของบัญชีนี้"} กด ↻ เพื่อลองใหม่`}
          {loadError && rowError && " · "}
          {rowError}
        </div>
      )}

      {subTab === "dividends" && (
        <AutoDividendStrip
          colors={colors}
          onBooked={() => {
            reread();
            fetchSuggestions();
          }}
        />
      )}

      {/* Suggestion chips */}
      {suggestions.length > 0 && (
        <div
          className="px-3 py-1.5 border-b flex items-center gap-2 flex-wrap"
          style={{ borderColor: colors.border, background: "#050505" }}
        >
          <span className="text-[8px] font-mono" style={{ color: "#60a5fa" }}>
            DIV SUGGESTIONS:
          </span>
          {suggestions.map((s) => (
            <button
              key={`${s.asset}-${s.account_id}-${s.ex_date}`}
              type="button"
              onClick={() => applySuggestion(s)}
              className="text-[8px] px-2 py-0.5 border font-mono hover:opacity-80"
              style={{ borderColor: "#60a5fa33", color: "#60a5fa", background: "#60a5fa08" }}
            >
              {s.asset} {s.currency === "THB" ? "฿" : "$"}
              {s.amount_per_unit.toFixed(4)} <span style={{ color: "#555" }}>{s.ex_date}</span>
            </button>
          ))}
          <button
            type="button"
            onClick={() => fetchSuggestions()}
            disabled={suggestLoading}
            className="ml-auto p-0.5 hover:opacity-70"
            title="Refresh dividend suggestions"
          >
            <RefreshCw
              className={`h-2.5 w-2.5 ${suggestLoading ? "animate-spin" : ""}`}
              style={{ color: "#60a5fa" }}
            />
          </button>
        </div>
      )}

      {/* ADD / EDIT FORM — Cash */}
      {showForm && subTab === "cash" && (
        <div
          className="px-3 py-2 border-b"
          style={{ borderColor: colors.border, background: "#080808" }}
        >
          <div className="text-[9px] font-bold mb-1.5" style={{ color: colors.accent }}>
            {editId ? "EDIT CASH FLOW" : "ADD CASH FLOW"}
          </div>
          {fromSlip && !editId && (
            <div className="text-[9px] mb-1.5" style={{ color: "#fbbf24" }}>
              จากสลิปโอนเงิน{fromSlip.ref_code ? ` ${fromSlip.ref_code}` : ""} —{" "}
              {fromSlip.flow_type ? "ทิศทางเดาจากชื่อบนสลิป" : "สลิปไม่บอกว่าเงินเข้าหรือออก"}
              {fromSlip.account_id ? "" : " · ไม่รู้ว่าเป็นบัญชีไหน"} — ตรวจ ACCOUNT / TYPE ก่อนบันทึก
            </div>
          )}
          <div className="grid grid-cols-2 md:grid-cols-6 gap-2">
            <div>
              <label
                htmlFor="cash-account"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                ACCOUNT
              </label>
              <select
                id="cash-account"
                style={inputStyle}
                value={cashForm.account_id || defaultAccount}
                onChange={(e) => setCashForm((f) => ({ ...f, account_id: e.target.value }))}
              >
                {accountOptions.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="cash-date"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                DATE
              </label>
              <input
                id="cash-date"
                type="date"
                style={inputStyle}
                value={cashForm.date}
                onChange={(e) => setCashForm((f) => ({ ...f, date: e.target.value }))}
              />
            </div>
            <div>
              <span className="text-[8px]" style={{ color: colors.textSecondary }}>
                TYPE
              </span>
              <div className="flex gap-1">
                {(["DEPOSIT", "WITHDRAW"] as const).map((t) => {
                  const on = cashForm.flow_type === t;
                  const c = t === "DEPOSIT" ? "#4ade80" : "#f87171";
                  return (
                    <button
                      type="button"
                      key={t}
                      aria-pressed={on}
                      data-frame
                      onClick={() => setCashForm((f) => ({ ...f, flow_type: t }))}
                      className="flex-1 text-[9px] py-[3px] font-bold border"
                      style={{
                        borderColor: on ? c : colors.border,
                        color: on ? "#000" : c,
                        background: on ? c : "transparent",
                      }}
                    >
                      {t === "DEPOSIT" ? "+ DEPOSIT" : "− WITHDRAW"}
                    </button>
                  );
                })}
              </div>
            </div>
            <div>
              <label
                htmlFor="cash-amount"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                AMOUNT (THB)
              </label>
              <NumInput
                id="cash-amount"
                min={0}
                style={inputStyle}
                value={cashForm.amount || ""}
                onChange={(e) =>
                  setCashForm((f) => ({
                    ...f,
                    amount: Math.abs(Number.parseFloat(e.target.value) || 0),
                  }))
                }
              />
            </div>
            <div>
              <label
                htmlFor="cash-note"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                SUB-ACCOUNT
              </label>
              <SubPortSelect
                accountId={cashForm.account_id || defaultAccount}
                value={cashForm.note}
                onChange={(v) => setCashForm((f) => ({ ...f, note: v }))}
                colors={colors}
                inputStyle={inputStyle}
              />
            </div>
            <div className="flex items-end gap-1">
              <button
                type="button"
                onClick={saveCash}
                disabled={saving || !cashForm.date || cashForm.amount <= 0}
                className="text-[9px] px-3 py-1 font-bold"
                style={{ background: colors.accent, color: "#000" }}
              >
                {saving ? "..." : editId ? "UPDATE" : "SAVE"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowForm(false);
                  setEditId(null);
                }}
                className="text-[9px] px-2 py-1 font-bold"
                style={{ color: colors.textSecondary, border: `1px solid ${colors.border}` }}
              >
                CANCEL
              </button>
            </div>
          </div>
          {cashForm.flow_type === "WITHDRAW" &&
            !editId &&
            summary &&
            (() => {
              const acct = summary.accounts.find(
                (a) => a.account.id === (cashForm.account_id || defaultAccount)
              );
              const avail = acct?.cash_base;
              if (avail == null || summaryCcy !== "THB") return null;
              const after = avail - cashForm.amount;
              return (
                <div
                  className="text-[8px] mt-1 font-mono"
                  style={{ color: after < 0 ? "#f87171" : colors.textSecondary }}
                >
                  CASH{acct?.cash_reconciled_at ? "" : "~"} ฿{fmtAmt(avail)} → after ฿
                  {after < 0 ? "-" : ""}
                  {fmtAmt(Math.abs(after))}
                  {after < 0 &&
                    " — more than the cash this account shows; check for an unrecorded sale or deposit"}
                </div>
              );
            })()}
          {cashError && (
            <div role="alert" className="text-[9px] mt-1 text-bb-down-soft">
              {cashError}
            </div>
          )}
        </div>
      )}

      {/* TRANSFER FORM */}
      {showTransferForm && subTab === "cash" && (
        <div
          className="px-3 py-2 border-b"
          style={{ borderColor: colors.border, background: "#080808" }}
        >
          <div className="text-[9px] font-bold mb-1.5" style={{ color: "#60a5fa" }}>
            TRANSFER BETWEEN ACCOUNTS
          </div>
          <div className="grid grid-cols-2 md:grid-cols-6 gap-2">
            <div>
              <label
                htmlFor="tr-from"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                FROM
              </label>
              <select
                id="tr-from"
                style={inputStyle}
                value={transferForm.from_account_id}
                onChange={(e) =>
                  setTransferForm((f) => ({ ...f, from_account_id: e.target.value }))
                }
              >
                {accountOptions.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="tr-to" className="text-[8px]" style={{ color: colors.textSecondary }}>
                TO
              </label>
              <select
                id="tr-to"
                style={inputStyle}
                value={transferForm.to_account_id}
                onChange={(e) => setTransferForm((f) => ({ ...f, to_account_id: e.target.value }))}
              >
                {accountOptions.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="tr-date"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                DATE
              </label>
              <input
                id="tr-date"
                type="date"
                style={inputStyle}
                value={transferForm.date}
                onChange={(e) => setTransferForm((f) => ({ ...f, date: e.target.value }))}
              />
            </div>
            <div>
              <label
                htmlFor="tr-amount"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                AMOUNT (THB)
              </label>
              <NumInput
                id="tr-amount"
                style={inputStyle}
                value={transferForm.amount || ""}
                onChange={(e) =>
                  setTransferForm((f) => ({ ...f, amount: Number.parseFloat(e.target.value) || 0 }))
                }
              />
            </div>
            <div>
              <label
                htmlFor="tr-note"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                NOTE
              </label>
              <input
                id="tr-note"
                style={inputStyle}
                value={transferForm.note}
                onChange={(e) => setTransferForm((f) => ({ ...f, note: e.target.value }))}
                placeholder="optional"
              />
            </div>
            <div className="flex items-end gap-1">
              <button
                type="button"
                onClick={saveTransfer}
                disabled={
                  saving ||
                  !transferForm.date ||
                  transferForm.amount <= 0 ||
                  transferForm.from_account_id === transferForm.to_account_id
                }
                className="text-[9px] px-3 py-1 font-bold"
                style={{ background: "#60a5fa", color: "#000" }}
              >
                {saving ? "..." : "TRANSFER"}
              </button>
              <button
                type="button"
                onClick={() => setShowTransferForm(false)}
                className="text-[9px] px-2 py-1 font-bold"
                style={{ color: colors.textSecondary, border: `1px solid ${colors.border}` }}
              >
                CANCEL
              </button>
            </div>
          </div>
          {transferForm.from_account_id === transferForm.to_account_id && (
            <div className="text-[8px] mt-1 text-bb-down-soft">FROM and TO must differ</div>
          )}
          {transferError && (
            <div role="alert" className="text-[9px] mt-1 text-bb-down-soft">
              {transferError}
            </div>
          )}
        </div>
      )}

      {/* ADD / EDIT FORM — Dividends */}
      {showForm && (subTab === "dividends" || subTab === "reinvest") && (
        <div
          className="px-3 py-2 border-b"
          style={{ borderColor: colors.border, background: "#080808" }}
        >
          <div className="text-[9px] font-bold mb-1.5" style={{ color: colors.accent }}>
            {editId ? "EDIT DIVIDEND" : "ADD DIVIDEND"}
          </div>
          <div className="grid grid-cols-2 md:grid-cols-6 gap-2 mb-1.5">
            <div>
              <label
                htmlFor="div-account"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                ACCOUNT
              </label>
              <select
                id="div-account"
                style={inputStyle}
                value={divForm.account_id}
                onChange={(e) => setDivForm((f) => ({ ...f, account_id: e.target.value }))}
              >
                {accountOptions.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="div-asset"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                ASSET
              </label>
              <input
                id="div-asset"
                style={inputStyle}
                value={divForm.asset}
                onChange={(e) => setDivForm((f) => ({ ...f, asset: e.target.value.toUpperCase() }))}
                placeholder="SCB"
              />
            </div>
            <div>
              <label
                htmlFor="div-currency"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                CURRENCY
              </label>
              <select
                id="div-currency"
                style={inputStyle}
                value={divForm.currency}
                onChange={(e) => {
                  setCurrencyTouched(true);
                  setDivForm((f) => ({ ...f, currency: e.target.value }));
                }}
              >
                <option value="THB">THB ฿</option>
                <option value="USD">USD $</option>
                <option value="USDT">USDT $</option>
              </select>
            </div>
            <div>
              <label
                htmlFor="div-ex-date"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                EX DATE
              </label>
              <input
                id="div-ex-date"
                type="date"
                style={inputStyle}
                value={divForm.ex_date}
                onChange={(e) => setDivForm((f) => ({ ...f, ex_date: e.target.value }))}
              />
            </div>
            <div>
              <label
                htmlFor="div-pay-date"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                PAY DATE
              </label>
              <input
                id="div-pay-date"
                type="date"
                style={inputStyle}
                value={divForm.pay_date}
                onChange={(e) => setDivForm((f) => ({ ...f, pay_date: e.target.value }))}
              />
            </div>
            <div>
              <label
                htmlFor="div-amount"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                AMOUNT / UNIT
              </label>
              <NumInput
                id="div-amount"
                step="0.01"
                style={inputStyle}
                value={divForm.amount_per_unit || ""}
                onChange={(e) =>
                  setDivForm((f) => ({
                    ...f,
                    amount_per_unit: Number.parseFloat(e.target.value) || 0,
                  }))
                }
              />
            </div>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mb-1.5">
            <div>
              <label
                htmlFor="div-total"
                className="text-[8px]"
                style={{ color: colors.textSecondary }}
              >
                TOTAL RECEIVED (after tax)
              </label>
              <NumInput
                id="div-total"
                step="0.01"
                style={inputStyle}
                value={divForm.total_received || ""}
                onChange={(e) =>
                  setDivForm((f) => ({
                    ...f,
                    total_received: Number.parseFloat(e.target.value) || 0,
                  }))
                }
              />
            </div>
            <div style={{ borderLeft: `1px solid ${colors.border}`, paddingLeft: 8 }}>
              <label htmlFor="div-reinvest-amt" className="text-[8px]" style={{ color: "#c084fc" }}>
                REINVEST AMOUNT
              </label>
              <NumInput
                id="div-reinvest-amt"
                step="0.01"
                style={inputStyle}
                value={divForm.reinvested_amount || ""}
                onChange={(e) =>
                  setDivForm((f) => ({
                    ...f,
                    reinvested_amount: Number.parseFloat(e.target.value) || 0,
                  }))
                }
              />
            </div>
            <div>
              <label
                htmlFor="div-reinvest-asset"
                className="text-[8px]"
                style={{ color: "#c084fc" }}
              >
                REINVEST ASSET
              </label>
              <input
                id="div-reinvest-asset"
                style={inputStyle}
                value={divForm.reinvest_asset}
                onChange={(e) =>
                  setDivForm((f) => ({ ...f, reinvest_asset: e.target.value.toUpperCase() }))
                }
                placeholder="SCB"
              />
            </div>
            <div>
              <label
                htmlFor="div-reinvest-price"
                className="text-[8px]"
                style={{ color: "#c084fc" }}
              >
                PRICE / UNIT
              </label>
              <NumInput
                id="div-reinvest-price"
                step="0.01"
                style={inputStyle}
                value={divForm.reinvest_price || ""}
                onChange={(e) =>
                  setDivForm((f) => ({
                    ...f,
                    reinvest_price: Number.parseFloat(e.target.value) || 0,
                  }))
                }
              />
            </div>
            <div className="flex items-end gap-2">
              <div className="flex-1">
                <label
                  htmlFor="div-reinvest-units"
                  className="text-[8px]"
                  style={{ color: "#c084fc" }}
                >
                  UNITS
                </label>
                <NumInput
                  id="div-reinvest-units"
                  step="0.001"
                  style={inputStyle}
                  value={divForm.reinvest_units || ""}
                  onChange={(e) =>
                    setDivForm((f) => ({
                      ...f,
                      reinvest_units: Number.parseFloat(e.target.value) || 0,
                    }))
                  }
                />
              </div>
              <button
                type="button"
                onClick={() => saveDiv(false)}
                disabled={saving || !divForm.asset}
                className="text-[9px] px-3 py-1 font-bold"
                style={{ background: colors.accent, color: "#000" }}
              >
                {saving ? "..." : editId ? "UPDATE" : "SAVE"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowForm(false);
                  setEditId(null);
                }}
                className="text-[9px] px-2 py-1 font-bold"
                style={{ color: colors.textSecondary, border: `1px solid ${colors.border}` }}
              >
                X
              </button>
            </div>
          </div>
          {divCheck && (
            <div className="mt-1.5 text-[9px] font-mono flex flex-col gap-0.5">
              <div style={{ color: colors.textSecondary }}>
                {divCheck.expected_per_unit != null && (
                  <>
                    MARKET {divCheck.instrument_currency} {divCheck.expected_per_unit}/unit (ex{" "}
                    {divCheck.expected_ex_date}) ·{" "}
                  </>
                )}
                {divCheck.held_units != null && <>HELD {divCheck.held_units} units</>}
                {divCheck.gross_expected != null && (
                  <>
                    {" "}
                    → gross {divForm.currency} {fmtAmt(divCheck.gross_expected)}
                  </>
                )}
                {divCheck.instrument_currency &&
                  divCheck.instrument_currency !== divForm.currency && (
                    <span style={{ color: "#facc15" }}>
                      {" "}
                      · entered in {divForm.currency}, asset trades in{" "}
                      {divCheck.instrument_currency}
                    </span>
                  )}
              </div>
              {divCheck.issues.map((i) => (
                <div
                  key={i.code}
                  style={{
                    color:
                      i.level === "error" ? "#f87171" : i.level === "warn" ? "#facc15" : "#777",
                  }}
                >
                  {i.level === "error" ? "✕" : i.level === "warn" ? "!" : "·"} {i.message}
                  {i.fix && (
                    <button
                      type="button"
                      className="ml-2 underline font-bold"
                      style={{ color: "#4ade80" }}
                      onClick={() => {
                        const { label: _l, ...fix } = i.fix ?? { label: "" };
                        setCurrencyTouched(true);
                        setDivForm((f) => ({ ...f, ...fix }));
                      }}
                    >
                      {i.fix.label}
                    </button>
                  )}
                  {i.alt_fix && (
                    <button
                      type="button"
                      className="ml-2 underline"
                      style={{ color: colors.textSecondary }}
                      onClick={() => {
                        setCurrencyTouched(true);
                        setDivForm((f) => ({ ...f, currency: i.alt_fix?.currency ?? f.currency }));
                      }}
                    >
                      {i.alt_fix.label}
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
          {divSaveError && (
            <div role="alert" className="mt-1 text-[9px] text-bb-down-soft">
              {divSaveError.text}
              {divSaveError.force && (
                <button
                  type="button"
                  className="ml-2 underline font-bold"
                  onClick={() => saveDiv(true)}
                  title="The numbers are right (special dividend, broker rounding…) — save as typed"
                >
                  SAVE ANYWAY
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {/* FILTER — one strip per ledger */}
      {subTab === "cash" && (
        <LedgerFilterBar
          filter={filters.cash}
          onUpdate={updateFilter("cash")}
          typeOptions={[
            { key: "DEPOSIT", label: "DEPOSIT", color: "#4ade80" },
            { key: "WITHDRAW", label: "WITHDRAW", color: "#f87171" },
            { key: "TRANSFER", label: "TRANSFER", color: "#60a5fa" },
          ]}
          accounts={accountId === "all" ? accountOptions : []}
          years={yearsOf(cash, (c) => c.date)}
          placeholder="search note / account"
          colors={colors}
          summary={(() => {
            const inflow = filteredCash
              .filter((c) => c.investment > 0)
              .reduce((a, c) => a + c.investment, 0);
            const outflow = filteredCash
              .filter((c) => c.investment < 0)
              .reduce((a, c) => a - c.investment, 0);
            return (
              <>
                {shownOf(filteredCash.length, cash.length)} · in{" "}
                <span style={{ color: "#4ade80" }}>฿{fmtAmt(inflow)}</span> · out{" "}
                <span style={{ color: "#f87171" }}>฿{fmtAmt(outflow)}</span> · net{" "}
                <span style={{ color: colors.text }}>
                  {inflow - outflow < 0 ? "-" : ""}฿{fmtAmt(Math.abs(inflow - outflow))}
                </span>
              </>
            );
          })()}
        />
      )}
      {subTab === "dividends" && (
        <LedgerFilterBar
          filter={filters.dividends}
          onUpdate={updateFilter("dividends")}
          typeOptions={[
            { key: "THB", label: "THB", color: colors.accent },
            { key: "USD", label: "USD", color: colors.accent },
          ]}
          accounts={accountId === "all" ? accountOptions : []}
          years={yearsOf(dividends, (d) => d.pay_date || d.ex_date || "")}
          placeholder="search asset"
          colors={colors}
          summary={
            <>
              {shownOf(filteredDivs.length, dividends.length)} · received{" "}
              <span style={{ color: "#4ade80" }}>
                {mixedMoney(
                  sumBy(
                    filteredDivs,
                    (d) => d.currency || "THB",
                    (d) => d.total_received
                  )
                )}
              </span>
            </>
          }
        />
      )}
      {subTab === "reinvest" && (
        <LedgerFilterBar
          filter={filters.reinvest}
          onUpdate={updateFilter("reinvest")}
          typeOptions={[
            { key: "DIV", label: "FROM DIV", color: colors.accent },
            { key: "TRADE", label: "TRADE", color: "#c084fc" },
          ]}
          accounts={accountId === "all" ? accountOptions : []}
          years={yearsOf(reinvestRows, (r) => r.date)}
          placeholder="search asset / source"
          colors={colors}
          summary={
            <>
              {shownOf(filteredReinvest.length, reinvestRows.length)} · reinvested{" "}
              <span style={{ color: "#c084fc" }}>
                {mixedMoney(
                  sumBy(
                    filteredReinvest,
                    (r) => r.currency,
                    (r) => r.reinvestAmount
                  )
                )}
              </span>
            </>
          }
        />
      )}

      {/* CASH TABLE */}
      {subTab === "cash" && (
        <div className="overflow-x-auto" style={{ maxHeight: "calc(100vh - 320px)" }}>
          <table className="w-full text-[10px] font-mono" style={{ borderCollapse: "collapse" }}>
            <thead>
              <tr style={{ background: "#0a0a0a", borderBottom: `1px solid ${colors.border}` }}>
                {["DATE", "ACCOUNT", "TYPE", "SUB / NOTE", "AMOUNT", "NET CAPITAL", ""].map((h) => (
                  <th
                    key={h}
                    className="px-2 py-1 text-left text-[9px] font-bold"
                    style={{ color: colors.textSecondary }}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {cash.length === 0 && ready && (
                <tr>
                  <td
                    colSpan={7}
                    className="px-3 py-4 text-center text-[9px]"
                    style={{ color: colors.textSecondary }}
                  >
                    No cash entries — click + ADD
                  </td>
                </tr>
              )}
              {cash.length > 0 && filteredCash.length === 0 && (
                <tr>
                  <td
                    colSpan={7}
                    className="px-3 py-4 text-center text-[9px]"
                    style={{ color: colors.textSecondary }}
                  >
                    No entries match the filter
                  </td>
                </tr>
              )}
              {filteredCash.map((c) => {
                const flow = flowOf(c);
                const isTransfer = c.entry_type === "TRANSFER";
                const flowColor = isTransfer ? "#60a5fa" : c.investment < 0 ? "#f87171" : "#4ade80";
                const label =
                  flow === "DEPOSIT"
                    ? "DEPOSIT"
                    : flow === "WITHDRAW"
                      ? "WITHDRAW"
                      : flow === "TRANSFER_OUT"
                        ? "⇄ OUT"
                        : "⇄ IN";
                const bal = runningCapital.get(c.id) ?? 0;
                return (
                  <tr
                    key={c.id}
                    className="hover:bg-[#111] group"
                    style={{ borderBottom: "1px solid #1a1a1a" }}
                  >
                    <td className="px-2 py-1" style={{ color: colors.textSecondary }}>
                      {c.date}
                    </td>
                    <td className="px-2 py-1">{c.account_id}</td>
                    <td className="px-2 py-1 text-[9px] font-bold" style={{ color: flowColor }}>
                      {label}
                    </td>
                    <td className="px-2 py-1 text-[8px]" style={{ color: "#555" }}>
                      {c.note || "—"}
                    </td>
                    <td className="px-2 py-1 font-bold tabular-nums" style={{ color: flowColor }}>
                      {c.investment < 0 ? "−" : "+"}฿{fmtAmt(Math.abs(c.investment))}
                    </td>
                    <td className="px-2 py-1 tabular-nums" style={{ color: colors.textSecondary }}>
                      {bal < 0 ? "-" : ""}฿{fmtAmt(Math.abs(bal))}
                    </td>
                    <td className="px-2 py-1 whitespace-nowrap opacity-60 group-hover:opacity-100">
                      {!isTransfer && (
                        <button
                          type="button"
                          onClick={() => editCash(c)}
                          className="text-[8px] mr-1 hover:underline"
                          style={{ color: colors.accent }}
                        >
                          EDIT
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setDeleteCashTarget(c)}
                        className="text-[8px] hover:underline"
                        style={{ color: "#f87171" }}
                      >
                        DEL
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* DIVIDENDS TABLE */}
      {subTab === "dividends" && (
        <div className="overflow-x-auto" style={{ maxHeight: "calc(100vh - 320px)" }}>
          <table className="w-full text-[10px] font-mono" style={{ borderCollapse: "collapse" }}>
            <thead>
              <tr style={{ background: "#0a0a0a", borderBottom: `1px solid ${colors.border}` }}>
                {["ASSET", "ACCOUNT", "EX DATE", "PAY DATE", "/ UNIT", "RECEIVED", ""].map((h) => (
                  <th
                    key={h}
                    className="px-2 py-1 text-left text-[9px] font-bold"
                    style={{ color: colors.textSecondary }}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {dividends.length === 0 && ready && (
                <tr>
                  <td
                    colSpan={7}
                    className="px-3 py-4 text-center text-[9px]"
                    style={{ color: colors.textSecondary }}
                  >
                    No dividends — click + ADD
                  </td>
                </tr>
              )}
              {dividends.length > 0 && filteredDivs.length === 0 && (
                <tr>
                  <td
                    colSpan={7}
                    className="px-3 py-4 text-center text-[9px]"
                    style={{ color: colors.textSecondary }}
                  >
                    No dividends match the filter
                  </td>
                </tr>
              )}
              {filteredDivs.map((d) => (
                <tr
                  key={d.id}
                  className="hover:bg-[#111] group"
                  style={{ borderBottom: "1px solid #1a1a1a" }}
                >
                  <td className="px-2 py-1 font-bold" style={{ color: colors.accent }}>
                    {d.asset}
                    {d.id.startsWith("auto-div-") && (
                      <span
                        className="ml-1 text-[7px] font-normal"
                        style={{ color: "#a78bfa" }}
                        title="Booked automatically (held on the ex-date × market per-unit, gross). Check total and pay date against the broker statement and EDIT if they differ — a later pass never overwrites your edit."
                      >
                        AUTO
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-1">{d.account_id}</td>
                  <td className="px-2 py-1" style={{ color: colors.textSecondary }}>
                    {d.ex_date || "—"}
                  </td>
                  <td className="px-2 py-1" style={{ color: colors.textSecondary }}>
                    {d.pay_date || "—"}
                  </td>
                  <td className="px-2 py-1">
                    {d.currency === "THB" ? "฿" : "$"}
                    {d.amount_per_unit.toFixed(4)}
                  </td>
                  <td className="px-2 py-1 font-bold" style={{ color: "#4ade80" }}>
                    {money(d.total_received, d.currency)}
                  </td>
                  <td className="px-2 py-1 whitespace-nowrap opacity-60 group-hover:opacity-100">
                    <button
                      type="button"
                      onClick={() => editDiv(d)}
                      className="text-[8px] mr-1 hover:underline"
                      style={{ color: colors.accent }}
                    >
                      EDIT
                    </button>
                    <button
                      type="button"
                      onClick={() => setDeleteDivTarget(d)}
                      className="text-[8px] hover:underline"
                      style={{ color: "#f87171" }}
                    >
                      DEL
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* REINVESTMENT TABLE */}
      {subTab === "reinvest" && (
        <div className="overflow-x-auto" style={{ maxHeight: "calc(100vh - 320px)" }}>
          <table className="w-full text-[10px] font-mono" style={{ borderCollapse: "collapse" }}>
            <thead>
              <tr style={{ background: "#0a0a0a", borderBottom: `1px solid ${colors.border}` }}>
                {[
                  "SOURCE",
                  "ACCOUNT",
                  "PAY DATE",
                  "DIV AMT",
                  "REINVEST AMT",
                  "ASSET",
                  "PRICE",
                  "UNITS",
                  "",
                ].map((h) => (
                  <th
                    key={h}
                    className="px-2 py-1 text-left text-[9px] font-bold"
                    style={{ color: colors.textSecondary }}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {reinvestRows.length === 0 && ready && (
                <tr>
                  <td
                    colSpan={9}
                    className="px-3 py-4 text-center text-[9px]"
                    style={{ color: colors.textSecondary }}
                  >
                    No reinvestments — tick REINVEST in RECORD, or fill reinvest fields in DIVIDENDS
                  </td>
                </tr>
              )}
              {reinvestRows.length > 0 && filteredReinvest.length === 0 && (
                <tr>
                  <td
                    colSpan={9}
                    className="px-3 py-4 text-center text-[9px]"
                    style={{ color: colors.textSecondary }}
                  >
                    No reinvestments match the filter
                  </td>
                </tr>
              )}
              {filteredReinvest.map((r) => (
                <tr
                  key={r.key}
                  className="hover:bg-[#111] group"
                  style={{ borderBottom: "1px solid #1a1a1a" }}
                >
                  <td
                    className="px-2 py-1 font-bold"
                    style={{ color: r.trade ? "#c084fc" : colors.accent }}
                  >
                    {r.source}
                  </td>
                  <td className="px-2 py-1">{r.account_id}</td>
                  <td className="px-2 py-1" style={{ color: colors.textSecondary }}>
                    {r.date || "—"}
                  </td>
                  <td className="px-2 py-1" style={{ color: "#4ade80" }}>
                    {r.divAmount === null ? "—" : money(r.divAmount, r.currency)}
                  </td>
                  <td className="px-2 py-1 font-bold" style={{ color: "#c084fc" }}>
                    {money(r.reinvestAmount, r.currency)}
                  </td>
                  <td className="px-2 py-1 font-bold" style={{ color: colors.accent }}>
                    {r.asset || "—"}
                  </td>
                  <td className="px-2 py-1">{r.price > 0 ? money(r.price, r.currency) : "—"}</td>
                  <td className="px-2 py-1">{r.units > 0 ? r.units.toFixed(4) : "—"}</td>
                  <td className="px-2 py-1 whitespace-nowrap opacity-60 group-hover:opacity-100">
                    {r.dividend && (
                      <>
                        <button
                          type="button"
                          onClick={() => r.dividend && editDiv(r.dividend)}
                          className="text-[8px] mr-1 hover:underline"
                          style={{ color: colors.accent }}
                        >
                          EDIT
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeleteDivTarget(r.dividend ?? null)}
                          className="text-[8px] hover:underline"
                          style={{ color: "#f87171" }}
                        >
                          DEL
                        </button>
                      </>
                    )}
                    {r.trade && (
                      <button
                        type="button"
                        onClick={() => r.trade && untagTrade(r.trade.id)}
                        className="text-[8px] hover:underline"
                        style={{ color: "#f87171" }}
                        title="Remove the reinvest tag — the trade itself is untouched"
                      >
                        UNTAG
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {deleteCashTarget && (
        <ConfirmDeleteModal
          title="DELETE CASH FLOW"
          message={
            deleteCashTarget.entry_type === "TRANSFER"
              ? `Delete ${deleteCashTarget.date} transfer (${deleteCashTarget.account_id})? This deletes BOTH linked rows. Cannot be undone.`
              : `Delete ${deleteCashTarget.date} entry (${deleteCashTarget.account_id})? This cannot be undone.`
          }
          colors={colors}
          onCancel={() => setDeleteCashTarget(null)}
          onConfirm={async () => {
            await deleteRow(`/api/v2/portfolio/cash/${deleteCashTarget.id}`);
            setDeleteCashTarget(null);
          }}
        />
      )}

      {deleteDivTarget && (
        <ConfirmDeleteModal
          title="DELETE DIVIDEND"
          message={`Delete ${deleteDivTarget.asset} dividend (${deleteDivTarget.ex_date || deleteDivTarget.pay_date})? This cannot be undone.`}
          colors={colors}
          onCancel={() => setDeleteDivTarget(null)}
          onConfirm={async () => {
            await deleteRow(`/api/v2/portfolio/dividends/${deleteDivTarget.id}`);
            setDeleteDivTarget(null);
          }}
        />
      )}
    </div>
  );
}
