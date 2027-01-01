"use client";
import { useQuery } from "@tanstack/react-query";
import { useAtomValue } from "jotai";
import { useCallback, useEffect, useRef, useState } from "react";
import { cashWrittenAtom } from "../../../atoms/quick-cash";
import { ErrorBoundary } from "../../../layout/error-boundary";
import { apiGet, errorText } from "../../../lib/api";
import { yearEndLine } from "../broker-opening";
import { dayText } from "../cash-days";
import { type Movement, capitalOf, movementsOf, sumMoney } from "../cash-movements";
import { sendWrite } from "../cash-write";
import { PAGE_COLUMN } from "../constants";
import { type Colors, isBookScope } from "../helpers";
import { BrokerOpeningModal, useBrokerOpenings } from "../modals/BrokerOpeningModal";
import { CashReconcileModal } from "../modals/CashReconcileModal";
import { ConfirmDeleteModal } from "../modals/ConfirmDeleteModal";
import { portfolioQueries } from "../queries";
import { subCashRows } from "../sub-ports";
import { LatestOnly } from "../symbol-lookup";
import type { CashEntry, Dividend, Summary, Trade } from "../types";
import { AutoDividendStrip } from "../ui/AutoDividendStrip";
import type { TransferHint } from "../ui/SlipReader";
import { LedgerWalletStrip, useCashChanged } from "../ui/ledger-client";
import { ClosingHistoryPanel } from "./cash/ClosingHistoryPanel";
import { type DivSuggestion, DividendForm } from "./cash/DividendForm";
import { FlowForm } from "./cash/FlowForm";
import { LoansPanel } from "./cash/LoansPanel";
import { type MoveFilter, MovementsPanel } from "./cash/MovementsPanel";
import { ReservePanel } from "./cash/ReservePanel";
import { SubscriptionsPanel } from "./cash/SubscriptionsPanel";
import { TransferForm } from "./cash/TransferForm";
import { Figure, Parts, money, monies } from "./cash/form";

/** The three lists, and the account they were read for: rows of another account
 *  are never shown (or summed) under this one while its own are on the way. */
interface Ledger {
  scope: string;
  cash: CashEntry[];
  dividends: Dividend[];
  reinvestTrades: Trade[];
}
const NOTHING_READ: Omit<Ledger, "scope"> = { cash: [], dividends: [], reinvestTrades: [] };

type OpenForm =
  | { kind: "flow"; flow?: "DEPOSIT" | "WITHDRAW"; entry?: CashEntry; slip?: TransferHint }
  | { kind: "transfer" }
  | { kind: "dividend"; entry?: Dividend; suggestion?: DivSuggestion };

/** PORT → CASH: one page (2026-12-23) — the figures, what is paid for every
 *  month, what is owed, and every movement of money in one list. */
