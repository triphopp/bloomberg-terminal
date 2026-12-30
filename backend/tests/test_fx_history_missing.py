"""A missing exchange rate is never read as "one currency, nothing to convert".

Until 2026-12-28 `price_frames.fx_close` answered None for both. With THB=X not answering, a
dollar holding's sigma, the index return and the benchmark came out in dollars under a
baht label, and nothing was logged."""
import logging
import sqlite3
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest

import book_summary
import risk_inputs
import nav_history
import price_frames
import risk_snapshots
from routers import risk


@pytest.fixture
def world(monkeypatch):
    """Prices answer, exchange rates do not; `keep()` puts rates into fx_rates."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("CREATE TABLE fx_rates (date TEXT, base TEXT, quote TEXT, rate REAL)")
    idx = pd.bdate_range(end=pd.Timestamp.utcnow().tz_localize(None).normalize(), periods=300)
    rng = np.random.default_rng(3)
    closes = pd.DataFrame({
        "US": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))),
        "TH.BK": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))),
        "SPY": np.full(300, 100.0),
    }, index=idx)

    class World:
        frame = closes
        days = idx
        rates = pd.Series(np.linspace(30.0, 33.0, 300), index=idx)

        def keep(self, series):
            conn.executemany("INSERT INTO fx_rates VALUES (?, 'USD', 'THB', ?)",
                             [(d.strftime("%Y-%m-%d"), float(v)) for d, v in series.items()])

    w = World()

    @contextmanager
    def db():
        yield conn

    monkeypatch.setattr(price_frames, "get_db", db)
    monkeypatch.setattr(price_frames, "fetch_close_frame",
                        lambda syms, days=252: w.frame[[c for c in w.frame.columns if c in syms]])
    yield w
    conn.close()


def test_kept_rates_stand_in_and_give_the_same_figures(world, caplog):
    world.keep(world.rates)
    with caplog.at_level(logging.WARNING):
        kept, excluded = price_frames.aligned_returns(["US"], 252, ccy_map={"US": "USD"}, base_currency="THB")
        spy = price_frames.index_return("SPY", str(world.days[0].date()), "THB")
    world.frame = world.frame.assign(**{"THB=X": world.rates})
    live, _ = price_frames.aligned_returns(["US"], 252, ccy_map={"US": "USD"}, base_currency="THB")
    assert excluded == []
    assert np.allclose(kept["US"], live["US"])
    assert spy["cumulative_pct"] == pytest.approx(10.0, abs=0.01)     # flat in USD, 33/30 in THB
    assert "kept rates are used" in caplog.text


def test_no_rate_at_all_gives_no_figure_and_says_so(world, caplog):
    with caplog.at_level(logging.WARNING):
        with pytest.raises(price_frames.FxHistoryMissing):
            price_frames.fx_close("USD", "THB", 252)
        rets, excluded = price_frames.aligned_returns(
            ["US", "TH.BK"], 252, ccy_map={"US": "USD", "TH.BK": "THB"}, base_currency="THB")
    assert rets.empty                                  # the baht holding does not take the whole weight
    assert [(e["symbol"], e["reason"]) for e in excluded] == [("US", "no USD/THB rate")]
    assert price_frames.index_return("SPY", str(world.days[0].date()), "THB") is None
    assert "figures that need it are left out" in caplog.text


def test_a_book_in_one_currency_needs_no_rate(world):
    rets, excluded = price_frames.aligned_returns(["TH.BK"], 252, ccy_map={"TH.BK": "THB"}, base_currency="THB")
    assert not rets.empty and excluded == []
    assert price_frames.fx_close("USDT", "USD", 252) is None


@pytest.mark.parametrize("rates", ["old", "few"])
def test_rates_that_stopped_or_a_handful_do_not_count(world, rates):
    world.keep(world.rates[:-30] if rates == "old" else world.rates[-5:])
    with pytest.raises(price_frames.FxHistoryMissing):
        price_frames.fx_close("USD", "THB", 252)


def test_one_leg_missing_is_not_the_other_leg(world):
    """JPY → THB with JPY=X missing used to answer USD → THB."""
    world.frame = world.frame.assign(**{"THB=X": world.rates})
    with pytest.raises(price_frames.FxHistoryMissing):
        price_frames.fx_close("JPY", "THB", 252)


def test_the_index_line_is_left_out_with_its_reason(world, monkeypatch):
    days = world.days[-40:]
    rows = [{"snapshot_date": d.strftime("%Y-%m-%d"), "nav_with_cash": 1000.0 + i, "invested_capital": 1000.0,
             "invested_before_day": 1000.0, "cash_adjustment": 0.0, "source": "live", "basis": "observed"}
            for i, d in enumerate(days)]
    monkeypatch.setattr(nav_history, "history", lambda *a, **k: rows)
    monkeypatch.setattr(nav_history, "_benchmark_closes", lambda *a: (world.frame["SPY"], None))
    out = nav_history.index("acc", 365, "SPY", "THB", "observed")
    assert (out["benchmark_available"], out["bench_pct"], out["excess_pct"]) == (False, None, None)
    assert "USD/THB" in out["note"]


def test_an_empty_risk_result_carries_why_and_is_not_filed(world, monkeypatch):
    pos = {"id": "1", "symbol": "US", "resolved_symbol": "US", "currency": "USD", "account_id": "a",
           "volume": 10, "price_entry": 90.0, "current_price": 100.0, "date_entry": "2026-01-05"}
    filed = []
    monkeypatch.setattr(risk_inputs, "open_positions_priced", lambda acc: [pos])
    monkeypatch.setattr(risk_inputs, "extras", lambda *a: (0.0, []))
    monkeypatch.setattr(book_summary, "summary", lambda **k: {})
    monkeypatch.setattr(risk_snapshots, "market_regime", lambda: {})
    monkeypatch.setattr(risk_snapshots, "save", lambda *a, **k: filed.append(a))
    out = risk.get_risk_metrics("a", 0.95, 252, "THB")
    assert out["assets"] == [] and filed == []
    assert out["excluded_symbols"][0]["reason"] == "no USD/THB rate"
