// What of the book is the user's own once the loans in it are taken off. How much of
// a loan is in the portfolio, what is owed on it and what it has cost come from the
// server (`totals.invested`, bt_core::loan); here they are set against figures of the
// page, which move with the live price. NAV itself is never changed by a loan.
// A margin balance is not here: it is negative cash and already inside NAV.

import type { components } from "@/lib/api-types.gen";

export type Borrowed = components["schemas"]["LoanInvested"];

/** The same amounts in the currency on screen. */
export function inCurrency(b: Borrowed, convert: (thb: number) => number): Borrowed {
  return {
    principal: convert(b.principal),
    owed: convert(b.owed),
    cost: convert(b.cost),
    rate: b.rate,
  };
}

export interface NetEquity {
  /** NAV less what is still owed. */
  equity: number;
  /** NAV ÷ equity: a move of 1% of NAV is this many % of the user's own money.
   *  Null when the debt is as large as the book: there is no own money to divide by. */
  times: number | null;
}

export function netEquity(nav: number, owed: number): NetEquity {
  const equity = nav - owed;
  return { equity, times: equity > 0 ? nav / equity : null };
}

export interface OwnReturn {
  /** Deposits less the principal still owed. */
  capital: number;
  /** Return after what investing has cost, the loans' interest and fees included. */
  after: number;
  /** `after` ÷ `capital`, percent; null when the book holds none of the user's own capital. */
  pct: number | null;
}

export function ownReturn(p: {
  invested: number;
  totalReturn: number;
  costs: number;
  borrowed: Borrowed;
}): OwnReturn {
  const capital = p.invested - p.borrowed.principal;
  const after = p.totalReturn - p.costs - p.borrowed.cost;
  return { capital, after, pct: capital > 0 ? (after / capital) * 100 : null };
}
