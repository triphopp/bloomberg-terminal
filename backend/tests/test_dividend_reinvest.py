"""PORT → ANALYTICS → DIVIDEND GROWTH → REINVEST (`backend/dividend_reinvest.py`).

Every figure is checked against arithmetic written out by hand, so a change in
how a lot is costed, valued or paid shows up as a wrong number here."""
import importlib
from datetime import date

import pytest

TODAY = date(2026, 12, 10)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "reinvest.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2()
    import price_bars
    monkeypatch.setattr(price_bars, "last_session", lambda today=None: "2026-12-09")
    import dividend_reinvest
    importlib.reload(dividend_reinvest)
    with db.get_db() as c:
        c.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('th', 'TH', 'THB')")
        c.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('us', 'US', 'USD')")
        c.execute("INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES ('f', 'F', 'THB', 'kongsi')")
        yield c


def _trade(c, tid, acct, sym, entry, vol, price, *, reinvest=0, lot_price=None, exit_=None, px_exit=None,
           ccy="THB", fee_entry=None, fee_exit=None):
    c.execute(
        "INSERT INTO trades (id, account_id, symbol, resolved_symbol, currency, date_entry, date_exit, price_entry, "
        "lot_price, price_exit, volume, is_reinvest, fee_entry, fee_exit, win_loss, exchange_rate) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
        (tid, acct, sym, f"{sym}.BK" if ccy == "THB" else sym, ccy, entry, exit_, price, lot_price, px_exit,
         vol, reinvest, fee_entry, fee_exit, "P"))


def _div(c, did, acct, sym, ex, pay, total, ccy="THB"):
    c.execute("INSERT INTO dividends (id, account_id, asset, ex_date, pay_date, total_received, currency) "
              "VALUES (?,?,?,?,?,?,?)", (did, acct, sym, ex, pay, total, ccy))


def _bar(c, sym, day, close):
    c.execute("INSERT INTO price_bars_daily (symbol, date, close) VALUES (?,?,?)", (sym, day, close))


def _build(c, scope=None):
    import dividend_reinvest
    return dividend_reinvest.build(c, scope, today=TODAY, fetch=False)


def test_a_tagged_lot_is_costed_valued_and_paid_its_share(conn):
    # Held 10,000 before; the reinvest lot adds 3,000 → 13,000 on the ex-date.
    _trade(conn, "old", "th", "OR", "2026-02-08", 10_000, 13.6)
    _trade(conn, "r1", "th", "OR", "2026-07-16", 3_000, 13.63, reinvest=1, lot_price=13.0, fee_entry=50)
    _div(conn, "d0", "th", "OR", "2026-03-01", "2026-03-20", 3_000)      # before the lot — none of it
    _div(conn, "d1", "th", "OR", "2026-09-07", "2026-09-24", 2_500)      # one event split in two rows
    _div(conn, "d2", "th", "OR", "2026-09-07", "2026-09-24", 1_400)
    _bar(conn, "OR.BK", "2026-12-08", 12.5)
    _bar(conn, "TDEX.BK", "2026-07-15", 20.0)
    _bar(conn, "TDEX.BK", "2026-12-09", 22.0)

    out = _build(conn)
    [lot] = out["lots"]
    cost = 13.0 * 3_000 + 50                       # lot_price, never the pooled price_entry
    paid = (2_500 + 1_400) * 3_000 / 13_000
    assert lot["cost"] == round(cost, 2)
    assert lot["value"] == 12.5 * 3_000
    assert lot["price_date"] == "2026-12-08"
    assert lot["dividends"] == round(paid, 2)
    assert lot["paid"][0]["share"] == round(3_000 / 13_000, 6)
    gain = 12.5 * 3_000 - cost + paid
    assert lot["total_gain"] == round(gain, 2)
    assert lot["total_return_pct"] == round(gain / cost * 100, 4)
    bench = cost * 22.0 / 20.0
    assert lot["benchmark_value"] == round(bench, 2)
    assert lot["excess_vs_benchmark"] == round(gain - (bench - cost), 2)

    [t] = out["totals"]
    assert t["currency"] == "THB" and t["lots"] == 1
    assert t["total_gain"] == round(gain, 2)
    assert t["yield_on_cost_ttm_pct"] == round(round(paid, 2) / round(cost, 2) * 100, 4)
    assert out["pending"] == []


