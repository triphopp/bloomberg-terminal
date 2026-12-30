"use client";
import { Fragment, useState } from "react";
import { dayText } from "../../cash-days";
import { sendWrite } from "../../cash-write";
import {
  type Instalment,
  byYear,
  describeInstalment,
  instalments,
  isLate,
  nearYears,
  oldestShort,
  tally,
} from "../../loan-instalments";
import type { Loan } from "../../loan-view";
import { type Reserve, sellFirst } from "../../reserve-view";
import { Day } from "./Day";
import { LOANS_API } from "./LoanForm";
import { inDays } from "./SubscriptionForm";
import { money } from "./form";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// Told apart by shape first, colour second.
const MARK: Record<Instalment["status"], readonly [string, string]> = {
  paid: ["✓", "text-bb-up-soft"],
  late: ["✓", "text-bb-warn"],
  part: ["◐", "text-bb-warn"],
  missed: ["✕", "font-bold text-bb-down-soft"],
  next: ["○", "font-bold text-bb-accent"],
  to_come: ["·", "text-bb-text-sec"],
};

function Mark({ r }: { r: Instalment }) {
  const [sign, tone] = MARK[r.status];
  return (
    <span className={tone}>
      {sign}
      {r.status === "late" && <sub className="ml-px text-[8px]">+{r.days_late}</sub>}
    </span>
  );
}

/** Shares to sell before the reserve can pay this much, in words. */
export function SellFirst({ jar, amount }: { jar: Reserve | undefined; amount: number }) {
  const parts = jar && amount > 0 ? sellFirst(jar, amount) : null;
  if (!parts) return null;
  return (
    <p className="mt-1 text-[11px] text-bb-warn">
      The reserve holds {money(jar?.in_cash ?? 0)} in cash: sell{" "}
      {parts.map((p) => `${money(p.amount)} of ${p.name}`).join(" and ")} for this payment.
    </p>
  );
}

/** The one to pay now, with the buttons that record it. */
function ToPay({
  loan,
  row,
  more,
  reserve,
  jar,
  nameOf,
  onPaid,
  onOther,
}: {
  loan: Loan;
  row: Instalment;
  /** Later ones that are short too. */
  more: number;
  /** Held for the instalments (PORT → CASH → Reserve). */
  reserve: number;
  jar: Reserve | undefined;
  nameOf: (id: string) => string;
  onPaid: (entryId: string) => void;
  onOther: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fromReserve, setFromReserve] = useState(true);
  const late = isLate(row);
  const pay = async (on: "TODAY" | "DUE_DAY") => {
    setBusy(true);
    setError(null);
    const r = await sendWrite(`${LOANS_API}/${loan.id}/paid`, "POST", {
      due: row.date,
      on,
      use_reserve: fromReserve && reserve > 0,
    });
    setBusy(false);
    if (r.status === "done") onPaid(String(r.body.id));
    else setError(r.message);
  };
  const press = "font-bold text-bb-accent disabled:text-bb-text-dim";
  return (
    <div role={late ? "alert" : undefined}>
      <div className="flex flex-wrap items-baseline gap-x-5 gap-y-2 text-[11px]">
        <span className={late ? "font-bold text-bb-down-soft" : "text-bb-text"}>
          {row.paid > 0
            ? `${money(row.left)} of ${money(row.amount)} still to pay`
            : `${money(row.amount)} to pay`}{" "}
          for <Day value={row.date} />
          {late
            ? `, ${row.days_late} ${row.days_late === 1 ? "day" : "days"} late`
            : ` · ${inDays(loan.days_left ?? 0)}`}
          {more > 0 && ` · ${more} more after it`}
        </span>
        <button type="button" disabled={busy} className={press} onClick={() => pay("TODAY")}>
          {busy ? "Saving…" : late ? "Paid today" : "Paid"}
        </button>
        {late && (
          <button type="button" disabled={busy} className={press} onClick={() => pay("DUE_DAY")}>
            Paid on its day
          </button>
        )}
        <button type="button" className="text-bb-text-sec" onClick={onOther}>
          Another amount or day
        </button>
        <span className="text-bb-text-sec">
          {loan.pays_from ? `Out of ${nameOf(loan.pays_from)}` : "From my own pocket"}
        </span>
        {reserve > 0 && (
          <button
            type="button"
            aria-pressed={fromReserve}
            disabled={busy}
            className={fromReserve ? "font-bold text-bb-accent" : "text-bb-text-sec"}
            onClick={() => setFromReserve((v) => !v)}
          >
            {fromReserve ? "✓ " : ""}
            {reserve < row.left
              ? `${money(reserve)} of it from the reserve`
              : `From the reserve, which holds ${money(reserve)}`}
          </button>
        )}
      </div>
      {fromReserve && <SellFirst jar={jar} amount={Math.min(reserve, row.left)} />}
      {error && <div className="mt-1 text-[11px] text-bb-down-soft">{error}</div>}
    </div>
  );
}

