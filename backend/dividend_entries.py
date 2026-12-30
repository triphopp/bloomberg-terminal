"""The dividends a person books: the list, the totals, and to check, save, correct,
delete or suggest one. routers/dividends.py is the HTTP side and holds no rule.

What is money yet, what it is worth and every sum = dividend_core (Rust);
units against the market's dividend = dividend_check; announced dates =
dividend_dates; booking by itself = dividend_auto. Python: SQLite and requests.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel

import account_scope
import dividend_core
import ledger
from db import get_db
from entry_rules import entry_day, given_id, moved_wallet, require_account, same_book, same_request
from portfolio_currency import normalize_currency, report_currency, trade_currency
from sources import market_data
from trade_symbol import trade_yf_symbol

logger = logging.getLogger("api.dividends")


class DividendIn(BaseModel):
    account_id: str
    asset: str
    ex_date: Optional[str] = None
    pay_date: Optional[str] = None
    amount_per_unit: float = 0
    total_received: float = 0
    reinvested_amount: float = 0
    reinvest_asset: str = ""
    reinvest_price: float = 0
    reinvest_units: float = 0
    currency: Optional[str] = None
    # Save even though dividend_check found an error-level problem (the user
    # saw the warning and confirmed).
    force: bool = False
    wallet: Optional[str] = None   # ledger v2: wallet the dividend is paid into
    request_id: Optional[str] = None   # entry_rules.given_id


def _rows(conn, account_id: Optional[str], *, active_only: bool = False) -> list[dict]:
    sql, params = account_scope.where(account_id, "d.account_id")
    if active_only:  # the accounts /summary and /nav-history count
        sql = f"a.is_active = 1 AND {sql}"
    return [dict(r) for r in conn.execute(
        f"{dividend_core.ROWS_SQL} WHERE {sql} ORDER BY d.pay_date DESC", params)]


def listed(account_id: Optional[str], base_currency: Optional[str]) -> list[dict]:
    """The rows, newest first. `day` = when the money arrives, `received` = it has."""
    with get_db() as conn:
        rows = _rows(conn, account_id)
    out = dividend_core.compute(rows, base_currency=base_currency or "THB")["rows"]
    for row, got in zip(rows, out):
        del row["acc_currency"]
        row["day"], row["received"] = got["day"], got["received"]
        if base_currency:
            row["amount_per_unit_base"] = round(got["per_unit_base"], 6)
            row["total_received_base"] = round(got["total_base"], 2)
            row["reinvested_amount_base"] = round(got["reinvested_base"], 2)
    return rows


def totals(account_id: Optional[str], base_currency: str) -> dict:
    """Received and still to come, per account, and per month / quarter / year split by asset."""
    base, today = report_currency(base_currency), datetime.now().date().isoformat()
    with get_db() as conn:
        rows = _rows(conn, account_id, active_only=True)
    out = dividend_core.compute(rows, base_currency=base, today=today)
    return {"base_currency": base, "today": today,
            **{k: out[k] for k in ("total", "accounts", "months", "quarters", "years")}}


def _currency_of(conn, body: DividendIn) -> str:
    """The currency the amounts were TYPED in.

    Two opposite mistakes both happened:
    * a form still carrying the ACCOUNT's currency (USD in Dime) for a Thai
      stock — the asset's own currency must win (test_portfolio_currency);
    * a baht figure deliberately typed for a US stock and labelled THB — the
      old rule (a matching trade always wins) stored it as USD, multiplied it
      by USD/THB again on every report, and silently undid the fix on the next
      edit (2026-07-28, Dime JEPQ/UNH/…).
    So: a currency that differs from the account's is a choice and is kept; one
    equal to the account's is treated as a possibly stale default and yields to
    the asset's currency. dividend_check catches whatever slips through."""
    acc = conn.execute(
        "SELECT currency FROM portfolio_accounts WHERE id = ?", (body.account_id,)
    ).fetchone()
    acc_ccy = normalize_currency(acc["currency"] if acc else None, "THB") or "THB"
    trade = conn.execute(
        """SELECT currency, market, resolved_symbol, symbol FROM trades
           WHERE account_id = ? AND upper(symbol) = upper(?)
           ORDER BY date_entry DESC LIMIT 1""",
        (body.account_id, body.asset),
    ).fetchone()
    asset_ccy = (
        trade_currency({**dict(trade), "acc_currency": acc_ccy}) if trade else None
    )
    explicit = normalize_currency(body.currency)
    if explicit and (explicit != acc_ccy or not asset_ccy):
        return explicit
    return asset_ccy or explicit or acc_ccy


