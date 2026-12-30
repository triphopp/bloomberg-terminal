"""`/surface?reach=`: the expiries past the first ten, up to the first one that far out (OPT → CONE)."""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from cache import TTLCache
from routers import options

TODAY = date(2026, 12, 18)


def _exp(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


#: SPY as saved on 2026-12-18: ten expiries end 21 days out.
SPY = [_exp(d) for d in (0, 3, 4, 5, 6, 10, 11, 12, 13, 21, 28, 35, 42, 63, 91)]


def test_ten_expiries_unless_a_reach_is_asked():
    assert options._surface_expiries(SPY, TODAY) == SPY[:10]
    assert options._surface_expiries(SPY, TODAY, 45) == SPY[:14]  # 63D is the first ≥ 45
    assert options._surface_expiries(SPY, TODAY, 42) == SPY[:13]
    assert options._surface_expiries(SPY, TODAY, 20) == SPY[:10]
    assert options._surface_expiries(SPY[:12], TODAY, 45) == SPY[:12]  # nothing further is listed
    assert options._surface_expiries(SPY[:3], TODAY, 45) == SPY[:3]
    assert options._surface_expiries([], TODAY, 45) == []


@pytest.fixture
def yahoo(monkeypatch):
    side = pd.DataFrame([{"strike": 100.0, "impliedVolatility": 0.2, "bid": 1.0, "ask": 1.1}])
    calls: list[str] = []
    fail: set[str] = set()

    def option_chain(exp):
        calls.append(exp)
        if exp in fail:
            raise RuntimeError("no answer")
        return SimpleNamespace(calls=side, puts=side)

    ticker = SimpleNamespace(options=SPY, info={"regularMarketPrice": 100.0}, option_chain=option_chain)
    monkeypatch.setattr(options.market_data, "get_ticker", lambda symbol: ticker)
    monkeypatch.setattr(options.us_session, "session_date", lambda: TODAY)
    monkeypatch.setattr(options, "_keep_chain_of", lambda symbol: None)
    monkeypatch.setattr(options, "_options_surface_cache", TTLCache(ttl=600, maxsize=10))
    return SimpleNamespace(calls=calls, fail=fail, ticker=ticker)


def test_reach_reads_only_what_the_page_lacks(yahoo):
    base = options.get_options_surface("SPY")
    assert base["expirations"] == SPY[:10] and yahoo.calls == SPY[:10]
    far = options.get_options_surface("SPY", None, 45)
    assert far["expirations"] == SPY[:14] and yahoo.calls == SPY[:14]
    # The rows both answers hold are the same rows, so ±1σ of an expiry is one number.
    assert far["surface"][: len(base["surface"])] == base["surface"]
    assert options.get_options_surface("SPY")["expirations"] == SPY[:10]
    options.get_options_surface("SPY", None, 45)
    assert len(yahoo.calls) == 14


def test_no_second_read_when_ten_expiries_go_far_enough(yahoo):
    base = options.get_options_surface("SPY")
    assert options.get_options_surface("SPY", None, 21) is base


def test_a_failed_expiry_is_left_out_and_silence_is_an_error(yahoo):
    yahoo.fail.add(SPY[12])
    assert options.get_options_surface("SPY", None, 45)["expirations"] == [*SPY[:12], SPY[13]]
    yahoo.fail.update(SPY)
    options._options_surface_cache = TTLCache(ttl=600, maxsize=10)
    base = {"expirations": SPY[:10], "surface": [], "spot": 100.0, "freshness": {"fetched_at": "x"}}
    with pytest.raises(options.HTTPException) as err:
        options._surface_to("SPY", base, 45)
    assert err.value.status_code == 502
    yahoo.ticker.options = []
    with pytest.raises(options.UpstreamRateLimited):
        options._surface_to("SPY", base, 45)


def test_a_saved_session_counts_from_its_own_day():
    import chain_store

    doc = chain_store.read_file(chain_store.scenario_path("stock-close"))
    every = chain_store.expirations(doc)
    assert options._saved_surface("TSTK", doc, "scenario", 45)["expirations"] == every[:10]
