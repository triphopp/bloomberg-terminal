"""Cash of each sub-account (sub_cash.py): stated once in a cash EDIT, then moved
by the sub-account's own trades, tagged deposits and transfers, and dividends."""
import pytest
from fastapi import HTTPException

import book_summary
from routers import cash
from tests.test_cash_reconcile import pv2  # noqa: F401 — the fixture

A, B = "1000001", "1000002"
TA, TB = f"ACC ({A})", f"ACC ({B})"


def _lot(conn, tid, sub, symbol, price, volume, entry="2026-01-02", exit_=None, pnl=0.0):
    conn.execute(
        """INSERT INTO trades (id, account_id, symbol, date_entry, date_exit, price_entry, price_exit, volume,
                               amount, pnl_amount, currency, win_loss, market, note)
           VALUES (?, 'acc', ?, ?, ?, ?, ?, ?, ?, ?, 'THB', ?, 'TH', ?)""",
        (tid, symbol, entry, exit_, price, price if exit_ else None, volume, price * volume, pnl,
         "W" if exit_ else "P", f"{sub} | x" if sub else ""))


def _dividend(conn, did, asset, ex, pay, per_unit, total):
    conn.execute("INSERT INTO dividends (id, account_id, asset, ex_date, pay_date, amount_per_unit, total_received, "
                 "currency) VALUES (?, 'acc', ?, ?, ?, ?, ?, 'THB')", (did, asset, ex, pay, per_unit, total))


@pytest.fixture()
def book(pv2):  # noqa: F811
    """70k of cash; sub-accounts A (1,000 PTT) and B (3,000 PTT bought for 9,000)."""
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute("UPDATE trades SET note = ? WHERE id = 't1'", (TA,))
        _lot(conn, "t2", TB, "PTT", 3, 3000)
    return mod, db


def _sub(mod, ccy="THB"):
    return book_summary.summary(base_currency=ccy)["accounts"][0]["sub_cash"]


def _state(mod, a, b, ccy="THB"):
    cash.reconcile_cash(cash.CashReconcileIn(account_id="acc", actual_balance=a + b, currency=ccy, date="2026-02-01",
                                           category="DATA_FIX", sub_balances={A: a, B: b}))


def test_unknown_until_it_was_stated(book):
    mod, _ = book
    assert _sub(mod) is None
    _state(mod, 60000, 1000)
    assert _sub(mod) == {"day": "2026-02-01", "balances": {A: 60000, B: 1000}, "unassigned": 0}


def test_trades_move_the_sub_account_they_carry(book):
    mod, db = book
    _state(mod, 60000, 1000)
    with db.get_db() as conn:
        _lot(conn, "t3", TA, "AOT", 50, 100, entry="2026-02-05")                       # bought: −5,000
        conn.execute("UPDATE trades SET win_loss='W', date_exit='2026-02-06', price_exit=4, pnl_amount=3000 "
                     "WHERE id='t2'")                                                   # sold: +9,000 +3,000
        _lot(conn, "t4", "", "BH", 10, 70, entry="2026-02-07")                          # nobody's
    assert _sub(mod) == {"day": "2026-02-01", "balances": {A: 55000, B: 13000}, "unassigned": -700}


def test_an_entry_dated_before_the_edit_moves_it_as_it_moves_the_account(book):
    mod, db = book
    _state(mod, 60000, 1000)
    with db.get_db() as conn:
        _lot(conn, "t3", TB, "AOT", 5, 100, entry="2026-01-20")
    assert _sub(mod)["balances"] == {A: 60000, B: 500} and _sub(mod)["unassigned"] == 0


def test_deposits_and_transfers_carry_the_tag(book):
    mod, db = book
    _state(mod, 60000, 1000)
    cash.add_cash(cash.CashIn(account_id="acc", date="2026-02-02", flow_type="DEPOSIT", amount=500, note=TB))
    cash.add_cash(cash.CashIn(account_id="acc", date="2026-02-02", flow_type="DEPOSIT", amount=70))
    cash.transfer_cash(cash.CashTransferIn(from_account_id="acc", to_account_id="acc", date="2026-02-03", amount=2000,
                                         from_sub_port=TA, to_sub_port=TB))
    s = book_summary.summary(base_currency="THB")["accounts"][0]
    assert s["sub_cash"]["balances"] == {A: 58000, B: 3500} and s["sub_cash"]["unassigned"] == 70
    assert s["cash_base"] == 61570 and s["total_invested_base"] == 100570
    legs = [r for r in cash.list_cash(account_id="acc") if r["linked_id"]]
    assert sorted(r["note"] for r in legs) == [f"{TA} | Transfer -> {TB}", f"{TB} | Transfer <- {TA}"]


