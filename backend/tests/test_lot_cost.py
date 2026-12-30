"""One rule for what the open shares cost, after a buy and after a partial sale.

`price_entry` is the pool's average (avco_replay rewrites it on every lot), `amount` is
what the lot itself was paid. A pool where only some lots carry `amount` used to add the
two together: a buy with no amount, or a sale of part of a lot, left the position costing
more than was paid for it, and cash short by the same.
"""
import importlib
import uuid

import pytest

import book_allocation
import book_analytics
import book_summary
import open_positions
import portfolio_options
import position_quotes

SYM = "AAA"


@pytest.fixture()
def pf(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "cost.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()
    import portfolio_currency
    importlib.reload(portfolio_currency)
    import routers.portfolio_v2 as mod
    importlib.reload(mod)
    monkeypatch.setattr(position_quotes, "batch_fetch_prices",
                        lambda syms, *a, **k: {s: {"price": 12.0, "prev_close": 12.0} for s in syms})
    monkeypatch.setattr(portfolio_options, "open_option_positions", lambda *a, **k: [])
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, broker, country, currency, account_type) "
                     "VALUES ('th','TH','','TH','THB','equity')")
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, investment, note) "
                     "VALUES ('c1','th','2026-01-05',200000,'')")
    mod.db = db
    return mod


def lot(pf, price, volume, day, amount=None):
    """A lot as it is in the book; the pool is averaged the way every write does it."""
    import avco_replay
    tid = str(uuid.uuid4())
    with pf.db.get_db() as conn:
        conn.execute(
            "INSERT INTO trades (id, account_id, symbol, resolved_symbol, market, sector, date_entry, "
            "price_entry, lot_price, volume, amount, win_loss, currency, exchange_rate) "
            "VALUES (?, 'th', ?, 'AAA.BK', 'TH', 'Energy', ?, ?, ?, ?, ?, 'P', 'THB', 1)",
            (tid, SYM, day, price, price, volume, amount))
        avco_replay.replay(conn, "th", SYM)
    return tid


def sell(pf, tid, volume, price=13.0, day="2026-09-22"):
    return pf.sell_position(pf.SellIn(trade_id=tid, sell_volume=volume, sell_price=price,
                                      sell_date=day, commission=0))


def rows(pf, where="1=1"):
    with pf.db.get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM trades WHERE {where} ORDER BY rowid")]


def costs(pf):
    """What each reader says the open shares cost."""
    from routers import trade_history
    book = open_positions.live(account_id="th", base_currency="THB")
    acc = next(a for a in book_summary.summary(base_currency="THB", account_id="th")["accounts"]
               if a["account"]["id"] == "th")
    _, open_rows = book_analytics.analytics_rows("th", "THB")
    from portfolio_currency import lot_cost
    return {
        "book": book["book"]["held"]["total"]["cost"],
        "rows": sum(p["cost_basis_base"] for p in book["positions"]),
        "summary": acc["open_cost_base"],
        "allocation": sum(r["cost_base"] for r in book_allocation.detail(
            account_id="th", base_currency="THB")["symbols"]),
        "trade history": sum(trade_history._cost(t)[0] for t in rows(pf, "win_loss='P'")),
        "analytics": sum(lot_cost(r) for r in open_rows),
    }, acc["cash_base"], book["book"]["nav"]


@pytest.fixture()
def takeover(pf):
    """Two lots taken over with their amount written."""
    a = lot(pf, 13.8, 4500, "2026-02-09", amount=62100)
    b = lot(pf, 13.0, 3000, "2026-07-16", amount=39000)
    return pf, a, b


def test_a_buy_without_an_amount_adds_what_it_was_paid(takeover):
    pf, *_ = takeover
    lot(pf, 12.0, 1000, "2026-09-21")
    each, cash, nav = costs(pf)
    paid = 62100 + 39000 + 12000
    assert each == {k: pytest.approx(paid) for k in each}
    assert cash == pytest.approx(200000 - paid)
    assert nav == pytest.approx(200000 - paid + 8500 * 12.0)


@pytest.mark.parametrize("which", [0, 1])
def test_a_partial_sale_takes_its_share_at_the_average(takeover, which):
    pf, *ids = takeover
    avg = 101100 / 7500
    sell(pf, ids[which], 1000)
    each, cash, _ = costs(pf)
    assert each == {k: pytest.approx(101100 - avg * 1000) for k in each}
    # Cash is what went in, less what was paid, plus what the sale brought.
    assert cash == pytest.approx(200000 - 101100 + 13000)


