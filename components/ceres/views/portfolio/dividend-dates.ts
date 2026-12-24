// What PORT → CASH → + Dividend fills in by itself: the XD date, the pay date and the
// amount per share of the dividend the market paid (backend/dividend_dates.py).

/** `market_dividend` of POST /api/v2/portfolio/dividends/check. */
export interface MarketDividend {
  ex_date: string;
  /** null = nobody has announced it; never the XD date in its place. */
  pay_date: string | null;
  pay_source: string | null;
  /** In the currency the stock trades in. */
  amount_per_unit: number;
}

/** Fields the user has set by hand — never filled over. */
export interface Typed {
  ex_date: boolean;
  pay_date: boolean;
  per: boolean;
}

interface Dates {
  ex_date: string;
  pay_date: string;
  amount_per_unit: number;
}

/** What to change in the form for this answer, or null when nothing does. */
export function fillFromMarket(
  form: Dates,
  typed: Typed,
  check: {
    instrument_currency: string | null;
    entered_currency: string;
    market_dividend?: MarketDividend | null;
  }
): Partial<Dates> | null {
  const market = check.market_dividend;
  const next: Partial<Dates> = {};
  if (market && !form.ex_date && !typed.ex_date) next.ex_date = market.ex_date;
  // Follows the XD date, so a pay date of another dividend is not left behind.
  const pay = market?.pay_date ?? "";
  if (!typed.pay_date && form.pay_date !== pay) next.pay_date = pay;
  // Dime shows baht for a US stock: a dollar figure must not stand beside "THB".
  if (market && !typed.per) {
    const per = check.entered_currency === check.instrument_currency ? market.amount_per_unit : 0;
    if (form.amount_per_unit !== per) next.amount_per_unit = per;
  }
  return Object.keys(next).length > 0 ? next : null;
}

export function clearOffered(typed: Typed): Partial<Dates> {
  return {
    ...(!typed.ex_date && { ex_date: "" }),
    ...(!typed.pay_date && { pay_date: "" }),
    ...(!typed.per && { amount_per_unit: 0 }),
  };
}
