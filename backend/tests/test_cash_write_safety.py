"""
A CASH write lands once, in an account that exists, on a real day.

2026-12-18: the proxy gives up after a few seconds while the backend may still
commit, so a second press of SAVE booked the same deposit twice; a transfer
could name an account that does not exist (the money left one account and
reached none) or carry `18/12/2026` as its date; and a row moved to another
account kept the first account's wallet.
"""
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from routers import cash, dividends
from tests.test_cash_flows import pv2  # noqa: F401 — the fixture

RID = "0f0e0d0c-0b0a-4908-8706-050403020100"
DAY = "2026-12-18"


@pytest.fixture()
def book(pv2, monkeypatch):  # noqa: F811
    """Accounts `acc` (LEGACY), `a` (SHADOW, THB wallet MAIN), `b` (SHADOW,
    THB wallet BANK), and `fa` of a fund."""
    mod, db = pv2
    db.init_fund_schema()
    import dividend_check
    monkeypatch.setattr(dividend_check, "check", lambda *a, **k: {"issues": []})
    with db.get_db() as conn:
        for acc, wallet in (("a", "MAIN"), ("b", "BANK")):
            conn.execute("INSERT INTO portfolio_accounts (id, name, currency, ledger_mode) "
                         "VALUES (?,?,'THB','SHADOW')", (acc, acc))
            conn.execute("INSERT INTO ledger_wallets (account_id, wallet, currency, is_default) "
                         "VALUES (?,?,'THB',1)", (acc, wallet))
    return mod, db


def _rows(db, table="cash_ledger"):
    with db.get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]


def _refused(call, status):
    with pytest.raises(HTTPException) as e:
        call()
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def _deposit(mod, **kw):
    return cash.CashIn(**{"account_id": "a", "date": DAY, "flow_type": "DEPOSIT", "amount": 500, **kw})


def _transfer(mod, **kw):
    return cash.CashTransferIn(**{"from_account_id": "a", "to_account_id": "b", "date": DAY,
                                 "amount": 100, **kw})


def _dividend(mod, **kw):
    return dividends.DividendIn(**{"account_id": "a", "asset": "SCB", "ex_date": "2026-12-01",
                             "pay_date": DAY, "amount_per_unit": 2, "total_received": 200,
                             "currency": "THB", **kw})


# ── the same form sent twice ─────────────────────────────────────────────────

def test_a_deposit_sent_again_is_the_same_row(book):
    mod, db = book
    first = cash.add_cash(_deposit(mod, request_id=RID))
    again = cash.add_cash(_deposit(mod, request_id=RID))
    assert first["id"] == again["id"] == RID
    assert again["replayed"] is True and not first.get("replayed")
    assert (again["entry_type"], again["investment"]) == ("DEPOSIT", 500)
    assert len(_rows(db)) == 1


def test_a_transfer_sent_again_is_the_same_pair(book):
    mod, db = book
    first = cash.transfer_cash(_transfer(mod, request_id=RID))
    again = cash.transfer_cash(_transfer(mod, request_id=RID))
    assert first["linked_id"] == again["linked_id"] == RID and first["ids"] == again["ids"]
    assert again["replayed"] is True
    rows = _rows(db)
    assert [(r["account_id"], r["investment"]) for r in rows] == [("a", -100), ("b", 100)]


def test_a_dividend_sent_again_is_the_same_row(book):
    mod, db = book
    first = dividends.add_dividend(_dividend(mod, request_id=RID))
    again = dividends.add_dividend(_dividend(mod, request_id=RID))
    assert first["id"] == again["id"] == RID and again["replayed"] is True
    assert len(_rows(db, "dividends")) == 1


def test_a_dividend_sent_again_is_not_stopped_by_the_unit_check(book, monkeypatch):
    """The check would call the row already booked a duplicate of itself."""
    mod, _ = book
    dividends.add_dividend(_dividend(mod, request_id=RID))
    import dividend_check
    monkeypatch.setattr(dividend_check, "check", lambda *a, **k: {
        "issues": [{"level": "error", "code": "X", "message": "no"}]})
    assert dividends.add_dividend(_dividend(mod, request_id=RID))["replayed"] is True


@pytest.mark.parametrize("change", [
    {"amount": 501}, {"date": "2026-12-17"}, {"account_id": "b"}, {"flow_type": "WITHDRAW"}, {"note": "x"},
])
def test_other_numbers_under_a_used_id_are_refused_not_dropped(book, change):
    mod, db = book
    cash.add_cash(_deposit(mod, request_id=RID))
    detail = _refused(lambda: cash.add_cash(_deposit(mod, request_id=RID, **change)), 409)
    assert detail["code"] == "request_id_used"
    assert len(_rows(db)) == 1 and _rows(db)[0]["investment"] == 500


