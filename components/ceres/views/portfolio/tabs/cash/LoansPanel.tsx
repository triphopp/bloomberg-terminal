"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAtom } from "jotai";
import { useEffect, useMemo, useRef, useState } from "react";
import { cashRequestAtom } from "../../../../atoms";
import { errorText } from "../../../../lib/api";
import { dayText } from "../../cash-days";
import { sendWrite } from "../../cash-write";
import type { Colors } from "../../helpers";
import { addMonths, dayOf, payDayText } from "../../loan-days";
import { instalments, oldestShort } from "../../loan-instalments";
import { lumpAtEnd } from "../../loan-periods";
import { type Loan, type LoanEntry, type LoanRow, loanRows, nearRows } from "../../loan-view";
import { ConfirmDeleteModal } from "../../modals/ConfirmDeleteModal";
import { portfolioQueries } from "../../queries";
import { Card } from "../../ui/Section";
import { Day } from "./Day";
import { LoanChart } from "./LoanChart";
import { LoanCompare } from "./LoanCompare";
import { type LoanAction, LoanEntryForm } from "./LoanEntryForm";
import { EVERY, LOANS_API, LoanForm, METHOD } from "./LoanForm";
import { LoanInstalments } from "./LoanInstalments";
import { LoanParts } from "./LoanPeriods";
import { LoanWhatIf } from "./LoanWhatIf";
import { SOON, inDays } from "./SubscriptionForm";
import { type AccountOption, Choice, Figure, Heading, money } from "./form";

const WORD = {
  DRAW: "Received",
  PAYMENT: "Payment",
  FEE: "Fee or penalty",
  CHECK: "Lender's balance",
} as const;

const percent = (n: number) => `${n.toFixed(2)}%`;

/** The day of the month the instalments fall on; null when there are none. */
function payDayOf(l: Loan): number | null {
  if (l.method === "BULLET" || (l.method === "FLEXIBLE" && l.min_payment == null)) return null;
  if (l.first_payment) return dayOf(l.first_payment);
  const draw = l.entries.find((e) => e.kind === "DRAW" && !e.reversed);
  return draw ? dayOf(addMonths(draw.date, l.frequency_months)) : null;
}

function termsOf(l: Loan): string {
  const agreed = l.method === "PERIODS" ? l.rate : (l.rates.at(-1)?.rate ?? 0);
  const parts = [
    METHOD[l.method],
    l.method === "PERIODS"
      ? `${percent(agreed)} a year ${l.planned ? "to begin with" : "now"}`
      : `${percent(agreed)} a year${l.rate_basis === "FLAT" ? " flat" : ""}`,
  ];
  if (l.effective_rate != null && l.effective_rate.toFixed(2) !== agreed.toFixed(2))
    parts.push(`really ${percent(l.effective_rate)}`);
  const day = payDayOf(l);
  if (day)
    parts.push(
      `on the ${payDayText(day)} of ${l.frequency_months === 1 ? "every month" : `the month, every ${EVERY[l.frequency_months]}`}`
    );
  if (l.min_payment != null) parts.push(`at least ${money(l.min_payment)}`);
  if (l.available != null) parts.push(`${money(l.available)} of the limit left`);
  if (l.lender) parts.unshift(l.lender);
  return parts.join(" · ");
}

/** A loan that is only planned: what it would ask for. Nothing is owed. */
function PlanFigures({ l }: { l: Loan }) {
  const draw = l.entries.find((e) => e.kind === "DRAW" && !e.reversed);
  const lump = lumpAtEnd(l);
  return (
    <div className="grid grid-cols-2 gap-x-8 gap-y-3 lg:grid-cols-4">
      <Figure
        label="To be borrowed"
        value={money(draw?.amount ?? 0)}
        sub={
          draw && (
            <>
              <Day value={draw.date} />
              {draw.fee > 0 && ` · ${money(draw.fee)} kept back`}
            </>
          )
        }
      />
      <Figure
        label="First payment"
        value={l.next_amount != null ? money(l.next_amount) : "—"}
        sub={l.next_date && <Day value={l.next_date} />}
      />
      <Figure
        label="It would cost"
        value={l.whole_cost != null ? money(l.whole_cost) : "—"}
        sub="Interest and fees, all of it"
      />
      <Figure
        label="Paid off by"
        value={l.payoff_date ? <Day value={l.payoff_date} /> : "Not agreed"}
        sub={lump != null && `${money(lump)} of it in one go on that day`}
      />
    </div>
  );
}

