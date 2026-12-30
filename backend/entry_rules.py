"""What every form that books into the portfolio is held to, whatever it books:
the account exists, a day is a day, an entry pressed twice is one entry, an edit
never leaves its book, and an edited row keeps its wallet.

Python: checks on a request and one-row reads. Refusals are HTTP errors because
only routes call these.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import HTTPException

import account_scope
import ledger


def require_account(conn, account_id: str) -> None:
    if not conn.execute(
        "SELECT 1 FROM portfolio_accounts WHERE id = ?", (account_id,)
    ).fetchone():
        raise HTTPException(status_code=404, detail=f"Account not found: {account_id!r}")


# The Next.js proxy gives up on a slow answer while the write may still commit
# here, and the form then shows an error over a row that exists: pressing SAVE
# again booked it twice (2026-12-18). So the form names its entry once, when it
# opens, and sends that name with every press; the name is the row's id. No
# column, no table — a peer on older code sees an ordinary row.

def given_id(value: Optional[str]) -> Optional[str]:
    """The id a form gave its entry, as a row id; None when it gave none."""
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(status_code=422, detail="request_id must be a UUID")


def same_request(stored, sent: dict) -> None:
    """The row already booked under this id says what was sent — or 409: the
    first press was saved, and other numbers must not be dropped in silence."""
    def plain(v):
        return float(v) if isinstance(v, (int, float)) else (v or "")
    if any(plain(stored[k]) != plain(v) for k, v in sent.items()):
        raise HTTPException(status_code=409, detail={
            "code": "request_id_used",
            "message": "Already saved with the earlier figures. Close this form and edit the entry in the list."})


def entry_day(value: Optional[str], field: str = "date") -> str:
    """`value` when it is a calendar day written YYYY-MM-DD, else 422. Every
    total by date compares these as text, so "18/12/2026" sorts as year 18."""
    text = value or ""
    try:
        ok = datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d") == text
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(status_code=422, detail=f"{field} must be a date written YYYY-MM-DD, got {text!r}")
    return text


def same_book(conn, old_account: str, new_account: str) -> None:
    """An edit never moves a row between the personal book and a fund's.
    (book_guard reads the request only: it cannot see where the row was.)"""
    funds = account_scope.fund_account_ids(conn)
    if funds.get(old_account) != funds.get(new_account):
        raise HTTPException(status_code=409, detail={
            "code": "cross_book",
            "message": "A fund's entry and a personal one are never moved into each other."})


def moved_wallet(conn, row, account_id: str, currency: str, symbol: Optional[str],
                  given: Optional[str]) -> Optional[str]:
    """The wallet of an edited row: the one it has, unless another was typed or
    the row now settles in another account or currency."""
    moved = row["account_id"] != account_id or (row["currency"] or "THB").upper() != currency.upper()
    if not given and not moved:
        return row["wallet"]
    return ledger.entry_wallet(conn, account_id, currency, symbol, given)