@pytest.mark.parametrize("subs, code", [
    ({}, 400), ({"from_sub_port": TA}, 400), ({"from_sub_port": TA, "to_sub_port": TA}, 400),
    ({"from_sub_port": TA, "to_sub_port": "OTHER (7)"}, 422), ({"from_sub_port": "x", "to_sub_port": TA}, 422),
])
def test_a_transfer_inside_one_account_needs_two_of_its_sub_accounts(book, subs, code):
    mod, _ = book
    with pytest.raises(HTTPException) as e:
        cash.transfer_cash(cash.CashTransferIn(from_account_id="acc", to_account_id="acc", date="2026-02-03",
                                             amount=1, **subs))
    assert e.value.status_code == code
    assert not [r for r in cash.list_cash(account_id="acc") if r["linked_id"]]


def test_a_sub_account_that_holds_only_cash_is_known_by_its_deposit(book):
    import sub_port
    mod, db = book
    cash.add_cash(cash.CashIn(account_id="acc", date="2026-02-02", flow_type="DEPOSIT", amount=5, note="ACC (1000003)"))
    cash.add_cash(cash.CashIn(account_id="acc", date="2026-02-02", flow_type="DEPOSIT", amount=5, note="sent (two parts)"))
    with db.get_db() as conn:
        assert sub_port.account_sub_ports(conn, "acc") == [A, B, "1000003"]


def test_a_dividend_goes_to_whoever_held_the_stock_on_the_ex_date(book):
    mod, db = book
    _state(mod, 60000, 1000)
    with db.get_db() as conn:
        _lot(conn, "t3", TB, "AOT", 0, 100)
        _dividend(conn, "d1", "PTT", "2026-02-10", "2026-02-20", 0.5, 2000)       # both, by units: 500 / 1,500
        _dividend(conn, "d2", "PTT.BK", "2026-03-10", "2026-03-20", 1, 2700)      # B's alone, after 10 % tax
        _dividend(conn, "d3", "AOT", "2026-02-10", "2026-02-20", 2, 200)          # only B held it
        _dividend(conn, "d4", "PTT", "2026-04-10", "2026-04-20", 1, 1234)         # fits nobody
        _dividend(conn, "d5", "PTT", "2026-01-01", "2026-04-20", 1, 11)           # nobody held it yet
        _dividend(conn, "d6", "AOT", "2026-02-10", "2999-01-01", 2, 200)          # not paid yet
    assert _sub(mod) == {"day": "2026-02-01", "balances": {A: 60500, B: 5400}, "unassigned": 1245}


def test_the_latest_edit_counts_and_undo_goes_back_to_the_one_before(book):
    mod, db = book
    _state(mod, 60000, 1000)
    with db.get_db() as conn:
        conn.execute("UPDATE cash_adjustments SET created_at = '2026-02-01 00:00:00'")
        _lot(conn, "t3", TA, "AOT", 50, 100, entry="2026-02-05")
    _state(mod, 10000, 2000)
    assert _sub(mod)["balances"] == {A: 10000, B: 2000}
    last = next(r for r in cash.list_cash_adjustments(account_id="acc") if r["target_balance"] == 12000)
    cash.delete_cash_adjustment(last["id"])
    assert _sub(mod) == {"day": "2026-02-01", "balances": {A: 55000, B: 1000}, "unassigned": 0}


def test_a_balance_stated_in_dollars_reads_the_same_in_both_views(book):
    mod, _ = book
    _state(mod, 1000, 100, "USD")
    usd, thb = _sub(mod, "USD"), _sub(mod)
    assert usd["balances"] == {A: 1000, B: 100} and thb["balances"] == {A: 35000, B: 3500}
    assert abs(usd["unassigned"]) < 0.05 and abs(thb["unassigned"]) < 0.05
