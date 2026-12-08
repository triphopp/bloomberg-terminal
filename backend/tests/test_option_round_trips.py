"""PORT → TRADES → OPTIONS: closed options, one row per close matched to an open.

`/api/options/round-trips` reads `v_option_realized` through account_scope:
the personal book never shows a fund's options, a fund shows only its own,
one account is one account. Rows come newest exit first, the stored P&L passes
through unrounded, and an unknown closing price stays null — never zero.
"""
import importlib

import pytest


@pytest.fixture()
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "round_trips.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2()
    import routers.options as ro
    # The router bound get_db at import; point it at this test's database.
    monkeypatch.setattr(ro, "get_db", db.get_db)
    with db.get_db() as conn:
        for acct, cur, fund in (("dime", "USD", None), ("finansia", "THB", None),
                                ("kongsi-us", "USD", "kongsi")):
            conn.execute("INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES (?,?,?,?)",
                         (acct, acct.upper(), cur, fund))
        _round_trip(conn, "a", "dime", "SNDK", "2026-11-30", 8.81, "2026-12-05", 14.0, 10, 5177.42, 12.58)
        _round_trip(conn, "b", "dime", "INTC", "2026-01-05", 1.20, "2026-01-26", 1.72, 1, 51.78, 0.22)
        _round_trip(conn, "c", "dime", "INTC", "2026-03-01", 0.80, "2026-04-15", None, 2, None, 0.0,
                    reason="UNKNOWN")
        _round_trip(conn, "f", "kongsi-us", "VT", "2026-02-01", 2.0, "2026-03-01", 3.0, 1, 100.0, 0.0)
    return ro


_STRIKE = {"a": 100.63, "b": 20.0, "c": 22.0, "f": 130.0}


def _round_trip(conn, tag, account, und, d_in, p_in, d_out, p_out, qty, pnl, fees, reason="TRADE"):
    cid = f"c-{tag}"
    conn.execute(
        "INSERT INTO option_contracts (contract_id, occ_symbol, underlying, expiry, strike, option_type) "
        "VALUES (?,?,?,?,?,?)", (cid, f"{und} {tag}", und, "2026-12-31", _STRIKE[tag], "call"))
    conn.execute(
        "INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side, quantity, price) "
        "VALUES (?,?,?,?,?,?,?,?)", (f"o-{tag}", cid, account, d_in, "OPEN", "BUY", qty, p_in))
    conn.execute(
        "INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side, quantity, "
        "price, fees, close_reason) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (f"x-{tag}", cid, account, d_out, "CLOSE", "SELL", qty, p_out, fees, reason))
    conn.execute(
        "INSERT INTO option_trade_matches (close_trade_id, open_trade_id, quantity, fees_alloc, realized_pnl) "
        "VALUES (?,?,?,?,?)", (f"x-{tag}", f"o-{tag}", qty, fees, pnl))


def _ids(rows):
    return [r["close_trade_id"] for r in rows]


@pytest.mark.parametrize("scope", [None, "all"])
def test_personal_book_has_no_fund_options(rt, scope):
    rows = rt.list_option_round_trips(account_id=scope)
    assert _ids(rows) == ["x-a", "x-c", "x-b"]          # newest exit first
    assert {r["account_id"] for r in rows} == {"dime"}


def test_fund_scope_is_the_fund_only(rt):
    assert _ids(rt.list_option_round_trips(account_id="fund:kongsi")) == ["x-f"]
    assert rt.list_option_round_trips(account_id="fund:nope") == []


def test_one_account_is_one_account(rt):
    assert _ids(rt.list_option_round_trips(account_id="dime")) == ["x-a", "x-c", "x-b"]
    assert rt.list_option_round_trips(account_id="finansia") == []


def test_stored_values_pass_through(rt):
    by_id = {r["close_trade_id"]: r for r in rt.list_option_round_trips(account_id="dime")}
    a = by_id["x-a"]
    assert a["realized_pnl"] == 5177.42
    assert a["fees_alloc"] == 12.58
    assert (a["direction"], a["quantity"], a["multiplier"], a["currency"]) == (1, 10.0, 100.0, "USD")
    assert (a["entry_price"], a["exit_price"], a["close_reason"]) == (8.81, 14.0, "TRADE")
    unknown = by_id["x-c"]
    assert unknown["realized_pnl"] is None and unknown["exit_price"] is None
