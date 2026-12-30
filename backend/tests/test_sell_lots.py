"""POST /sell-lots: one order over several lots, all of it or none (no network).

SellModal used to call /sell once per lot: a refusal on the second lot left the
first one sold, and the retry stopped at a lot that was already closed.
"""
import importlib

import pytest
from fastapi import HTTPException

DAY = "2026-09-21"
LOTS = ((1248.5074, 6.2512345), (1131.25, 1.5012345), (1142.85, 1.8230617))
KEEP = ("price_entry", "price_exit", "volume", "pnl_amount", "pnl_percent", "win_loss",
        "date_exit", "fee_exit")


def _fresh(path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(path))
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
    with db.get_db() as conn:
        for acc in ("dime", "other"):
            conn.execute(
                "INSERT INTO portfolio_accounts (id, name, broker, country, currency, account_type) "
                "VALUES (?, ?, '', 'US', 'USD', 'equity')", (acc, acc.upper()))
        for i, (price, volume) in enumerate(LOTS):
            _lot(conn, f"lot{i}", price, volume)
    return mod, db


def _lot(conn, tid, price, volume, account="dime", symbol="SNDK"):
    conn.execute(
        "INSERT INTO trades (id, account_id, symbol, resolved_symbol, market, sector, "
        "date_entry, price_entry, volume, win_loss, currency) "
        "VALUES (?, ?, ?, ?, 'US', 'Information Technology', '2026-09-11', ?, ?, 'P', 'USD')",
        (tid, account, symbol, symbol, price, volume))


@pytest.fixture()
def book(tmp_path, monkeypatch):
    return _fresh(tmp_path / "lots.db", monkeypatch)


def _rows(db):
    with db.get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM trades ORDER BY rowid")]


def _order(mod, volumes=(0, 0, 0), **kw):
    lots = [mod.SellLotIn(trade_id=f"lot{i}", sell_volume=v, held_volume=LOTS[i][1])
            for i, v in enumerate(volumes)]
    args = dict(lots=lots, sell_price=1321.40, sell_date=DAY, commission=3.0)
    args.update(kw)
    return mod.SellLotsIn(**args)


@pytest.mark.parametrize("volumes", [(0, 0, 0), (0, 0.5)])
@pytest.mark.parametrize("override", [None, 1600.0])
def test_same_rows_as_one_sell_call_per_lot(tmp_path, monkeypatch, volumes, override):
    def set_override(db):
        if override:
            with db.get_db() as conn:
                conn.execute("INSERT INTO position_cost_overrides (account_id, symbol, avg_cost, reason,"
                             " updated_at) VALUES ('dime','SNDK',?,'statement',?)", (override, DAY))

    mod, db = _fresh(tmp_path / "one.db", monkeypatch)
    set_override(db)
    sold = [v or LOTS[i][1] for i, v in enumerate(volumes)]
    shares = [round(3.0 * v / sum(sold), 6) for v in sold]
    shares[-1] = round(3.0 - sum(shares[:-1]), 6)
    for i, v in enumerate(volumes):
        mod.sell_position(mod.SellIn(trade_id=f"lot{i}", sell_volume=v, sell_price=1321.40,
                                     sell_date=DAY, commission=shares[i]))
    want = [{k: r[k] for k in KEEP} for r in _rows(db)]

    mod, db = _fresh(tmp_path / "all.db", monkeypatch)
    set_override(db)
    out = mod.sell_lots(_order(mod, volumes))
    assert [{k: r[k] for k in KEEP} for r in _rows(db)] == want
    closed = [r for r in _rows(db) if r["win_loss"] != "P"]
    assert len(closed) == len(volumes)
    assert out["pnl_amount"] == pytest.approx(sum(r["pnl_amount"] for r in closed), abs=0.005)
    assert sum(r["fee_exit"] for r in closed) == pytest.approx(3.0, abs=1e-9)


def test_a_failure_on_a_later_lot_leaves_nothing_sold(book, monkeypatch):
    mod, db = book
    before = _rows(db)
    real, calls = mod._sell_lot, []

    def second_fails(conn, body, *rest):
        calls.append(body.trade_id)
        if len(calls) == 2:
            raise HTTPException(status_code=409, detail="refused")
        return real(conn, body, *rest)

    monkeypatch.setattr(mod, "_sell_lot", second_fails)
    with pytest.raises(HTTPException):
        mod.sell_lots(_order(mod))
    assert calls == ["lot0", "lot1"]
    assert _rows(db) == before


def test_sending_the_same_order_again_sells_nothing_more(book):
    """The answer of the first request was lost: the retry must not sell again."""
    mod, db = book
    order = _order(mod, (0.5,))
    mod.sell_lots(order)
    after = _rows(db)
    with pytest.raises(HTTPException) as e:
        mod.sell_lots(order)
    assert e.value.status_code == 409
    assert _rows(db) == after

    full = _order(mod, (0, 0, 0), lots=[mod.SellLotIn(trade_id="lot1")])
    mod.sell_lots(full)
    after = _rows(db)
    with pytest.raises(HTTPException) as e:
        mod.sell_lots(full)
    assert e.value.status_code == 409
    assert _rows(db) == after


def test_orders_that_make_no_sense_are_refused_whole(book):
    mod, db = book
    with db.get_db() as conn:
        _lot(conn, "else", 10, 5, account="other")
    before = _rows(db)
    L = mod.SellLotIn
    for lots, price in (
        ([], 10), ([L(trade_id="lot0"), L(trade_id="lot0")], 10), ([L(trade_id="lot0")], 0),
        ([L(trade_id="lot0"), L(trade_id="else")], 10), ([L(trade_id="lot0", sell_volume=-1)], 10),
        ([L(trade_id="lot1"), L(trade_id="lot0", sell_volume=99)], 10),
    ):
        with pytest.raises(HTTPException) as e:
            mod.sell_lots(mod.SellLotsIn(lots=lots, sell_price=price, sell_date=DAY))
        assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:      # a Sunday
        mod.sell_lots(_order(mod, sell_date="2026-09-20"))
    assert e.value.status_code == 422
    assert _rows(db) == before
