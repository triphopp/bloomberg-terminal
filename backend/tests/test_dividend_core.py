"""dividend_core.py: one rule for when a dividend is money, one place that adds them up.

The kernel and its twin agree; every page that shows a dividend total (CASH,
ANALYTICS, summary, returns, NAV history) gives the same figure on the same day;
and no other module adds up `total_received` by itself.
"""
from __future__ import annotations

import random
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import book_core
import dividend_core

BACKEND = Path(__file__).resolve().parents[1]
RATES = [("2026-06-01", 32.0), ("2026-12-04", 33.814), ("2026-12-23", 34.04)]
TODAY = date.today()
FUTURE = (TODAY + timedelta(days=40)).isoformat()


@pytest.fixture
def pv2(tmp_path, monkeypatch):
    import db
    import portfolio_currency as pc
    from routers import portfolio_v2

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "p.db")
    for module in (pc, book_core):
        monkeypatch.setattr(module, "live_usd_thb", lambda: 35.0)
    monkeypatch.setattr(pc, "_history_attempted", True)
    pc._dated_fx_cache.clear()
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    with db.get_db() as conn:
        conn.executemany("INSERT INTO portfolio_accounts (id, name, currency) VALUES (?,?,?)",
                         [("th", "TH", "THB"), ("us", "US", "USD")])
        for d, r in RATES:
            conn.executemany("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,?,?,?,'t')",
                             [(d, "USD", "THB", r), (d, "THB", "USD", 1 / r)])
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, investment) VALUES ('c','th','2026-01-02',1000)")
    yield portfolio_v2
    pc._dated_fx_cache.clear()


def _add(*rows):
    import db

    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO dividends (id, account_id, asset, ex_date, pay_date, amount_per_unit, total_received, currency) "
            "VALUES (?,?,?,?,?,?,?,?)", rows)


def _book():
    _add(("d1", "us", "SGOV", "2026-06-01", "2026-06-04", 0.32, 40.25, "USD"),
         ("d2", "us", "SGOV", "2026-06-18", "2026-06-23", 0.33, 61.2345, "USD"),
         ("d3", "th", "PTT", "2026-06-02", "2026-06-20", 1.1, 5500.0, "THB"),
         ("d4", "th", "AOT", "2026-06-08", FUTURE, 0.81, 1620.0, "THB"))


def test_every_page_has_the_same_total_and_the_unpaid_one_apart(pv2):
    _book()
    import db

    today = TODAY.isoformat()
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_nav_snapshots (account_id, snapshot_date, total_value, open_cost_basis, "
                     "unrealized_pnl, realized_pnl, invested_capital, dividends) VALUES ('all',?,0,0,0,0,1000,99999)",
                     (today,))
        conn.execute("INSERT INTO trades (id, account_id, symbol, currency, date_entry, price_entry, volume, win_loss) "
                     "VALUES ('t','th','PTT','THB','2026-01-05',1,1,'P'), ('u','us','SGOV','USD','2026-01-05',1,1,'P')")
    want = round((40.25 + 61.2345) * 32.0 + 5500.0, 2)

    totals = pv2.get_dividend_totals(account_id=None, base_currency="THB")
    assert (totals["total"]["received"], totals["total"]["pending"]) == (want, 1620.0)
    assert totals["total"]["next_day"] == FUTURE
    summary = pv2.get_summary(base_currency="THB", account_id=None)
    assert round(sum(a["total_dividends_base"] for a in summary["accounts"]), 2) == want
    assert sum(a["pending_dividends_base"] for a in summary["accounts"]) == 1620.0
    history = pv2.get_nav_history(account_id=None, days=5, basis="observed")
    assert history[-1]["dividends"] == want
    assert history[-1]["cash_balance"] == round(1000 + want, 2)
    returns = pv2.get_portfolio_returns(account_id=None, base_currency="THB")
    assert returns["total"]["dividends"] == want
    for key in ("months", "quarters", "years"):
        assert round(sum(p["received"] for p in totals[key]), 2) == want
        assert round(sum(p["pending"] for p in totals[key]), 2) == 1620.0


def test_the_rows_say_which_are_money(pv2):
    _book()
    rows = {r["id"]: r for r in pv2.list_dividends(account_id=None, base_currency="THB")}
    assert {k: r["received"] for k, r in rows.items()} == {"d1": True, "d2": True, "d3": True, "d4": False}
    assert rows["d2"]["total_received_base"] == round(61.2345 * 32.0, 2)
    assert "acc_currency" not in rows["d1"]
    assert "total_received_base" not in pv2.list_dividends(account_id="us", base_currency=None)[0]


def test_the_totals_route_answers_its_model(pv2):
    _book()
    app = FastAPI()
    app.include_router(pv2.router, prefix="/api/v2/portfolio") if not pv2.router.prefix else app.include_router(pv2.router)
    path = next(r.path for r in app.routes if getattr(r, "path", "").endswith("/dividends/totals"))
    body = TestClient(app).get(path, params={"base_currency": "USD"}).json()
    assert api_schemas.DividendTotalsOut.model_validate(body).months


def test_reinvest_leaves_out_what_is_not_paid(pv2):
    _book()
    import db
    import dividend_reinvest

    with db.get_db() as conn:
        assert {d["asset"] for d in dividend_reinvest._dividends(conn, None, TODAY.isoformat())} == {"SGOV", "PTT"}


def test_kernel_and_twin_agree(pv2):
    rng = random.Random(7)
    day = lambda: rng.choice([None, "", "2026-05-30", "2026-06-04", "2026-12-04 09:00", "2026-12-23", FUTURE])  # noqa: E731
    rows = [{"id": str(i), "account_id": rng.choice(["th", "us"]), "asset": rng.choice(["A", "B", "ปตท", "SGOV"]),
             "ex_date": day(), "pay_date": day(), "amount_per_unit": rng.choice([None, 0.334, 1.1]),
             "total_received": rng.choice([None, 0, 61.2345, rng.uniform(0, 9e3)]), "reinvested_amount": rng.choice([None, 5]),
             "currency": rng.choice([None, "", "USD", "THB", "USDT"]), "acc_currency": rng.choice(["THB", "USD"])}
            for i in range(300)]
    for base in ("THB", "USD"):
        args = {"base_currency": base, "today": "2026-12-10", "days": ["2026-06-04", "2026-12-23", FUTURE]}
        twin = dividend_core.compute(rows, **args, force_twin=True)
        assert dividend_core.compute(rows, **args) == twin
        assert len(twin["rows"]) == 300 and twin["total"]["pending"] > 0


def test_nothing_else_adds_up_dividends():
    """A second `convert_amount(… total_received …)` or `sum(… total_received …)` is a second engine."""
    found = []
    for path in [*BACKEND.glob("*.py"), *(BACKEND / "routers").glob("*.py"), *(BACKEND / "analytics").glob("*.py"),
                 BACKEND / "scripts" / "backfill_nav.py"]:
        if path.name == "dividend_core.py":
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"(convert_amount|\bsum)\([^\"']{0,80}\(?[^)]{0,60}total_received", text, re.S | re.I):
            found.append(path.name)
    assert found == []