export function CashTab({
  accountId,
  summary,
  colors,
  prefill = null,
}: {
  accountId: string;
  summary?: Summary | null;
  colors: Colors;
  /** A bank transfer slip read on RECORD: open the deposit form with it filled in. */
  prefill?: (TransferHint & { seq: number }) | null;
}) {
  const [book, setBook] = useState<Ledger | null>(null);
  const ready = book?.scope === accountId;
  const { cash, dividends, reinvestTrades } = ready ? book : NOTHING_READ;
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const loads = useRef(new LatestOnly());
  const cashChanged = useCashChanged();
  const written = useAtomValue(cashWrittenAtom);
  const [filter, setFilter] = useState<MoveFilter>("all");
  // `n` remounts the form, so each opening is a new entry.
  const [form, setForm] = useState<(OpenForm & { n: number }) | null>(null);
  const open = useCallback((f: OpenForm) => setForm((cur) => ({ ...f, n: (cur?.n ?? 0) + 1 })), []);
  const [cashEditOpen, setCashEditOpen] = useState(false);
  const [brokerOpen, setBrokerOpen] = useState(false);
  const [deleting, setDeleting] = useState<Movement | null>(null);
  const openings = useBrokerOpenings(accountId);
  const yearEnd = yearEndLine(openings.data?.accounts ?? []);
  const subs = useQuery(portfolioQueries.subscriptions()).data?.totals;
  const [suggestions, setSuggestions] = useState<DivSuggestion[]>([]);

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

  const suggestionLoads = useRef(new LatestOnly());
  const fetchSuggestions = useCallback(async () => {
    const current = suggestionLoads.current.start();
    try {
      const qs = accountId !== "all" ? `?account_id=${encodeURIComponent(accountId)}` : "";
      const data = await apiGet<{ suggestions?: DivSuggestion[] }>(
        `/api/v2/portfolio/dividend-suggestions${qs}`
      );
      if (current()) setSuggestions(data.suggestions ?? []);
    } catch {
      // A shortcut; without it the form still works.
      if (current()) setSuggestions([]);
    }
  }, [accountId]);

  useEffect(() => {
    const guards = [loads.current, suggestionLoads.current];
    setLoadError(null);
    setRowError(null);
    void load();
    void fetchSuggestions();
    return () => {
      for (const g of guards) g.cancel();
    };
  }, [load, fetchSuggestions]);

  // Recorded over this page (core/quick-cash.tsx): the rows here are not a query.
  const seen = useRef(written);
  useEffect(() => {
    if (seen.current === written) return;
    seen.current = written;
    void load();
  }, [written, load]);

  /** After any write, answered or not: the rows here, CASH in the header, the wallets. */
  const reread = () => {
    void load();
    void cashChanged();
  };
  const dividendWritten = () => {
    reread();
    void fetchSuggestions();
  };

  // The slip's guess (in or out, which account) is shown pre-picked, never
  // saved — the person checks it against the slip and presses SAVE.
  useEffect(() => {
    if (prefill) open({ kind: "flow", slip: prefill });
  }, [prefill, open]);

  const untag = async (t: Trade) => {
    setRowError(null);
    const r = await sendWrite(`/api/v2/portfolio/trades/${t.id}`, "PATCH", {
      is_reinvest: false,
      adjustment_reason: "Untagged from REINVEST",
    });
    if (r.status !== "done") setRowError(`Could not untag it: ${r.message}`);
    reread();
  };

  const wholeBook = isBookScope(accountId);
  const accounts = (summary?.accounts ?? []).map((a) => a.account);
  const account = wholeBook ? (accounts[0]?.id ?? "") : accountId;
  // Two different figures on purpose: the capital is what was typed into this
  // ledger; cash also folds in what closed positions earned and what is still
  // invested. Each figure's own line says which it is.
  const own = summary?.accounts.find((a) => a.account.id === accountId);
  const cashNow = wholeBook ? summary?.total_cash_base : own?.cash_base;
  const reconciled = wholeBook ? summary?.cash_is_estimate === false : !!own?.cash_reconciled_at;
  const ccy = summary?.base_currency === "USD" ? "USD" : "THB";
  const capital = capitalOf(cash);
  const moves = movementsOf(cash, dividends, reinvestTrades);
  const sumOf = (kind: Movement["kind"]) => sumMoney(moves.filter((m) => m.kind === kind));
  const divs = useQuery(portfolioQueries.dividendTotals(ccy, accountId)).data?.total;
  const reinvested = monies(sumOf("REINVEST"));

  const formProps = { account, accounts, onClose: () => setForm(null) };
  const act = "text-[11px] font-bold text-bb-accent disabled:text-bb-text-dim";

  return (
    <div className="h-full overflow-y-auto overflow-x-hidden">
      <div className={PAGE_COLUMN}>
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-x-4 gap-y-4 sm:gap-x-8 lg:grid-cols-4">
            <Figure
              label="Cash now"
              value={cashNow == null ? "—" : money(cashNow, ccy)}
              bad={cashNow != null && cashNow < 0}
              sub={
                <>
                  {reconciled
                    ? "Matches the balance set from the broker"
                    : "Estimated from the entries booked"}
                  {!wholeBook && own?.sub_cash && (
                    <Parts rows={subCashRows(own.sub_cash).map(([k, n]) => [k, money(n, ccy)])} />
                  )}
                </>
              }
              title="Money put in + realized profit + dividends − cost of what is still held, with any balance set from the broker. That is why it differs from net money put in."
            />
            <Figure
              label="Net money put in"
              value={ready ? money(capital.net) : "—"}
              sub={
                ready && (
                  <Parts
                    rows={[
                      ["Deposits", money(capital.deposited)],
                      ["Withdrawals", money(capital.withdrawn)],
                      ...(capital.transferred
                        ? [["Net transfers", money(capital.transferred)] as const]
                        : []),
                    ]}
                  />
                )
              }
            />
            <Figure
              label="Dividends received"
              value={divs ? money(divs.received, ccy) : "—"}
              title="Counted from the pay date; one still to be paid is under Awaiting payment and in no cash figure. Dividends paid in another currency are converted at the rate of the day they were paid."
              sub={
                ready &&
                divs && (
                  <Parts
                    rows={[
                      ...monies(divs.pending_native).map((v) => ["Awaiting payment", v] as const),
                      ...(divs.next_day ? [["Next paid", dayText(divs.next_day)] as const] : []),
                      ...(Object.keys(divs.received_native).some((c) => c !== ccy)
                        ? monies(divs.received_native).map(
                            (v) => [v.startsWith("฿") ? "In baht" : "In dollars", v] as const
                          )
                        : []),
                      ...(reinvested.length ? reinvested : [money(0)]).map(
                        (v) => ["Reinvested", v] as const
                      ),
                    ]}
                  />
                )
              }
            />
            <Figure
              label="Subscriptions per month"
              value={subs ? money(subs.per_month_thb) : "—"}
              sub={
                subs && (
                  <Parts
                    rows={[
                      ["A year", money(subs.per_year_thb)],
                      ["All costs paid", money(subs.paid_thb)],
                    ]}
                  />
                )
              }
            />
          </div>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <button type="button" className={act} onClick={() => open({ kind: "flow" })}>
              + Deposit
            </button>
            <button
              type="button"
              className={act}
              onClick={() => open({ kind: "flow", flow: "WITHDRAW" })}
            >
              − Withdraw
            </button>
            <button
              type="button"
              className={act}
              disabled={accounts.length < 2}
              onClick={() => open({ kind: "transfer" })}
            >
              ⇄ Transfer
            </button>
            <button type="button" className={act} onClick={() => open({ kind: "dividend" })}>
              + Dividend
            </button>
            <span className="ml-auto flex flex-wrap gap-x-5 gap-y-2 text-[11px] text-bb-text-sec">
              {summary && (
                <button type="button" onClick={() => setCashEditOpen(true)}>
                  Adjust cash
                </button>
              )}
              <button
                type="button"
                onClick={() => setBrokerOpen(true)}
                title="Set cash to the balance the broker shows; entries after that day carry on from it"
              >
                Set from broker
              </button>
              <button type="button" onClick={() => void load()} disabled={loading}>
                {loading ? "Loading…" : "↻ Refresh"}
              </button>
            </span>
          </div>
          {yearEnd && (
            <button
              type="button"
              onClick={() => setBrokerOpen(true)}
              className="text-left text-[11px] text-bb-accent"
            >
              {yearEnd}
            </button>
          )}
          {(loadError || rowError) && (
            <div role="alert" className="text-[11px] text-bb-down-soft">
              {loadError &&
                `Could not read the entries: ${loadError} ${ready ? "What you see is the previous data." : "Nothing is loaded for this account yet."} Press ↻ to try again.`}
              {loadError && rowError && " · "}
              {rowError}
            </div>
          )}
          {form?.kind === "flow" && (
            <FlowForm
              key={form.n}
              {...formProps}
              entry={form.entry}
              slip={form.slip}
              flow={form.flow}
              summary={summary}
              colors={colors}
              onWritten={reread}
            />
          )}
          {form?.kind === "transfer" && (
            <TransferForm
              key={form.n}
              {...formProps}
              accountId={accountId}
              colors={colors}
              onWritten={reread}
            />
          )}
          {form?.kind === "dividend" && (
            <DividendForm
              key={form.n}
              {...formProps}
              entry={form.entry}
              suggestion={form.suggestion}
              onWritten={dividendWritten}
            />
          )}
          <LedgerWalletStrip
            accountId={accountId}
            thbPerUsd={summary?.thb_per_usd}
            colors={colors}
          />
        </div>

        {/* One box each: a panel that crashes must not take the page (Reserve did, 2026-12-28). */}
        <ErrorBoundary name="INVESTING COSTS">
          <SubscriptionsPanel colors={colors} />
        </ErrorBoundary>

        <ErrorBoundary name="LOANS">
          <LoansPanel accounts={accounts} colors={colors} onCash={reread} />
        </ErrorBoundary>

        <ErrorBoundary name="RESERVE">
          <ReservePanel colors={colors} />
        </ErrorBoundary>

        <ErrorBoundary name="CLOSING HISTORY">
          <ClosingHistoryPanel
            key={accountId}
            accountId={accountId}
            onSetFromBroker={() => setBrokerOpen(true)}
            colors={colors}
          />
        </ErrorBoundary>

        <MovementsPanel
          key={accountId}
          cash={cash}
          dividends={dividends}
          reinvestTrades={reinvestTrades}
          accounts={accounts}
          wholeBook={wholeBook}
          ready={ready}
          kind={filter}
          onKind={setFilter}
          onEditCash={(entry) => open({ kind: "flow", entry })}
          onEditDividend={(entry) => open({ kind: "dividend", entry })}
          onDelete={setDeleting}
          onUntag={untag}
          colors={colors}
          notices={
            <>
              {filter === "dividend" && (
                <AutoDividendStrip colors={colors} onBooked={dividendWritten} />
              )}
              {suggestions.length > 0 && (
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pb-2 text-[11px] text-bb-text-sec">
                  Dividends not booked yet
                  {suggestions.map((s) => (
                    <button
                      key={`${s.asset}-${s.account_id}-${s.ex_date}`}
                      type="button"
                      className="text-bb-blue"
                      onClick={() => open({ kind: "dividend", suggestion: s })}
                    >
                      + {s.asset} XD {dayText(s.ex_date)}
                    </button>
                  ))}
                </div>
              )}
            </>
          }
        />
      </div>

      {cashEditOpen && summary && (
        <CashReconcileModal
          summary={summary}
          currency={ccy}
          colors={colors}
          accountId={accountId}
          onClose={() => setCashEditOpen(false)}
        />
      )}
      {brokerOpen && (
        <BrokerOpeningModal
          scope={accountId}
          accountId={openings.data?.accounts.find((a) => a.year_end)?.account_id}
          onClose={() => setBrokerOpen(false)}
        />
      )}
      {deleting && (
        <ConfirmDeleteModal
          title={deleting.dividend ? "Delete dividend" : "Delete cash entry"}
          message={`Delete ${deleting.dividend ? `the ${deleting.asset} dividend` : "the entry"} of ${deleting.date ? dayText(deleting.date) : "no date"}, ${money(deleting.amount, deleting.currency)}${
            deleting.kind === "TRANSFER" ? ", on both accounts" : ""
          }? This cannot be undone.`}
          colors={colors}
          onCancel={() => setDeleting(null)}
          onConfirm={async () => {
            const id = deleting.dividend?.id ?? deleting.cash?.id;
            const r = await sendWrite(
              `/api/v2/portfolio/${deleting.dividend ? "dividends" : "cash"}/${id}`,
              "DELETE"
            );
            dividendWritten();
            if (r.status !== "done") throw new Error(r.message);
            setDeleting(null);
          }}
        />
      )}
    </div>
  );
}
