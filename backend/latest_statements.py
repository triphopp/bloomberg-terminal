"""The newest figures of a company, out of the several statement tables Yahoo sends.

The annual statements alone are up to a year old. NVDA on 2026-12-29: the year to January 2026
had revenue of 215.9B, debt of 11.0B; the twelve months to October had 361.8B and 38.7B, and a
valuation or an interest-rate test on the first pair is about another company. So:

* flows (income, cash flow) = Yahoo's trailing-twelve-months column when it is newer than the last
  annual one; a row it leaves out is the sum of the last four quarters, else the annual figure;
* stocks (debt, cash, equity) = the newest quarter that carries them.

Python: a choice between tables a vendor library hands over, no model (CLAUDE.md, "Rust first").
"""
from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd

logger = logging.getLogger("latest_statements")

# The quarterly tables run behind the quote page by weeks after a report; past this gap the
# quote page's own debt and cash (its "most recent quarter") are the newer ones.
_QUARTER_BEHIND_DAYS = 45


def frame(ticker: Any, *attrs: str) -> Any:
    """The first of these statement tables that has rows, newest period first."""
    for attr in attrs:
        try:
            value = getattr(ticker, attr, None)
            if value is not None and not value.empty:
                return value.sort_index(axis=1, ascending=False)
        except Exception as exc:
            logger.warning("statement %s: %s", attr, exc)
    return None


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if pd.notna(number) else None


def period_of(table: Any, col: int = 0) -> str | None:
    if table is None or col >= len(table.columns):
        return None
    return pd.Timestamp(table.columns[col]).date().isoformat()


def value_of(table: Any, names: tuple[str, ...], col: int = 0) -> tuple[float | None, str | None, str | None]:
    """(value, row name, period end) of the first of these rows that has a number."""
    if table is None or col >= len(table.columns):
        return None, None, None
    for name in names:
        if name in table.index:
            value = _number(table.loc[name].iloc[col])
            if value is not None:
                return value, name, period_of(table, col)
    return None, None, None


def four_quarters(table: Any, names: tuple[str, ...]) -> tuple[float | None, str | None, str | None]:
    """The last four quarters added up, or nothing: four in a row, none of them missing."""
    if table is None or len(table.columns) < 4:
        return None, None, None
    ends = [pd.Timestamp(c) for c in table.columns[:4]]
    if not 250 <= (ends[0] - ends[3]).days <= 300:
        return None, None, None
    for name in names:
        if name in table.index:
            values = [_number(v) for v in table.loc[name].iloc[:4]]
            if all(v is not None for v in values):
                return sum(values), name, period_of(table)
    return None, None, None


class Flows:
    """Income statement and cash flow over the latest twelve months there are."""

    def __init__(self, ticker: Any) -> None:
        self.annual = {
            "income": frame(ticker, "income_stmt", "financials"),
            "cashflow": frame(ticker, "cashflow", "cash_flow"),
        }
        self.ticker = ticker
        trailing = {"income": frame(ticker, "ttm_income_stmt"), "cashflow": frame(ticker, "ttm_cashflow")}
        ends = {period_of(t) for t in trailing.values()}
        year = max((period_of(t) or "" for t in self.annual.values()), default="")
        # Both statements over the same twelve months, or neither: EBIT of one year less the
        # investment of another is no cash flow.
        newer = len(ends) == 1 and None not in ends and max(ends) > year
        self.trailing = trailing if newer else {"income": None, "cashflow": None}
        self._quarterly: dict[str, Any] = {}

    @property
    def is_trailing(self) -> bool:
        return self.trailing["income"] is not None

    def value(self, statement: str, names: tuple[str, ...]) -> tuple[float | None, str | None, str | None, str]:
        """(value, row name, period end, "TTM" | "4Q" | "FY")."""
        if self.is_trailing:
            found = value_of(self.trailing[statement], names)
            if found[0] is not None:
                return *found, "TTM"
            if statement not in self._quarterly:
                attr = "quarterly_income_stmt" if statement == "income" else "quarterly_cashflow"
                self._quarterly[statement] = frame(self.ticker, attr)
            found = four_quarters(self._quarterly[statement], names)
            if found[0] is not None:
                return *found, "4Q"
        return *value_of(self.annual[statement], names), "FY"


def newest_balance(ticker: Any, must: tuple[str, ...] = ("Total Debt",)) -> Any:
    """The balance sheet of the newest quarter that carries ``must``, as a table whose first
    column is that quarter; the annual one when there is none newer."""
    annual = frame(ticker, "balance_sheet")
    quarterly = frame(ticker, "quarterly_balance_sheet")
    if quarterly is None:
        return annual
    for col in range(len(quarterly.columns)):
        if annual is not None and (period_of(quarterly, col) or "") <= (period_of(annual) or ""):
            break
        if all(value_of(quarterly, (row,), col)[0] is not None for row in must):
            return quarterly.iloc[:, col:]
    return annual if annual is not None else quarterly


def quoted_totals(info: dict[str, Any], sheet_end: str | None) -> dict[str, Any] | None:
    """Debt and cash of the quote page when its quarter is a newer one than the sheet's.

    Not for a bank: the page counts deposits' cash and overnight funding there (JPM 1,336B of
    debt against 531B on its balance sheet).
    """
    stamp = _number(info.get("mostRecentQuarter"))
    debt, cash = _number(info.get("totalDebt")), _number(info.get("totalCash"))
    if stamp is None or debt is None or cash is None or info.get("sector") == "Financial Services":
        return None
    end = datetime.fromtimestamp(stamp, UTC).date()
    if sheet_end and (end - date.fromisoformat(sheet_end)).days <= _QUARTER_BEHIND_DAYS:
        return None
    return {"debt": debt, "cash": cash, "end": end.isoformat()}