def _checked(body: DividendIn, currency: str, dividend_id: Optional[str] = None) -> dict:
    import dividend_check

    try:
        with get_db() as conn:
            return dividend_check.check(
                conn, account_id=body.account_id, asset=body.asset,
                ex_date=body.ex_date, pay_date=body.pay_date,
                amount_per_unit=float(body.amount_per_unit or 0),
                total_received=float(body.total_received or 0), currency=currency,
                dividend_id=dividend_id,
            )
    except Exception:
        logger.exception("dividend check failed for %s", body.asset)
        return {"issues": [{"level": "warn", "code": "not_checked",
                            "message": "Not checked: the check itself failed. "
                                       "Compare the amounts with the broker's statement."}]}


def _guard(body: DividendIn, currency: str, dividend_id: Optional[str] = None) -> dict:
    """422 on an error-level unit problem unless body.force."""
    import dividend_check

    result = _checked(body, currency, dividend_id)
    if dividend_check.blocking(result) and not body.force:
        raise HTTPException(status_code=422, detail={
            "message": dividend_check.blocking(result)[0]["message"],
            "check": result,
        })
    return result


def check(body: DividendIn) -> dict:
    """Dry check of a dividend entry: per-unit vs the market's dividend for
    that ex-date, total vs units held then. Never writes.

    `market_dividend` = the dividend the entry is about, with its announced pay
    date (dividend_dates.for_entry) — what the form fills its dates from."""
    import dividend_dates

    with get_db() as conn:
        currency = _currency_of(conn, body)
    result = _checked(body, currency)
    try:
        result["market_dividend"] = dividend_dates.for_entry(
            account_id=body.account_id, asset=body.asset, ex_date=body.ex_date)
    except Exception:
        logger.exception("dividend dates failed for %s", body.asset)
        result["market_dividend"] = None
    return result


def _days(body: DividendIn) -> None:
    """Either date may be blank; one that is given is a calendar day."""
    for field in ("ex_date", "pay_date"):
        if getattr(body, field):
            entry_day(getattr(body, field), field)


_FIELDS = ("account_id", "asset", "ex_date", "pay_date", "amount_per_unit", "total_received",
           "reinvested_amount", "reinvest_asset", "reinvest_price", "reinvest_units")


