"""Daily / weekly bars rebuilt from hourly ones when Yahoo sends too few
(^SET.BK answered with one daily bar for every range, 2026-12-10)."""
from datetime import date

import pandas as pd
import pytest

import history_fallback as hf
import routers.stock as stock

TZ = "Asia/Bangkok"


def _hourly(days: list[str], hours=(10, 11, 12, 14, 15, 16)) -> pd.DataFrame:
    rows, idx = [], []
    for d in days:
        for i, h in enumerate(hours):
            idx.append(pd.Timestamp(f"{d} {h:02d}:00", tz=TZ))
            base = 100 + i
            rows.append({"Open": base, "High": base + 2, "Low": base - 1,
                         "Close": base + 1, "Volume": 10,
                         "Dividends": 0.0, "Stock Splits": 0.0})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx, name="Datetime"))


def _daily(rows: dict[str, tuple]) -> pd.DataFrame:
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz=TZ) for d in rows], name="Date")
    return pd.DataFrame([dict(zip(hf.OHLCV, v)) for v in rows.values()], index=idx)


def test_short_series_detected():
    assert hf.is_short(1, "1y", "1d")
    assert hf.is_short(1, "1mo", "1d")
    assert hf.is_short(1, "5y", "1wk")
    assert not hf.is_short(242, "1y", "1d")
    assert not hf.is_short(17, "1mo", "1d")      # Thai holidays absorbed
    assert not hf.is_short(1, "1d", "1d")        # unknown range: never judged
    assert not hf.is_short(1, "1y", "1h")        # intraday: never judged
    assert not hf.is_short(1, "ytd", "1d", today=date(2026, 1, 2))


def test_hourly_period_capped_to_what_yahoo_keeps():
    assert hf.hourly_period("1y") == "1y"
    assert hf.hourly_period("ytd") == "ytd"
    assert hf.hourly_period("5y") == "730d"
    assert hf.hourly_period("max") == "730d"


def test_rebuild_daily():
    out = hf.rebuild(_hourly(["2026-12-08", "2026-12-09"]), "1d")
    assert list(out.index) == [pd.Timestamp("2026-12-08", tz=TZ), pd.Timestamp("2026-12-09", tz=TZ)]
    first = out.iloc[0]
    assert (first.Open, first.High, first.Low, first.Close, first.Volume) == (100, 107, 99, 106, 60)


def test_rebuild_weekly_stamped_on_monday():
    out = hf.rebuild(_hourly(["2026-12-08", "2026-12-09", "2026-12-14"]), "1wk")
    assert list(out.index) == [pd.Timestamp("2026-12-07", tz=TZ), pd.Timestamp("2026-12-14", tz=TZ)]
    assert out.iloc[0].Volume == 120


def test_merge_keeps_yahoos_own_bar():
    rebuilt = hf.rebuild(_hourly(["2026-12-08", "2026-12-09"]), "1d")
    own = _daily({"2026-12-09": (1460.08, 1461.26, 1453.47, 1455.44, 0)})
    out = hf.merge(own, rebuilt)
    assert len(out) == 2
    assert out.loc[pd.Timestamp("2026-12-09", tz=TZ), "Close"] == 1455.44
    assert out.loc[pd.Timestamp("2026-12-08", tz=TZ), "Close"] == 106


def _patch_fetch(monkeypatch, daily, hourly, calls):
    def fake_get_history(sym, period, interval, **kw):
        calls.append((sym, period, interval))
        return hourly if interval == "1h" else daily
    monkeypatch.setattr(stock, "get_history", fake_get_history)
    monkeypatch.setattr(stock, "_stock_cache", type(stock._stock_cache)(ttl=300))


def test_route_serves_rebuilt_bars_and_says_so(monkeypatch):
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-11-10", "2026-12-09")]
    daily = _daily({"2026-12-09": (1460.08, 1461.26, 1453.47, 1455.44, 0)})
    calls = []
    _patch_fetch(monkeypatch, daily, _hourly(days), calls)
    out = stock.stock_history("^SET.BK", "1m", "1d")
    assert out["resampled_from"] == "1h"
    assert len(out["quotes"]) == len(days)
    assert out["quotes"][-1]["close"] == pytest.approx(1455.44)
    assert ("^SET.BK", "1mo", "1h") in calls


def test_route_leaves_whole_series_alone(monkeypatch):
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-11-10", "2026-12-09")]
    daily = _daily({d: (1, 2, 0.5, 1.5, 0) for d in days})
    calls = []
    _patch_fetch(monkeypatch, daily, _hourly(days), calls)
    out = stock.stock_history("PTT.BK", "1m", "1d")
    assert "resampled_from" not in out
    assert all(c[2] != "1h" for c in calls)


def test_hourly_failure_keeps_yahoos_answer(monkeypatch):
    daily = _daily({"2026-12-09": (1460.08, 1461.26, 1453.47, 1455.44, 0)})

    def fake_get_history(sym, period, interval, **kw):
        if interval == "1h":
            raise RuntimeError("down")
        return daily
    monkeypatch.setattr(stock, "get_history", fake_get_history)
    monkeypatch.setattr(stock, "_stock_cache", type(stock._stock_cache)(ttl=300))
    out = stock.stock_history("^SET.BK", "1y", "1d")
    assert "resampled_from" not in out
    assert len(out["quotes"]) == 1
