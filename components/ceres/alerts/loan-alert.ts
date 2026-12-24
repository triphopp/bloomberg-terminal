/**
 * LOAN notice presentation — shared by the ticker chip, the toast and the alert list.
 *
 * The events arrive through the ordinary alert feed with rule_id "loan:<KIND>"
 * (backend/loan_alerts.py). The snapshot is the fact; "in 3 days" is worded from its
 * date when it is read. They lead to PORT → CASH, at the loan, where a payment is recorded.
 */

import type { AlertEvent } from "../hooks/useAlertRules";
import { alertWhen, todayIso } from "./calendar-alert.ts";

type Snap = Record<string, unknown>;

const str = (v: unknown): string => (typeof v === "string" ? v : "");

export function isLoanEvent(e: Pick<AlertEvent, "ruleId">): boolean {
  return e.ruleId.startsWith("loan:");
}

/** Something is already wrong — not a date coming up. */
export function isLoanTrouble(e: Pick<AlertEvent, "ruleId">): boolean {
  return e.ruleId === "loan:OVERDUE" || e.ruleId === "loan:CASH_SHORT";
}

export function loanIdOf(e: Pick<AlertEvent, "snapshot">): string {
  return str((e.snapshot as Snap).loan_id);
}

/** Which loan, and what about it. */
export function loanHeadline(e: Pick<AlertEvent, "ruleId" | "snapshot">): string {
  return str((e.snapshot as Snap).title) || e.ruleId.slice(5).replace(/_/g, " ");
}

/** "in 3 days" / "5 days ago"; empty for what is about a month, not a day. */
export function loanWhen(e: Pick<AlertEvent, "snapshot">, today: string = todayIso()): string {
  const day = str((e.snapshot as Snap).date);
  return day ? alertWhen(day, today) : "";
}

/** The line under the headline in the alert list and the toast. */
export function describeLoan(e: Pick<AlertEvent, "snapshot">, today: string = todayIso()): string {
  const s = e.snapshot as Snap;
  return [loanWhen(e, today), str(s.date), str(s.detail)].filter(Boolean).join(" · ");
}