/** Every instalment by year and month: paid, late, short or still to come. */
function Grid({ rows, today }: { rows: readonly Instalment[]; today: string }) {
  const [all, setAll] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const years = byYear(rows);
  const near = nearYears(years, today);
  const shown = rows.find((r) => r.date === picked);
  return (
    <div>
      <div className="mb-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-bb-text-sec">
        <span className="font-bold text-bb-text">Instalments</span>
        {tally(rows).map(([status, text]) => (
          <span key={status}>
            <span className={MARK[status][1]}>{MARK[status][0]}</span> {text}
          </span>
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full max-w-[720px] table-fixed text-center font-mono text-[12px]">
          <thead>
            <tr className="text-[10px] text-bb-text-sec">
              <th className="w-10 font-normal" aria-label="Year" />
              {MONTHS.map((m) => (
                <th key={m} className="font-normal">
                  {m}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(all ? years : near).map((y) => (
              <tr key={y.year} className="border-t border-bb-border">
                <th className="text-left text-[10px] font-normal text-bb-text-sec">{y.year}</th>
                {y.months.map((cell, i) => (
                  <td key={MONTHS[i]} className="p-0">
                    {cell.map((r) => (
                      <button
                        type="button"
                        key={r.date}
                        aria-pressed={picked === r.date}
                        aria-label={describeInstalment(r, money)}
                        title={describeInstalment(r, money)}
                        onClick={() => setPicked((p) => (p === r.date ? null : r.date))}
                        className={`w-full py-1 ${picked === r.date ? "bg-bb-hover" : ""}`}
                      >
                        <Mark r={r} />
                      </button>
                    ))}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-1 flex flex-wrap gap-x-5 text-[11px] text-bb-text-sec">
        {years.length > near.length && (
          <button
            type="button"
            aria-expanded={all}
            onClick={() => setAll((v) => !v)}
            className="font-bold text-bb-accent"
          >
            {all ? "Show fewer years" : `Show all ${years.length} years`}
          </button>
        )}
        <span aria-live="polite">
          {shown ? describeInstalment(shown, money) : "Press a month to read it"}
        </span>
      </div>
    </div>
  );
}

/** Nothing for a loan without instalments. */
export function LoanInstalments({
  loan,
  today,
  reserve,
  jar,
  nameOf,
  savedId,
  onPaid,
  onOther,
  onUndo,
  onCheck,
}: {
  loan: Loan;
  today: string;
  reserve: number;
  jar: Reserve | undefined;
  nameOf: (id: string) => string;
  /** The entry saved last, while it can still be taken back from here. */
  savedId: string | null;
  onPaid: (entryId: string) => void;
  onOther: () => void;
  onUndo: (entryId: string) => void;
  onCheck: () => void;
}) {
  const rows = instalments(loan);
  const running = loan.status === "open" || loan.status === "overdue";
  const next = running ? oldestShort(rows) : null;
  const saved = loan.entries.find((e) => e.id === savedId && !e.reversed);
  return (
    <Fragment>
      {saved && (
        <div aria-live="polite" className="flex flex-wrap gap-x-5 text-[11px] text-bb-text">
          <span>
            <span className="text-bb-up-soft">✓</span> {saved.replaces ? "Corrected" : "Saved"}:{" "}
            {money(saved.amount)} on {dayText(saved.date)}
            {saved.from_reserve > 0 &&
              (saved.from_reserve < saved.amount
                ? `, ${money(saved.from_reserve)} of it from the reserve`
                : ", from the reserve")}
          </span>
          {/* Undoing a correction would leave neither figure: Edit the entry again instead. */}
          {!saved.replaces && (
            <button
              type="button"
              className="font-bold text-bb-accent"
              onClick={() => onUndo(saved.id)}
            >
              Undo
            </button>
          )}
        </div>
      )}
      {next && (
        <ToPay
          key={next.date}
          loan={loan}
          row={next}
          more={rows.filter((r) => isLate(r) && r.date > next.date).length}
          reserve={reserve}
          jar={jar}
          nameOf={nameOf}
          onPaid={onPaid}
          onOther={onOther}
        />
      )}
      {running && !next && loan.next_date && loan.method !== "FLEXIBLE" && (
        <p className="text-[11px] text-bb-text-sec">
          Nothing to pay until <Day value={loan.next_date} />
        </p>
      )}
      {loan.check_due && (
        <p className="text-[11px] text-bb-text-sec">
          {loan.checked_on
            ? `The lender's balance was last entered on ${dayText(loan.checked_on)}. `
            : "The lender's balance has never been entered. "}
          <button type="button" className="font-bold text-bb-accent" onClick={onCheck}>
            Compare it with theirs
          </button>
        </p>
      )}
      {rows.length > 1 && <Grid rows={rows} today={today} />}
    </Fragment>
  );
}
