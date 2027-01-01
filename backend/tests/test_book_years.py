"""book_years.py: the years of a book on one row each (GET /api/v2/portfolio/years).

The arithmetic has fixed answers in bt_core/src/years.rs. Here: the rows handed to it are
the ones the rest of the page reads, so the years add up to GET /summary, a year's win rate
is TRADE STATS', its return is the curve's, and a year without a NAV says so.
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import book_analytics
import book_summary
import book_years
import native_ext
import nav_core
import nav_history

pytestmark = pytest.mark.skipif(native_ext.load("acct", nav_core.KERNEL_VERSION)[0] is None,
                                reason="bt_native not built")
THIS_YEAR = date.today().year
LAST, BEFORE = str(THIS_YEAR - 1), str(THIS_YEAR - 2)


@pytest.fixture
def book(tmp_path, monkeypatch):
    import db
    import portfolio_currency as pc

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "p.db")
    monkeypatch.setattr(pc, "live_usd_thb", lambda: 35.0)
    monkeypatch.setattr(book_years, "live_usd_thb", lambda: 35.0)
    monkeypatch.setattr(pc, "_history_attempted", True)
    pc._dated_fx_cache.clear()
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    trades = [
        # id, account, currency, entered, sold, fee, P&L, W / L / P
        ("t1", "th", "THB", f"{BEFORE}-03-01", f"{BEFORE}-06-01", 10, 300, "W"),
        ("t2", "th", "THB", f"{BEFORE}-12-20", f"{LAST}-02-01", 5, -100, "L"),
        ("t3", "us", "USD", f"{LAST}-02-01", f"{LAST}-03-01", 1, 20, "W"),
        ("t4", "th", "THB", f"{LAST}-05-01", None, 7, None, "P"),
    ]
    with db.get_db() as conn:
        conn.executemany("INSERT INTO portfolio_accounts (id, name, currency) VALUES (?,?,?)",
                         [("th", "TH", "THB"), ("us", "US", "USD")])
        for day, rate in ((f"{LAST}-02-01", 30.0), (f"{LAST}-03-01", 32.0)):
            conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,'USD','THB',?,'t')", (day, rate))
        conn.executemany(
            "INSERT INTO trades (id, account_id, symbol, currency, date_entry, date_exit, fee_entry, pnl_amount, win_loss, "
            "price_entry, volume) VALUES (?,?,'AAA',?,?,?,?,?,?,10,5)", trades)
        conn.executemany(
            "INSERT INTO dividends (id, account_id, asset, pay_date, total_received, currency) VALUES (?,'th','AAA',?,?,'THB')",
            [("d1", f"{BEFORE}-09-01", 20), ("d2", f"{LAST}-09-01", 30), ("d3", f"{THIS_YEAR + 1}-02-01", 99)])
    # day, NAV, capital put in by then, of that before the day itself
    days = [(f"{LAST}-01-02", 1000.0, 1000.0, 1000.0), (f"{LAST}-06-01", 1600.0, 1500.0, 1000.0),
            (f"{LAST}-12-30", 1760.0, 1500.0, 1500.0)]
    monkeypatch.setattr(nav_history, "history", lambda *a, **k: [
        {"snapshot_date": d, "nav_with_cash": nav, "invested_capital": put_in, "invested_before_day": before,
         "cash_adjustment": 0.0, "source": "backfill", "basis": "restated"} for d, nav, put_in, before in days])
    yield book_years
    pc._dated_fx_cache.clear()


def _by_year(out: dict) -> dict:
    return {y["year"]: y for y in out["years"]}


def test_the_years_add_up_to_the_summary(book):
    for ccy in ("THB", "USD"):
        out = book.years(None, ccy, benchmark="")
        head = book_summary.summary(ccy)
        assert out["total"]["realized"] == pytest.approx(head["total_pnl_base"], abs=0.011)
        assert sum(y["realized"] for y in out["years"]) == pytest.approx(out["total"]["realized"], abs=0.02)
        paid = sum(a["total_dividends_base"] for a in head["accounts"])
        assert sum(y["dividends"] for y in out["years"]) == pytest.approx(paid, abs=0.02)


def test_a_year_has_its_own_closes_at_the_rate_of_their_day(book):
    years = _by_year(book.years(None, "THB", benchmark=""))
    assert list(years) == [str(THIS_YEAR), LAST, BEFORE]
    # -100 + 20 × 32 on the day it was sold, less the fees 1 × 30 and 7.
    assert years[LAST]["realized"] == 503.0
    assert years[BEFORE]["realized"] == 285.0
    assert (years[LAST]["dividends"], years[BEFORE]["dividends"]) == (30.0, 20.0)
    stats = book_analytics.analytics(None, "THB")["trade_stats_by_year"]
    for year in (LAST, BEFORE):
        assert {k: years[year][k] for k in ("closed", "wins", "losses", "win_rate")} == {
            k: stats[year][k] for k in ("closed", "wins", "losses", "win_rate")}


def test_a_years_return_is_the_curves_and_none_without_a_nav(book):
    years = _by_year(book.years(None, "THB", benchmark=""))
    curve = nav_history.index(None, nav_history.EVERY_DAY, "", "THB", "restated")
    assert years[LAST]["return_pct"] == curve["port_twr_pct"] == 21.0
    assert (years[LAST]["net_flow"], years[LAST]["profit"]) == (500.0, 260.0)
    assert years[LAST]["estimated"] is True and years[LAST]["from_first_day"] is True
    for year in (str(THIS_YEAR), BEFORE):
        assert [years[year][k] for k in ("start_nav", "end_nav", "net_flow", "profit", "return_pct")] == [None] * 5


def test_one_account_is_that_account_alone(book):
    years = _by_year(book.years("us", "USD", benchmark=""))
    assert years[LAST]["realized"] == 19.0
    assert BEFORE not in years


def test_the_answer_matches_its_model_and_says_when_rust_is_not_built(book, monkeypatch):
    from routers import performance

    app = FastAPI()
    app.include_router(performance.router)
    client = TestClient(app)
    res = client.get("/api/v2/portfolio/years", params={"benchmark": ""})
    assert res.status_code == 200
    api_schemas.BookYearsOut.model_validate(res.json())

    def not_built(*a):
        raise native_ext.NativeUnavailable("acct", "not built")
    monkeypatch.setattr(native_ext, "require", not_built)
    with pytest.raises(native_ext.NativeUnavailable):
        client.get("/api/v2/portfolio/years")
