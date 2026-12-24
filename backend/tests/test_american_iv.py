"""CRR American IV (analytics/american_iv.py), its market inputs and the endpoint.

References are independent: closed-form Black-76 where early exercise is worthless,
and a plain 4000-step tree (no control variate) where it is not. No network.
"""
from datetime import date, datetime, timedelta

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import option_market_inputs as inputs
from analytics import american_iv as am
from cache import TTLCache
from routers import options

K = np.linspace(70, 130, 61)
CALL = np.ones_like(K, dtype=bool)


def reference(market, q, strikes, is_call, sigma):
    price, _ = am.crr_american_european(market, q, strikes, is_call, np.full(strikes.shape, sigma), 4000)
    return price


def test_without_early_exercise_the_iv_is_black76_exactly():
    m = am.Market(spot=100, rate=0.045, time_years=30 / 365)
    price = m.discount() * am.black76(m.forward(0), K, m.time_years, 0.9, CALL)
    iv, eep = am.solve_iv(m, 0, K, CALL, price)
    assert np.nanmax(np.abs(iv - 0.9)) < 1e-9
    assert eep.max() == 0


def test_american_puts_match_a_fine_tree_to_a_tenth_of_a_vol_point():
    m = am.Market(spot=100, rate=0.045, time_years=30 / 365)
    iv, eep = am.solve_iv(m, 0, K, ~CALL, reference(m, 0, K, ~CALL, 0.6))
    assert np.isfinite(iv).all()
    assert np.max(np.abs(iv - 0.6)) < 1e-3
    assert eep[-1] > eep[0] > 0  # deep ITM puts carry the most premium


def test_discrete_dividend_calls_and_puts_and_unreadable_contracts_are_dropped():
    m = am.Market(spot=100, rate=0.045, time_years=60 / 365, dividends=[am.Dividend(20 / 365, 2.0)])
    for is_call in (CALL, ~CALL):
        iv, _ = am.solve_iv(m, 0, K, is_call, reference(m, 0, K, is_call, 0.3))
        assert np.nanmax(np.abs(iv - 0.3)) < 3e-3
        otm = K > 100 if is_call[0] else K < 100
        assert np.isfinite(iv[otm]).all()
    # Deep ITM calls before the ex-date are worth their exercise value: no IV, not a wrong one.
    iv, _ = am.solve_iv(m, 0, K, CALL, reference(m, 0, K, CALL, 0.3))
    assert np.isnan(iv[K <= 75]).all()


def test_price_outside_the_bounds_has_no_iv():
    m = am.Market(spot=100, rate=0.045, time_years=30 / 365)
    iv, _ = am.solve_iv(m, 0, np.array([90.0, 100.0]), np.array([True, True]), np.array([5.0, 150.0]))
    assert np.isnan(iv).all()


def test_residual_yield_is_recovered_from_atm_pairs():
    m = am.Market(spot=100, rate=0.045, time_years=45 / 365)
    strikes = np.array([98.0, 100.0, 102.0])
    calls = reference(m, 0.08, strikes, np.ones(3, bool), 0.5)
    puts = reference(m, 0.08, strikes, np.zeros(3, bool), 0.5)
    q, note = am.solve_residual_yield(m, list(zip(strikes, calls, puts)), guess=0.0)
    assert note is None
    assert q == pytest.approx(0.08, abs=2e-3)
    assert am.solve_residual_yield(m, [])[0] == 0.0


def test_time_runs_to_four_pm_new_york():
    now = datetime(2026, 12, 2, 16, 0, tzinfo=inputs.NY)
    assert inputs.time_to_expiry("2026-12-04", now) == pytest.approx(2 / 365)
    assert inputs.time_to_expiry("2026-12-02", now) == 0


def quarterly(last: date, n=5, amount=0.26):
    return [{"date": (last - timedelta(days=91 * i)).isoformat(), "dividend": amount} for i in range(n)]


def test_dividends_project_the_issuers_rhythm_and_say_so():
    today = date(2026, 12, 2)
    rows, note = inputs.project_dividends(quarterly(date(2026, 11, 10)), [], "2027-06-18", today)
    assert note is None
    assert [r["date"] for r in rows] == ["2027-02-09", "2027-05-11"]
    assert all(r["estimated"] and not r["declared"] and r["amount"] == 0.26 for r in rows)
    # A declared date is used as given and the rhythm continues from it.
    rows, _ = inputs.project_dividends(
        quarterly(date(2026, 11, 10)), [{"date": "2027-02-06", "dividend": 0.27, "estimated": False}],
        "2027-06-18", today)
    assert rows[0] == {"date": "2027-02-06", "amount": 0.27, "estimated": False, "declared": True}
    assert rows[1]["date"] == "2027-05-08"


def test_stopped_or_absent_dividends_are_not_invented():
    today = date(2026, 12, 2)
    rows, note = inputs.project_dividends(quarterly(date(2025, 6, 1)), [], "2027-06-18", today)
    assert rows == [] and "stopped" in note
    rows, note = inputs.project_dividends([], [], "2027-06-18", today)
    assert rows == [] and "No dividend" in note


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(options, "_american_iv_cache", TTLCache(ttl=300, maxsize=10))
    app = FastAPI()
    app.include_router(options.router)
    with TestClient(app) as c:
        yield c


def test_endpoint_prices_quoted_contracts_and_refuses_index_options(client, monkeypatch):
    expiry = (datetime.now(tz=inputs.NY).date() + timedelta(days=30)).isoformat()
    t = inputs.time_to_expiry(expiry)
    rate = np.log1p(0.04)
    m = am.Market(spot=100, rate=rate, time_years=t)
    strikes = np.arange(80.0, 121.0, 2.5)

    def quotes(is_call):
        px = reference(m, 0.0, strikes, np.full(strikes.shape, is_call), 0.45)
        return [{"strike": float(k), "bid": round(p - 0.02, 4), "ask": round(p + 0.02, 4),
                 "contractSymbol": f"T{k}"} for k, p in zip(strikes, px)]

    calls, puts = quotes(True), quotes(False)
    calls.append({"strike": 125.0, "bid": 0.0, "ask": 0.05})  # unquoted: not priced
    monkeypatch.setattr(options, "get_options_chain", lambda symbol, expiry=None: {
        "expiry": expiry, "spot": 100.0, "calls": calls, "puts": puts,
        "freshness": {"fetched_at": "x"}})
    import risk_free
    from routers import stock
    monkeypatch.setattr(risk_free, "short_rate", lambda ccy="USD": {"rate": 0.04, "source": "test", "series": "T", "as_of": None})
    monkeypatch.setattr(stock, "stock_dividends", lambda symbol: {"dividends": [], "upcomingDividends": []})

    res = client.get(f"/api/options/TEST/american-iv?expiry={expiry}")
    assert res.status_code == 200
    body = res.json()
    assert body["model"] == "crr_american"
    assert body["residualYield"] == pytest.approx(0.0, abs=5e-3)
    assert len(body["contracts"]) == 2 * len(strikes)
    near = [c for c in body["contracts"] if 90 <= c["strike"] <= 110]
    assert all(c["ivMid"] == pytest.approx(0.45, abs=3e-3) for c in near)
    assert all(c["ivBid"] < c["ivMid"] < c["ivAsk"] for c in near)
    assert client.get(f"/api/options/^SPX/american-iv?expiry={expiry}").status_code == 422
