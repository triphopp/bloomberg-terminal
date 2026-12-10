"""Stock / ETF trades dated on a day their exchange was shut (trade_dates.py).

The 2026-12-09 audit found US rows on weekends (INTC date_entry 2025-09-20,
GC=F 2026-02-22, SMR date_exit 2026-06-06) — the same Thai-vs-New-York date slip
the option guard catches. TRANSFER_IN at the Finansia takeover (Sunday
2026-02-08) is legitimate and must stay writable.
"""
import importlib

import pytest
from fastapi import HTTPException

from trade_dates import check_stock_trade_date as chk, market_of


def test_us_stock_weekend_holiday_and_future_are_refused():
    assert "Saturday" in chk("2025-09-20", market="US", symbol="INTC")
    assert "Saturday" in chk("2026-06-06", market="US", symbol="SMR", leg="exit")
    assert "NYSE holiday" in chk("2025-12-25", market="US", symbol="AAPL")
    assert "after today" in chk("2999-01-04", market="US", symbol="AAPL")
    assert chk("2025-09-19", market="US", symbol="INTC") is None


def test_futures_weekends_only():
    assert "Sunday" in chk("2026-02-22", market="US", symbol="GC=F")
    assert chk("2026-11-26", market="US", symbol="GC=F") is None     # Thanksgiving: CME is not NYSE


def test_th_weekends_only_and_not_in_the_future():
    assert "SET was shut" in chk("2026-02-07", market="TH", symbol="PTT")
    assert chk("2026-02-09", market="TH", symbol="PTT") is None
    assert chk("2025-12-31", market="TH", symbol="PTT") is None      # a SET holiday: not known here
    assert "after today" in chk("2999-01-07", market="TH", symbol="PTT")


def test_crypto_and_unknown_markets_are_not_checked():
    assert chk("2025-01-04", market="CRYPTO", symbol="BTC-USD") is None
    assert chk("2025-01-04", market=None, symbol="BTC-USD") is None
    assert chk("2025-01-04", market=None, symbol="XYZ") is None


def test_non_trade_acquisitions_may_be_dated_any_day_but_their_sale_may_not():
    for kind in ("TRANSFER_IN", "GIFT", "SPLIT", "BONUS", "transfer_in"):
        assert chk("2026-02-08", market="TH", symbol="PTT", acquisition_type=kind) is None
    assert chk("2026-02-08", market="TH", symbol="PTT", leg="exit", acquisition_type="TRANSFER_IN")


def test_market_falls_back_to_the_symbol_then_the_currency():
    assert market_of(None, "PTT.BK") == "TH"
    assert market_of(None, "BTC-USD", "USD") == "CRYPTO"
    assert market_of(None, "AAPL", "USD") == "US"
    assert market_of("", "PTT", "THB") == "TH"
    assert market_of(None, "AAPL") is None


# ── routes ───────────────────────────────────────────────────────────────────
@pytest.fixture()
def pv2(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "trade_dates.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_sync_layer()
    import routers.portfolio_v2 as mod
    importlib.reload(mod)
    with db.get_db() as c:
        c.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('dime','Dime','USD')")
        c.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('fin','Finansia','THB')")
    return mod, db


def _us(mod, **kw):
    body = dict(account_id="dime", symbol="INTC", market="US", currency="USD", date_entry="2025-09-19",
                price_entry=24.0, volume=10, exchange_rate=33.0, fee_entry=0)
    body.update(kw)
    return mod.create_trade(mod.TradeIn(**body))["id"]


def test_create_edit_and_sell_check_the_date_being_written(pv2):
    mod, db = pv2
    for bad in (dict(date_entry="2025-09-20"), dict(date_exit="2026-06-06", price_exit=25.0, win_loss="W")):
        with pytest.raises(HTTPException) as exc:
            _us(mod, **bad)
        assert exc.value.status_code == 422 and "New York" in exc.value.detail
    tid = _us(mod)
    with pytest.raises(HTTPException) as exc:
        mod.patch_trade(tid, mod.TradePatch(date_entry="2025-09-21"))
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException):
        mod.sell_position(mod.SellIn(trade_id=tid, sell_price=25, sell_date="2025-12-25", commission=0))
    with pytest.raises(HTTPException):
        mod.sell_all_lots(mod.SellAllLotsIn(account_id="dime", symbol="INTC", sell_price=25,
                                            sell_date="2025-11-01", commission=0))
    mod.sell_position(mod.SellIn(trade_id=tid, sell_volume=4, sell_price=25, sell_date="2025-12-26",
                                 commission=0))


def test_an_old_weekend_row_stays_editable_until_its_date_is_touched(pv2):
    mod, db = pv2
    with db.get_db() as c:   # already in the book (the audit's INTC row); data is never rewritten here
        c.execute("INSERT INTO trades (id, account_id, symbol, market, currency, date_entry, price_entry,"
                  " volume, win_loss) VALUES ('old', 'dime', 'INTC', 'US', 'USD', '2025-09-20', 24, 10, 'P')")
        c.execute("INSERT INTO trades (id, account_id, symbol, market, currency, date_entry, price_entry,"
                  " volume, win_loss, acquisition_type) VALUES ('tk', 'fin', 'PTT', 'TH', 'THB', '2026-02-08',"
                  " 34, 100, 'P', 'TRANSFER_IN')")
    mod.patch_trade("old", mod.TradePatch(note="weekend date: check the slip", price_stoploss=20.0))
    mod.patch_trade("old", mod.TradePatch(date_entry="2025-09-19"))       # the fix itself is allowed
    mod.patch_trade("tk", mod.TradePatch(date_entry="2026-02-07"))        # a transfer: any day
