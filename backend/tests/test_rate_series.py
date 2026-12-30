"""
Government-bond yields as chart symbols (`UST:7Y`, `JGB:10Y` — rate_series.py):
every RATES row of the MARKET MONITOR board opens a chart of the number it shows.
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException

import api_schemas
import market_snapshots
import rate_series
from routers import rates
from routers import stock

_REAL_LOAD = rate_series._load  # the fixture below stubs it per test

SERIES = [
    ("2025-12-31", 4.00),
    ("2026-12-08", 4.10),
    ("2026-12-09", 4.20),
    ("2026-12-10", 4.15),
    ("2026-12-11", 4.30),
    ("2026-12-14", 4.25),
]

MOF_CSV = (
    "Interest Rate (Japanese Government Bonds),,\n"
    "Date,1Y,10Y,40Y\n"
    "2026/12/10,0.80,1.90,3.40\n"
    "2026/12/11,0.81,1.95,\n"
)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    rate_series._cache.clear()
    rates._cache.clear()
    calls: list[tuple[str, str]] = []

    def load(market, tenor):
        calls.append((market, tenor))
        return list(SERIES)

    monkeypatch.setattr(rate_series, "_load", load)
    yield calls
    rate_series._cache.clear()
    rates._cache.clear()


def test_symbols_are_only_the_two_markets_and_a_tenor():
    assert rate_series.parse("ust:7y") == ("UST", "7Y")
    assert rate_series.parse("JGB:40Y") == ("JGB", "40Y")
    for other in ("^TNX", "UST:7", "FRED:DGS7", "AAPL", "UST:7Y:X", None, 7):
        assert not rate_series.is_series_symbol(other), other


def test_bars_open_on_the_previous_day_and_window_by_period():
    frame = rate_series.bars(SERIES, "5d", "1d", today=date(2026, 12, 15))
    assert [d.date().isoformat() for d in frame.index] == [
        "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14"]
    first = frame.iloc[0]
    # The bar before the window gives the first candle its open.
    assert (first.Open, first.Close, first.High, first.Low) == (4.00, 4.10, 4.10, 4.00)
    last = frame.iloc[-1]
    assert (last.Open, last.Close, last.High, last.Low, last.Volume) == (4.30, 4.25, 4.30, 4.25, 0)
    assert len(rate_series.bars(SERIES, "max", "1d")) == len(SERIES)
    ytd = rate_series.bars(SERIES, "ytd", "1d", today=date(2026, 12, 15))
    assert ytd.index[0].date().isoformat() == "2026-12-08"


def test_weekly_bars_keep_the_week_range():
    frame = rate_series.bars(SERIES[1:], "max", "1wk")
    week = frame.loc["2026-12-07"]
    assert (week.Open, week.High, week.Low, week.Close) == (4.10, 4.30, 4.10, 4.30)


def test_series_is_cached_and_a_failure_is_remembered(_fresh, monkeypatch):
    rate_series.daily("UST:7Y")
    rate_series.daily("UST:7Y")
    assert _fresh == [("UST", "7Y")]

    def boom(market, tenor):
        _fresh.append((market, tenor))
        raise OSError("dns")

    monkeypatch.setattr(rate_series, "_load", boom)
    for _ in range(2):
        with pytest.raises(HTTPException) as exc:
            rate_series.daily("UST:2Y")
        assert exc.value.status_code == 502
    assert _fresh.count(("UST", "2Y")) == 1


def test_quote_is_the_last_yield_and_has_no_percent_change():
    q = market_snapshots._load_quote("UST:7Y")
    assert q["regularMarketPrice"] == 4.25
    assert q["regularMarketChange"] == pytest.approx(-0.05)
    assert q["regularMarketChangePercent"] is None
    assert q["marketState"] == "CLOSED"
    assert q["quoteDate"] == "2026-12-14"
    assert q["source"] == "FRED DGS7"
    lite = market_snapshots._load_quote("UST:7Y", lite=True)
    assert set(lite) == set(market_snapshots.LITE_QUOTE_KEYS)


class _Today(date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 15)


def test_history_route_answers_an_intraday_ask_with_daily_bars(monkeypatch):
    monkeypatch.setattr(rate_series, "date", _Today)  # the day after the last bar of SERIES
    data = stock.stock_history("UST:3M", "1d", "5m")
    assert data["interval"] == "1d"
    assert data["quotes"], "no bars"
    assert all(len(q["date"]) == 10 for q in data["quotes"])  # a day, never a time
    assert data["quotes"][-1]["close"] == 4.25


def test_a_yield_has_no_dividends_and_never_asks_yahoo():
    assert stock.stock_dividends("UST:7Y") == {"dividends": [], "splits": [], "upcomingDividends": []}


def test_unknown_tenor_is_404_not_a_vendor_error():
    with pytest.raises(HTTPException) as exc:
        rate_series._fred_id("4Y")
    assert exc.value.status_code == 404


def test_jgb_series_reads_the_mof_files_the_board_reads(monkeypatch):
    monkeypatch.setattr(rates, "_get_mof", lambda url, key, ttl: MOF_CSV)
    real_load = _REAL_LOAD
    assert real_load("JGB", "10Y") == [("2026-12-10", 1.90), ("2026-12-11", 1.95)]
    # 40Y has no value on the 11th: the series skips the day, it does not invent one.
    assert real_load("JGB", "40Y") == [("2026-12-10", 3.40)]
    with pytest.raises(HTTPException) as exc:
        real_load("JGB", "15Y")
    assert exc.value.status_code == 404


# ── the board: every row says what it is and what its chart draws ───────────


@pytest.fixture
def curve(monkeypatch):
    monkeypatch.setattr(rates, "FRED_API_KEY", "test")
    monkeypatch.setattr(rates, "_fred_fetch", lambda sid, limit=10, obs_start=None: [
        {"date": d, "value": v} for d, v in SERIES])
    monkeypatch.setattr(rates, "_get_mof", lambda url, key, ttl: MOF_CSV)
    return rates.rates_curve()


def test_curve_matches_its_model(curve):
    out = api_schemas.RatesCurveOut.model_validate(curve)
    assert len(out.us) == len(rates._UST)
    assert [r.tenor for r in out.jp] == ["1Y", "10Y", "40Y"]


def test_every_row_has_a_name_and_a_chart(curve):
    us = {r["tenor"]: r for r in curve["us"]}
    assert us["3M"]["label"] == "3M Bill"
    assert us["1Y"]["label"] == "1Y Bill"
    assert us["7Y"]["label"] == "7Y Note"
    assert us["30Y"]["label"] == "30Y Bond"
    assert us["7Y"]["source"] == "FRED DGS7"
    # Yahoo where it has the same yield intraday; the row's own series elsewhere.
    assert {t: r["chartSymbol"] for t, r in us.items() if not r["chartSymbol"].startswith("UST:")} \
        == {"5Y": "^FVX", "10Y": "^TNX", "30Y": "^TYX"}
    # ^IRX is a discount rate, not DGS3MO — 3M charts its own series.
    assert us["3M"]["chartSymbol"] == "UST:3M"
    assert all(r["chartNote"] for r in curve["us"])
    jp = {r["tenor"]: r for r in curve["jp"]}
    assert jp["10Y"]["label"] == "10Y JGB"
    assert jp["10Y"]["chartSymbol"] == "JGB:10Y"
    assert all(rate_series.is_series_symbol(r["chartSymbol"]) for r in curve["jp"])


def test_jgb_fallback_row_has_no_chart(monkeypatch):
    monkeypatch.setattr(rates, "FRED_API_KEY", "test")
    monkeypatch.setattr(rates, "_fred_fetch", lambda sid, limit=10, obs_start=None: [
        {"date": d, "value": v} for d, v in SERIES])
    [row] = rates._fetch_jp_fred_fallback()
    assert row["chartSymbol"] is None and row["chartNote"] is None
    assert "OECD" in row["source"]


def test_rates_route_documents_its_model():
    route = next(r for r in rates.router.routes if r.path == "/api/rates/curve" and "GET" in r.methods)
    assert route.responses[200]["model"] is api_schemas.RatesCurveOut