def add(body: DividendIn) -> dict:
    _days(body)
    request_id = given_id(body.request_id)
    div_id = request_id or str(uuid.uuid4())
    sent = {k: getattr(body, k) for k in _FIELDS}

    def replayed(conn) -> Optional[dict]:
        row = conn.execute("SELECT * FROM dividends WHERE id = ?", (div_id,)).fetchone()
        if row is None:
            return None
        same_request(row, {**sent, "currency": currency})
        return {"ok": True, "id": div_id, "currency": currency, "check": {"issues": []}, "replayed": True}

    with get_db() as conn:
        require_account(conn, body.account_id)
        currency = _currency_of(conn, body)
        # Before the check: it would call the row already booked a duplicate.
        if request_id and (done := replayed(conn)):
            return done
    check = _guard(body, currency)
    with get_db() as conn:
        wallet = ledger.entry_wallet(conn, body.account_id, currency or "THB", body.asset, body.wallet)
        new = conn.execute("""
            INSERT INTO dividends (id, account_id, asset, ex_date, pay_date,
                amount_per_unit, total_received, reinvested_amount,
                reinvest_asset, reinvest_price, reinvest_units, currency, wallet)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, (div_id, *sent.values(), currency, wallet)).rowcount
        if not new:
            return replayed(conn)
    return {"ok": True, "id": div_id, "currency": currency, "check": check, "replayed": False}


def update(div_id: str, body: DividendIn) -> dict:
    _days(body)
    with get_db() as conn:
        row = conn.execute("SELECT account_id, currency, wallet FROM dividends WHERE id = ?",
                           (div_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Dividend entry not found")
        require_account(conn, body.account_id)
        same_book(conn, row["account_id"], body.account_id)
        currency = _currency_of(conn, body)
    check = _guard(body, currency, div_id)
    with get_db() as conn:
        wallet = moved_wallet(conn, row, body.account_id, currency or "THB", body.asset, body.wallet)
        cur = conn.execute("""
            UPDATE dividends SET account_id=?, asset=?, ex_date=?, pay_date=?,
                amount_per_unit=?, total_received=?, reinvested_amount=?,
                reinvest_asset=?, reinvest_price=?, reinvest_units=?, currency=?, wallet=?
            WHERE id = ?
        """, (body.account_id, body.asset, body.ex_date, body.pay_date,
              body.amount_per_unit, body.total_received, body.reinvested_amount,
              body.reinvest_asset, body.reinvest_price, body.reinvest_units,
              currency, wallet, div_id))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Dividend entry not found")
    return {"ok": True, "currency": currency, "check": check}


def delete(div_id: str) -> dict:
    with get_db() as conn:
        cur = conn.execute("DELETE FROM dividends WHERE id = ?", (div_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Dividend entry not found")
    return {"ok": True}


def suggestions(account_id: Optional[str]) -> dict:
    """Fetch dividend data from yfinance for open positions, from the date each
    position was entered onward — never dividends predating the purchase.

    Returns one suggestion per symbol with: asset, amount_per_unit, ex_date, pay_date.
    Skips ex-dates already recorded in the dividends table (no duplicate suggestions).
    """
    where = ["win_loss = 'P'"]
    params = []
    _scope_sql, _scope_params = account_scope.where(account_id, "account_id")
    where.append(_scope_sql)
    params.extend(_scope_params)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT symbol, account_id, MIN(date_entry) date_entry, "
            "MAX(resolved_symbol) resolved_symbol, MAX(market) market, "
            "MAX(currency) currency FROM trades t "
            f"WHERE {' AND '.join(where)} GROUP BY symbol, account_id ORDER BY symbol",
            params,
        ).fetchall()

        # Booked rows per (account, asset). A dividend typed with the record or
        # announcement date as its XD (a day or two off Yahoo's) is still the
        # same dividend — matched the way dividend_auto matches, not by exact date.
        existing: dict[tuple[str, str], list[dict]] = {}
        for r in conn.execute("SELECT account_id, asset, ex_date, pay_date, id FROM dividends").fetchall():
            existing.setdefault((r["account_id"], str(r["asset"] or "").upper()), []).append(dict(r))
    from dividend_auto import _already_booked

    if not rows:
        return {"suggestions": []}

    found = []
    for r in rows:
        symbol = r["symbol"]
        acct = r["account_id"]
        held_since = r["date_entry"]
        try:
            yf_sym = trade_yf_symbol(dict(r))
            if not yf_sym:
                continue
            # Typed dividend access via market_data contract
            div_records = market_data.get_dividends(yf_sym)
            if not div_records:
                continue
            # Only dividends paid while the position was actually held
            eligible = [d for d in div_records if d.ex_date >= held_since]
            booked = existing.get((acct, str(symbol).upper()), [])
            eligible = [d for d in eligible if not _already_booked(booked, d.ex_date)]
            if not eligible:
                continue
            for d in sorted(eligible, key=lambda d: d.ex_date):
                if d.amount > 0:
                    found.append({
                        "asset": symbol,
                        "account_id": acct,
                        "amount_per_unit": round(d.amount, 6),
                        "ex_date": d.ex_date,
                        "pay_date": "",  # the form asks /dividends/check for the announced one
                        "currency": trade_currency(dict(r)),
                        "source": "yfinance",
                    })
        except Exception as exc:
            logger.warning("dividend suggestion skipped: %s", exc)
            continue

    return {"suggestions": found}