def test_other_numbers_under_a_used_id_transfer_and_dividend(book):
    mod, db = book
    cash.transfer_cash(_transfer(mod, request_id=RID))
    for change in ({"amount": 1}, {"date": "2026-12-17"}, {"to_account_id": "acc"}, {"note": "x"}):
        _refused(lambda c=change: cash.transfer_cash(_transfer(mod, request_id=RID, **c)), 409)
    dividends.add_dividend(_dividend(mod, request_id=RID))
    for change in ({"total_received": 1}, {"pay_date": "2026-12-17"}, {"asset": "KTB"}, {"reinvested_amount": 5}):
        _refused(lambda c=change: dividends.add_dividend(_dividend(mod, request_id=RID, **c)), 409)
    assert len(_rows(db)) == 2 and len(_rows(db, "dividends")) == 1


def test_without_an_id_two_equal_deposits_are_two_rows(book):
    """Two real deposits of one amount on one day exist: only the id says "same"."""
    mod, db = book
    cash.add_cash(_deposit(mod)); cash.add_cash(_deposit(mod))
    cash.add_cash(_deposit(mod, request_id=str(uuid.uuid4())))
    assert len(_rows(db)) == 3


@pytest.mark.parametrize("rid", ["abc", "auto-div-1", "'; --"])
def test_an_id_that_is_not_a_uuid_is_refused(book, rid):
    mod, db = book
    _refused(lambda: cash.add_cash(_deposit(mod, request_id=rid)), 422)
    assert _rows(db) == []


def test_two_at_the_same_moment_book_one(book):
    mod, db = book
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _: cash.add_cash(_deposit(mod, request_id=RID)), range(6)))
        pairs = list(pool.map(lambda _: cash.transfer_cash(_transfer(mod, request_id=RID)), range(6)))
    assert {g["id"] for g in got} == {RID} and sum(not g.get("replayed") for g in got) == 1
    assert sum(not p.get("replayed") for p in pairs) == 1
    assert len(_rows(db)) == 3


# ── accounts and dates ───────────────────────────────────────────────────────

@pytest.mark.parametrize("leg", ["from_account_id", "to_account_id"])
def test_a_transfer_needs_both_accounts(book, leg):
    mod, db = book
    detail = _refused(lambda: cash.transfer_cash(_transfer(mod, **{leg: "ghost"})), 404)
    assert "ghost" in detail
    assert _rows(db) == []


@pytest.mark.parametrize("bad", ["", "18/12/2026", "2026-13-01", "2026-12-18T00:00", "20261218", "2569"])
def test_a_date_that_is_not_a_day_is_refused(book, bad):
    mod, db = book
    _refused(lambda: cash.add_cash(_deposit(mod, date=bad)), 422)
    _refused(lambda: cash.transfer_cash(_transfer(mod, date=bad)), 422)
    if bad:
        _refused(lambda: dividends.add_dividend(_dividend(mod, pay_date=bad)), 422)
        _refused(lambda: dividends.add_dividend(_dividend(mod, ex_date=bad)), 422)
    if bad and "T" not in bad:      # reconcile has always read the day off a timestamp
        _refused(lambda: cash.reconcile_cash(cash.CashReconcileIn(
            account_id="a", actual_balance=5, date=bad)), 422)
    row = cash.add_cash(_deposit(mod))
    _refused(lambda: cash.update_cash(row["id"], _deposit(mod, date=bad)), 422)
    assert [r["date"] for r in _rows(db)] == [DAY]


def test_a_dividend_may_still_leave_one_date_blank(book):
    mod, db = book
    dividends.add_dividend(_dividend(mod, ex_date=""))
    dividends.add_dividend(_dividend(mod, pay_date=None))
    assert len(_rows(db, "dividends")) == 2


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_an_amount_must_be_a_number(book, bad):
    mod, db = book
    _refused(lambda: cash.add_cash(_deposit(mod, amount=bad)), 400)
    _refused(lambda: cash.transfer_cash(_transfer(mod, amount=bad)), 400)
    _refused(lambda: cash.reconcile_cash(cash.CashReconcileIn(account_id="a", actual_balance=bad)), 400)
    assert _rows(db) == []


# ── editing ──────────────────────────────────────────────────────────────────

def test_a_row_moved_to_another_account_takes_that_accounts_wallet(book):
    mod, db = book
    r = cash.add_cash(_deposit(mod))
    assert _rows(db)[0]["wallet"] == "MAIN"
    cash.update_cash(r["id"], _deposit(mod, account_id="b"))
    assert _rows(db)[0]["wallet"] == "BANK"
    cash.update_cash(r["id"], _deposit(mod, account_id="acc"))     # LEGACY keeps none
    assert _rows(db)[0]["wallet"] is None