def test_buys_and_sales_in_a_row_end_where_the_stock_card_does(takeover):
    pf, a, b = takeover
    c = lot(pf, 12.0, 1000, "2026-09-21")
    sell(pf, a, 1500)
    sell(pf, c, 400, 11.5, "2026-09-23")
    lot(pf, 11.0, 2000, "2026-09-24", amount=22000)
    sell(pf, b, 3000, 12.5, "2026-09-25")        # the whole lot
    from ledger_backfill import build_events, stock_card
    with pf.db.get_db() as conn:
        ev, _ = build_events(conn, scope=("th", SYM))
    last = stock_card([e for e in ev if e.type in ("BUY", "SELL")])[-1]
    each, cash, _ = costs(pf)
    assert each == {k: pytest.approx(last["avg"] * last["bal_qty"], abs=0.02) for k in each}
    moved = -62100 - 39000 - 12000 + 1500 * 13 + 400 * 11.5 - 22000 + 3000 * 12.5
    assert cash == pytest.approx(200000 + moved, abs=0.02)


def test_the_amount_of_a_lot_is_split_with_its_shares(takeover):
    pf, a, _ = takeover
    sell(pf, a, 1000)
    parts = {r["win_loss"] == "P": r for r in rows(pf, "lot_price=13.8")}
    assert parts[True]["amount"] == pytest.approx(13.8 * 3500)
    assert parts[False]["amount"] == pytest.approx(13.8 * 1000)


def test_a_lot_that_never_had_an_amount_gets_none(pf):
    a = lot(pf, 10.0, 1000, "2026-02-09")
    sell(pf, a, 400)
    assert [r["amount"] for r in rows(pf)] == [None, None]


def test_a_price_that_was_never_written_falls_back_to_the_amount():
    from portfolio_currency import lot_cost
    assert lot_cost({"amount": 500.0, "price_entry": None, "volume": 10}) == 500.0
    assert lot_cost({"amount": 500.0, "price_entry": 49.0, "volume": 10}) == 490.0
    assert lot_cost({}) == 0.0


@pytest.mark.parametrize("twin", [False, True])
def test_a_past_day_costs_what_had_been_paid_by_then(takeover, twin):
    """A later buy moves the average on every lot; the days before it do not move."""
    import book_core
    import nav_core
    pf, a, _ = takeover
    lot(pf, 12.0, 1000, "2026-09-21")
    sell(pf, a, 1000)
    avg = 113100 / 8500
    want = {"2026-02-10": 62100, "2026-07-16": 101100, "2026-09-21": 113100, "2026-09-22": 113100 - avg * 1000}
    lots = [{**t, "acc_currency": "THB"} for t in rows(pf)]
    days = book_core.cash_days(list(want), lots=lots, force_twin=twin)
    realized = {d: ((13.0 - avg) * 1000 if d == "2026-09-22" else 0) for d in want}
    assert [d["trades"] for d in days] == [pytest.approx(realized[d] - want[d], abs=0.01) for d in want]
    with pf.db.get_db() as conn:
        out = nav_core.replay(conn, [("all", ["th"])], lots, {t["id"]: "AAA.BK" for t in lots},
                              {"AAA.BK": [(d, 12.0) for d in want]}, [("2026-02-10", 33.0)],
                              "2026-02-10", "2026-09-22", 33.0, force_twin=twin)
    got = {r[1]: r[3] for r in out["books"]["all"]["rows"] if r[0] == "th"}
    assert got == {d: pytest.approx(want[d], abs=0.01) for d in want}


def test_an_open_option_costs_its_premium_times_the_contract_size(pf, monkeypatch):
    monkeypatch.setattr(portfolio_options, "open_option_positions", lambda *a, **k: [{
        "underlying": "NVDA", "account_id": "th", "currency": "USD", "quantity": -2, "multiplier": 100,
        "entry_price": 4.2, "entry_date": "2026-02-09", "cost_basis_native": -840.0}])
    from portfolio_currency import lot_cost
    _, open_rows = book_analytics.analytics_rows("th", "THB")
    assert [lot_cost(r) for r in open_rows if r.get("instrument") == "option"] == [-840.0]


def test_no_reader_works_out_a_cost_of_its_own():
    """`amount or price x volume` in a reader is the bug this file is about."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    files = [root / f for f in ("book_core.py", "nav_core.py", "perf_core.py", "portfolio_rotation.py",
                                "trade_guard.py", "trade_journal.py", "scripts/backfill_nav.py")]
    files += sorted((root / "routers").glob("*.py"))
    own = re.compile(r"""["']amount["'][\])]*\s+or\s+\(?\s*[^\n]*\b(?:price_entry|entry)\b""")
    assert own.search('cost = s["amount"] or entry * vol')
    assert own.search('x = abs(_f(t.get("amount"))) or (\n    _f(t.get("price_entry")) * 2')
    found = [f"{f.name}:{t[:m.start()].count(chr(10)) + 1}" for f in files if f.exists()
             for t in [f.read_text(encoding="utf-8")] for m in own.finditer(t)]
    assert not found, f"use portfolio_currency.lot_cost: {found}"