function Figures({ l }: { l: Loan }) {
  const flexible = l.method === "FLEXIBLE";
  const days = l.days_left ?? 0;
  return (
    <div className="grid grid-cols-2 gap-x-8 gap-y-3 lg:grid-cols-4">
      <Figure
        label="Still owed"
        value={money(l.owed)}
        sub={`Principal ${money(l.principal)} · Interest ${money(l.interest_due)}${
          l.fees_due > 0 ? ` · Fees ${money(l.fees_due)}` : ""
        }`}
      />
      {flexible && !l.next_date ? (
        <Figure
          label="Paid this month"
          value={money(l.paid_this_month)}
          bad={l.owed > 0 && l.paid_this_month < l.interest_month}
          sub={`Under ${money(l.interest_month)} a month, the debt grows`}
        />
      ) : (
        <Figure
          label="Next payment"
          value={l.next_amount != null ? money(l.next_amount) : l.next_date ? "All of it" : "—"}
          sub={
            l.next_date && (
              <>
                <Day value={l.next_date} />{" "}
                <span className={days <= SOON ? "font-bold text-bb-warn" : ""}>{inDays(days)}</span>
                {l.arrears > 0 && ` · with the ${money(l.arrears)} overdue`}
              </>
            )
          }
        />
      )}
      <Figure
        label="It has cost"
        value={money(l.interest_cost)}
        sub={`Interest so far${l.fee_cost > 0 ? ` · Fees ${money(l.fee_cost)}` : ""}${
          l.interest_left != null && l.owed > 0 ? ` · ${money(l.interest_left)} still to come` : ""
        }`}
      />
      <Figure
        label={l.status === "closed" ? "Paid off" : "Paid off by"}
        value={
          l.payoff_date ? (
            <Day value={l.payoff_date} />
          ) : l.pace == null && flexible ? (
            "Too early to say"
          ) : (
            "Never at this pace"
          )
        }
        sub={
          <>
            {l.pace != null && l.owed > 0 && `At ${money(l.pace)} a month, as lately`}
            {l.pace == null && flexible && l.owed > 0 && "After 3 months of record"}
            {l.needed_per_month != null && l.due_date && (
              <div>
                {money(l.needed_per_month)} a month to be done by <Day value={l.due_date} />
              </div>
            )}
          </>
        }
      />
    </div>
  );
}

function detailOf(r: LoanRow, loan: Loan, nameOf: (id: string) => string): string {
  const e = r.entry;
  if (!e) return "";
  const parts = [e.note];
  const wrong = e.replaces && loan.entries.find((x) => x.id === e.replaces);
  if (wrong)
    parts.push(
      `Corrected ${dayText(e.saved_on)}, was ${money(wrong.amount)} on ${dayText(wrong.date)}`
    );
  if (e.kind === "DRAW" && e.fee > 0) parts.push(`${money(e.fee)} kept back`);
  if (e.book_amount > 0 && e.account_id)
    parts.push(
      e.kind === "DRAW"
        ? `${money(e.book_amount)} into ${nameOf(e.account_id)}`
        : `from ${nameOf(e.account_id)}`
    );
  if (e.from_reserve > 0) parts.push(`${money(e.from_reserve)} from the reserve`);
  if (e.kind === "CHECK" && e.adjusted) parts.push(`${money(e.adjusted)} against our own figure`);
  return parts.filter(Boolean).join(" · ");
}