def test_an_edit_in_place_keeps_the_wallet_and_the_rate(book):
    mod, db = book
    with db.get_db() as conn:
        conn.execute("INSERT INTO ledger_wallets (account_id, wallet, currency, is_default) "
                     "VALUES ('a','SIDE','THB',0)")
    r = cash.add_cash(_deposit(mod, wallet="SIDE", exchange_rate=35.5))
    cash.update_cash(r["id"], _deposit(mod, amount=700))
    row = _rows(db)[0]
    assert (row["wallet"], row["exchange_rate"], row["investment"]) == ("SIDE", 35.5, 700)


def test_a_new_row_without_a_rate_is_stored_at_one(book):
    mod, db = book
    cash.add_cash(_deposit(mod))
    assert _rows(db)[0]["exchange_rate"] == 1


def test_a_dividend_moved_takes_the_new_wallet_and_stays_put_otherwise(book):
    mod, db = book
    with db.get_db() as conn:
        conn.execute("INSERT INTO ledger_wallets (account_id, wallet, currency, is_default) "
                     "VALUES ('a','SIDE','THB',0)")
        conn.execute("INSERT INTO ledger_wallets (account_id, wallet, currency, is_default) "
                     "VALUES ('a','DOLLAR','USD',1)")
    r = dividends.add_dividend(_dividend(mod, wallet="SIDE"))
    dividends.update_dividend(r["id"], _dividend(mod, total_received=210))
    assert _rows(db, "dividends")[0]["wallet"] == "SIDE"
    dividends.update_dividend(r["id"], _dividend(mod, currency="USD"))
    assert _rows(db, "dividends")[0]["wallet"] == "DOLLAR"
    dividends.update_dividend(r["id"], _dividend(mod, account_id="b"))
    assert _rows(db, "dividends")[0]["wallet"] == "BANK"


def test_a_dividend_cannot_be_moved_to_an_account_that_does_not_exist(book):
    mod, db = book
    r = dividends.add_dividend(_dividend(mod))
    _refused(lambda: dividends.update_dividend(r["id"], _dividend(mod, account_id="ghost")), 404)
    assert _rows(db, "dividends")[0]["account_id"] == "a"


def test_the_ledger_follows_the_move(book):
    """SHADOW accounts: the projected event leaves the first wallet."""
    mod, db = book
    import ledger
    r = cash.add_cash(_deposit(mod))
    cash.update_cash(r["id"], _deposit(mod, account_id="b"))
    with db.get_db() as conn:
        sums = {(x["account_id"], x["wallet"]): float(x["s"] or 0) for x in conn.execute(
            "SELECT account_id, wallet, SUM(CAST(net_cash AS REAL)) s FROM ledger_events "
            "GROUP BY account_id, wallet")}
    assert ledger is not None
    assert sums.get(("b", "BANK")) == 500
    assert sums.get(("a", "MAIN"), 0) == 0


# ── rows that belong to a fund ───────────────────────────────────────────────

def test_a_funds_cash_row_is_not_touched_from_the_cash_page(book):
    """Its units were issued against that amount; the fund reverses, never edits."""
    mod, db = book
    with db.get_db() as conn:
        conn.execute("INSERT INTO funds (id, name) VALUES ('f','F')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES ('fa','FA','THB','f')")
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, income, investment, entry_type) "
                     "VALUES ('fc','fa',?,10,10,'DEPOSIT')", (DAY,))
        conn.execute("INSERT INTO dividends (id, account_id, asset, pay_date, total_received, currency) "
                     "VALUES ('fd','fa','SCB',?,10,'THB')", (DAY,))
    assert _refused(lambda: cash.update_cash("fc", _deposit(mod)), 409)["code"] == "cross_book"
    assert _refused(lambda: dividends.update_dividend("fd", _dividend(mod)), 409)["code"] == "cross_book"
    assert {r["account_id"] for r in _rows(db)} == {"fa"}


def test_a_cash_row_behind_fund_units_cannot_be_deleted_or_edited(book):
    mod, db = book
    with db.get_db() as conn:
        conn.execute("INSERT INTO funds (id, name) VALUES ('f','F')")
        conn.execute("INSERT INTO fund_members (id, fund_id, name) VALUES ('m','f','M')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES ('fa','FA','THB','f')")
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, income, investment, entry_type) "
                     "VALUES ('fc','fa',?,10,10,'DEPOSIT')", (DAY,))
        conn.execute(
            "INSERT INTO fund_contributions (id, fund_id, member_id, account_id, date, amount, currency, "
            "amount_base, units_before, unit_price, units_issued, price_source, cash_ledger_id) "
            "VALUES ('c','f','m','fa',?,'10','THB','10','0','1','10','x','fc')", (DAY,))
    assert _refused(lambda: cash.delete_cash("fc"), 409)["code"] == "fund_capital"
    assert _refused(lambda: cash.update_cash("fc", _deposit(mod, account_id="fa")), 409)["code"] == "fund_capital"
    assert _rows(db)[0]["investment"] == 10