def test_a_closed_lot_uses_its_exit_and_is_not_paid_after_it(conn):
    _trade(conn, "r1", "th", "PTT", "2026-01-10", 1_000, 30, reinvest=1, exit_="2026-05-01", px_exit=33,
           fee_exit=20)
    _div(conn, "d1", "th", "PTT", "2026-03-01", "2026-03-20", 500)
    _div(conn, "d2", "th", "PTT", "2026-08-01", "2026-08-20", 600)       # after the sale
    _bar(conn, "TDEX.BK", "2026-01-09", 10.0)
    _bar(conn, "TDEX.BK", "2026-05-01", 9.0)
    [lot] = _build(conn)["lots"]
    assert lot["open"] is False
    assert lot["value"] == 33 * 1_000 - 20
    assert lot["dividends"] == 500
    assert lot["benchmark_value"] == 30_000 * 0.9
    assert lot["dividends_ttm"] == 500


def test_a_lot_bought_on_the_ex_date_is_not_paid(conn):
    _trade(conn, "r1", "th", "OR", "2026-09-07", 1_000, 13, reinvest=1)
    _div(conn, "d1", "th", "OR", "2026-09-07", "2026-09-24", 300)
    [lot] = _build(conn)["lots"]
    assert lot["dividends"] == 0 and lot["paid"] == []


def test_currencies_are_never_added(conn):
    _trade(conn, "a", "th", "OR", "2026-07-16", 100, 13, reinvest=1)
    _trade(conn, "b", "us", "MU", "2026-07-16", 2, 100, reinvest=1, ccy="USD")
    _bar(conn, "OR.BK", "2026-12-08", 13)
    _bar(conn, "MU", "2026-12-08", 110)
    out = _build(conn)
    totals = {t["currency"]: t for t in out["totals"]}
    assert totals["THB"]["cost"] == 1_300 and totals["USD"]["cost"] == 200
    assert totals["USD"]["value"] == 220
    assert {y["currency"] for y in out["years"]} == {"THB", "USD"}


def test_missing_prices_are_named_not_guessed(conn):
    _trade(conn, "r1", "th", "OR", "2026-07-16", 1_000, 13, reinvest=1)
    out = _build(conn)
    [lot] = out["lots"]
    assert lot["value"] is None and lot["total_gain"] is None
    assert lot["benchmark_value"] is None
    assert set(out["pending"]) == {"OR.BK", "TDEX.BK"}
    assert out["totals"][0]["unpriced"] == 1
    assert out["totals"][0]["total_return_pct"] is None


def test_the_snowball_splits_each_year(conn):
    _trade(conn, "old", "th", "OR", "2025-01-02", 9_000, 13)
    _trade(conn, "r1", "th", "OR", "2026-02-01", 1_000, 13, reinvest=1)
    _div(conn, "d0", "th", "OR", "2025-09-01", "2025-09-20", 2_700)
    _div(conn, "d1", "th", "OR", "2026-09-01", "2026-09-20", 3_000)
    years = {y["year"]: y for y in _build(conn)["years"]}
    assert years["2025"]["received"] == 2_700 and years["2025"]["from_reinvested"] == 0
    assert years["2026"]["from_reinvested"] == 300
    assert years["2026"]["from_original"] == 2_700
    assert years["2026"]["reinvested"] == 13_000
    assert years["2026"]["reinvest_rate_pct"] == round(13_000 / 3_000 * 100, 4)


def test_a_fund_lot_stays_out_of_the_personal_book(conn):
    _trade(conn, "mine", "th", "OR", "2026-07-16", 100, 13, reinvest=1)
    _trade(conn, "fund", "f", "OR", "2026-07-16", 500, 13, reinvest=1)
    _div(conn, "fd", "f", "OR", "2026-09-07", "2026-09-24", 999)
    personal = _build(conn)
    assert [l["id"] for l in personal["lots"]] == ["mine"]
    assert all(y["received"] != 999 for y in personal["years"])
    fund = _build(conn, "fund:kongsi")
    assert [l["id"] for l in fund["lots"]] == ["fund"]
    assert fund["lots"][0]["dividends"] == 999
    assert [l["id"] for l in _build(conn, "th")["lots"]] == ["mine"]