function Rows({
  loan,
  rows,
  nameOf,
  onUndo,
  onEdit,
}: {
  loan: Loan;
  rows: readonly LoanRow[];
  nameOf: (id: string) => string;
  onUndo: (id: string) => void;
  onEdit: (entry: LoanEntry) => void;
}) {
  const [all, setAll] = useState(false);
  const [asking, setAsking] = useState<string | null>(null);
  const near = nearRows(rows);
  const lump = lumpAtEnd(loan) != null ? rows.at(-1) : null;
  const shown = all ? rows : near;
  const cell = "whitespace-nowrap py-1.5 pr-3 text-right font-mono";
  const amount = (n: number) => (n ? money(n) : "—");
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] text-[11px]">
        <thead>
          <tr className="text-left text-[10px] text-bb-text-sec">
            <th className="py-1 pr-3 font-normal">Date</th>
            <th className="py-1 pr-3 font-normal">Entry</th>
            <th className="py-1 pr-3 text-right font-normal">Amount</th>
            <th className="py-1 pr-3 text-right font-normal">Interest and fees</th>
            <th className="py-1 pr-3 text-right font-normal">Principal</th>
            <th className="py-1 pr-3 text-right font-normal">Principal left</th>
            <th aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => {
            const e = r.entry;
            const split = !e || e.kind === "PAYMENT";
            const detail = detailOf(r, loan, nameOf);
            return (
              <tr
                key={r.key}
                className={`border-t border-bb-border align-top ${
                  e && !e.reversed ? "text-bb-text" : "text-bb-text-sec"
                } ${e?.reversed ? "line-through" : ""}`}
              >
                <td className="whitespace-nowrap py-1.5 pr-3">
                  <Day value={r.date} />
                </td>
                <td className="py-1.5 pr-3">
                  {e
                    ? loan.planned
                      ? "To be received"
                      : WORD[e.kind]
                    : loan.method === "FLEXIBLE"
                      ? "At this pace"
                      : "To pay"}
                  {r === lump && (
                    <div className="text-[10px] text-bb-warn">All that is left, in one go</div>
                  )}
                  {detail && <div className="text-[10px] text-bb-text-sec">{detail}</div>}
                </td>
                <td className={cell}>{money(r.amount)}</td>
                <td className={cell}>{split ? amount(r.interest + r.fees) : ""}</td>
                <td className={cell}>{split ? amount(r.principal) : ""}</td>
                <td className={cell}>{r.balance != null && money(r.balance)}</td>
                <td className="whitespace-nowrap py-1.5 text-right text-bb-text-sec">
                  {e &&
                    !e.reversed &&
                    !loan.planned &&
                    (asking === e.id ? (
                      <>
                        <button
                          type="button"
                          className="font-bold text-bb-accent"
                          onClick={() => {
                            setAsking(null);
                            onUndo(e.id);
                          }}
                        >
                          {e.book_amount > 0 ? "Undo it and its cash entry" : "Undo it"}
                        </button>
                        <button type="button" className="ml-3" onClick={() => setAsking(null)}>
                          Keep
                        </button>
                      </>
                    ) : (
                      <>
                        <button type="button" onClick={() => onEdit(e)}>
                          Edit
                        </button>
                        <button type="button" className="ml-3" onClick={() => setAsking(e.id)}>
                          Undo
                        </button>
                      </>
                    ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {rows.length > near.length && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll((v) => !v)}
          className="mt-2 text-[11px] font-bold text-bb-accent"
        >
          {all ? "Show fewer" : `Show all ${rows.length} rows`}
        </button>
      )}
    </div>
  );
}

type Open = { n: number } & (
  | { kind: "loan"; item?: Loan }
  | { kind: "entry"; action: LoanAction; entry?: LoanEntry }
);

/** Money borrowed: a debt of the user's own. NAV does not include it; what went into
 *  the portfolio is an ordinary deposit in the list below. */
export function LoansPanel({
  accounts,
  colors,
  onCash,
}: {
  accounts: readonly AccountOption[];
  colors: Colors;
  /** The portfolio's own cash may have moved. */
  onCash: () => void;
}) {
  const qc = useQueryClient();
  const q = useQuery(portfolioQueries.loans());
  const [picked, setPicked] = useState<string | null>(null);
  // `n` remounts the form, so each opening is a new entry.
  const [form, setForm] = useState<Open | null>(null);
  const [trying, setTrying] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [deleting, setDeleting] = useState<Loan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savedId, setSavedId] = useState<string | null>(null);

  const items = q.data?.items ?? [];
  const today = q.data?.as_of ?? "";
  const reserve = q.data?.reserve ?? 0;
  // What it is kept in: a payment may need a share sold first.
  const jar = useQuery({ ...portfolioQueries.reserve(12), enabled: reserve > 0 }).data;
  const loan = items.find((l) => l.id === picked) ?? items[0];
  const rows = useMemo(() => {
    if (!loan) return [];
    const all = loanRows(loan);
    // A plan that was changed has no history worth reading.
    return loan.planned ? all.filter((r) => !r.entry?.reversed) : all;
  }, [loan]);
  const nameOf = (id: string) => accounts.find((a) => a.id === id)?.name ?? id;

  // An alert or a day on the calendar leads here: that loan, in sight.
  const [request, setRequest] = useAtom(cashRequestAtom);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!request?.loanId || q.isPending) return;
    setPicked(request.loanId);
    setRequest(null);
    box.current?.scrollIntoView({ block: "start" });
  }, [request, setRequest, q.isPending]);

  const written = () => {
    void qc.invalidateQueries({ queryKey: portfolioQueries.loans().queryKey });
    void qc.invalidateQueries({ queryKey: ["portfolio", "reserve"] });
    onCash();
  };
  const openLoan = (item?: Loan) =>
    setForm((cur) => ({ n: (cur?.n ?? 0) + 1, kind: "loan", item }));
  const openEntry = (action: LoanAction, entry?: LoanEntry) => {
    setSavedId(null);
    setForm((cur) => ({ n: (cur?.n ?? 0) + 1, kind: "entry", action, entry }));
  };
  const saved = (id: string | null) => {
    setSavedId(id);
    written();
  };
  const undo = async (id: string) => {
    if (!loan) return;
    setError(null);
    setSavedId(null);
    const r = await sendWrite(`${LOANS_API}/${loan.id}/events/${id}/reverse`, "POST");
    written();
    if (r.status !== "done") setError(r.message);
  };

  const planned = !!loan?.planned;
  const received = !!loan && !planned && loan.entries.some((e) => e.kind === "DRAW" && !e.reversed);
  const short = loan && received ? oldestShort(instalments(loan)) : null;
  const act = "text-[11px] text-bb-text-sec";
  return (
    <div ref={box}>
      <Card
        title=""
        tabs={
          <Heading sub="Money you owe. NAV does not take it off; paying principal back is not a cost, interest is">
            Loans
          </Heading>
        }
        colors={colors}
        right={
          <div className="flex flex-wrap items-center gap-x-7 gap-y-1">
            {loan && items.length > 1 && (
              <Choice
                options={items.map(
                  (l) => [l.planned ? `${l.name} (planned)` : l.name, l.id] as const
                )}
                value={loan.id}
                onChange={(id) => {
                  setPicked(id);
                  setForm(null);
                }}
              />
            )}
            <button
              type="button"
              aria-pressed={comparing}
              onClick={() => setComparing((v) => !v)}
              className={`text-[11px] ${comparing ? "font-bold text-bb-accent" : "text-bb-text-sec"}`}
            >
              Compare offers
            </button>
            <button
              type="button"
              onClick={() => openLoan()}
              className="text-[11px] font-bold text-bb-accent"
            >
              + Add loan
            </button>
          </div>
        }
      >
        {form?.kind === "loan" && (
          <div className="pb-3">
            <LoanForm
              key={form.n}
              item={form.item}
              accounts={accounts}
              onWritten={(id) => {
                if (id) setPicked(id);
                written();
              }}
              onClose={() => setForm(null)}
            />
          </div>
        )}
        {comparing && (
          <div className="pb-3">
            <LoanCompare
              planned={items.filter((l) => l.planned)}
              onClose={() => setComparing(false)}
            />
          </div>
        )}
        {(error || q.error) && (
          <div role="alert" className="pb-2 text-[11px] text-bb-down-soft">
            {error ?? `Could not read the loans: ${errorText(q.error)}`}
          </div>
        )}
        {!loan && !q.error && (
          <p className="text-[11px] text-bb-text-sec">
            {q.isPending
              ? "Loading…"
              : "No loans recorded. Add one to follow what is owed, what each payment pays off and what it costs."}
          </p>
        )}
        {loan && (
          <div className="flex flex-col gap-4 pt-1">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
              <span className="text-[11px] text-bb-text-sec">
                <span className="font-bold text-bb-text">{loan.name}</span>
                {planned && <span className="font-bold text-bb-warn"> · Planned</span>} ·{" "}
                {termsOf(loan)}
                {payDayOf(loan) != null && loan.status !== "closed" && (
                  <button
                    type="button"
                    className="ml-2 text-bb-accent"
                    onClick={() => openLoan(loan)}
                  >
                    Change the day
                  </button>
                )}
              </span>
              <span className="ml-auto flex flex-wrap gap-x-5 gap-y-2">
                {received && (
                  <button
                    type="button"
                    className="text-[11px] font-bold text-bb-accent"
                    onClick={() => openEntry("payment")}
                  >
                    Record payment
                  </button>
                )}
                {planned && (
                  <button
                    type="button"
                    className="text-[11px] font-bold text-bb-accent"
                    onClick={() => openEntry("borrowed")}
                  >
                    Borrowed
                  </button>
                )}
                {!planned && (!received || loan.method === "FLEXIBLE") && (
                  <button
                    type="button"
                    className="text-[11px] font-bold text-bb-accent"
                    onClick={() => openEntry("draw")}
                  >
                    {received ? "Borrow more" : "Money received"}
                  </button>
                )}
                {received && (
                  <button type="button" className={act} onClick={() => openEntry("check")}>
                    Lender's balance
                  </button>
                )}
                {received && loan.rate_basis !== "FLAT" && (
                  <button type="button" className={act} onClick={() => openEntry("rate")}>
                    Rate changed
                  </button>
                )}
                {received && loan.owed > 0 && (
                  <button
                    type="button"
                    aria-pressed={trying}
                    className={`text-[11px] ${trying ? "font-bold text-bb-accent" : "text-bb-text-sec"}`}
                    onClick={() => setTrying((v) => !v)}
                  >
                    What if
                  </button>
                )}
                <button type="button" className={act} onClick={() => openLoan(loan)}>
                  Edit
                </button>
                <button type="button" className={act} onClick={() => setDeleting(loan)}>
                  Delete
                </button>
              </span>
            </div>
            {loan.arrears > 0 && !short && (
              <div role="alert" className="text-[11px] font-bold text-bb-down-soft">
                {money(loan.arrears)} overdue
                {loan.overdue_since && (
                  <>
                    {" "}
                    since <Day value={loan.overdue_since} />
                  </>
                )}
                <span className="font-normal"> — record it if it has been paid</span>
              </div>
            )}
            {!received && !planned && (
              <p className="text-[11px] text-bb-warn">
                The money received was undone. Enter it again with "Money received", or delete the
                loan.
              </p>
            )}
            {received && loan.overpaid > 0 && (
              <div role="alert" className="text-[11px] text-bb-warn">
                {money(loan.overpaid)} was paid above all that was owed. Check the entries, or enter
                the lender's balance.
              </div>
            )}
            {form?.kind === "entry" && (
              <LoanEntryForm
                key={form.n}
                loan={loan}
                action={form.action}
                entry={form.entry}
                reserve={reserve}
                jar={jar}
                accounts={accounts}
                onWritten={saved}
                onClose={() => setForm(null)}
              />
            )}
            {received && (
              <LoanInstalments
                key={`instalments-${loan.id}`}
                loan={loan}
                today={today}
                reserve={reserve}
                jar={jar}
                nameOf={nameOf}
                savedId={savedId}
                onPaid={saved}
                onOther={() => openEntry("payment")}
                onUndo={undo}
                onCheck={() => openEntry("check")}
              />
            )}
            {planned && (
              <p className="text-[11px] text-bb-text-sec">
                Not borrowed: nothing is owed, no reminder is sent and no total holds it. Press
                Borrowed when the money has come.
              </p>
            )}
            {planned && <PlanFigures l={loan} />}
            {received && <Figures l={loan} />}
            {loan.parts.length > 0 && <LoanParts loan={loan} />}
            {trying && received && loan.owed > 0 && loan.status !== "upcoming" && (
              <LoanWhatIf key={`what-if-${loan.id}`} loan={loan} />
            )}
            {(received || planned) && <LoanChart rows={rows} today={today} />}
            <Rows
              key={loan.id}
              loan={loan}
              rows={rows}
              nameOf={nameOf}
              onUndo={undo}
              onEdit={(e) => openEntry("payment", e)}
            />
          </div>
        )}
        {deleting && (
          <ConfirmDeleteModal
            title="Delete loan"
            message={`Delete ${deleting.name} with its history, and the deposit it made in the portfolio if there was one? This cannot be undone. A loan that has been paid off can simply stay.`}
            colors={colors}
            onCancel={() => setDeleting(null)}
            onConfirm={async () => {
              const r = await sendWrite(`${LOANS_API}/${deleting.id}`, "DELETE");
              written();
              if (r.status !== "done") throw new Error(r.message);
              setDeleting(null);
            }}
          />
        )}
      </Card>
    </div>
  );
}
