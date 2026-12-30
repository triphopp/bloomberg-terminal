"""A figure that could not be read says so: the dollar rate (portfolio_currency.py) and
the TAIL correlation levels (routers/tail_risk.py). Until 2026-12-27 they answered a
fixed 33.5 and NORMAL, which look like readings."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

import portfolio_currency as pc

DAY = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()


@pytest.fixture()
def yahoo(monkeypatch):
    """`yahoo["THB=X"]` = the price it answers; empty = it does not answer."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE fx_rates (date TEXT, base TEXT, quote TEXT, rate REAL)")
    prices: dict = {}

    @contextmanager
    def get_db():
        yield conn

    def fast_info(symbol):
        if symbol not in prices:
            raise TimeoutError("no answer")
        return {"last_price": prices[symbol]}

    monkeypatch.setattr(pc, "get_db", get_db)
    monkeypatch.setattr(pc.market_data, "get_fast_info", fast_info)
    monkeypatch.setattr(pc, "_last_live", None)
    pc._live_fx_cache.clear()
    prices["db"] = conn
    yield prices
    pc._live_fx_cache.clear()


def _store(yahoo, day, rate):
    yahoo["db"].execute("INSERT INTO fx_rates VALUES (?, 'USD', 'THB', ?)", (day, rate))


def test_a_live_rate_is_live(yahoo):
    yahoo["THB=X"] = 34.2
    assert pc.live_usd_thb() == 34.2
    assert pc.usd_thb_state() == {"thb_per_usd_status": "live", "thb_per_usd_as_of": None}


def test_the_inverse_quote_is_live_too(yahoo):
    yahoo["THBUSD=X"] = 0.025
    assert pc.usd_thb_quote() == (40.0, "live", None)


def test_without_yahoo_the_last_stored_rate_is_used_and_dated(yahoo):
    _store(yahoo, "2026-01-05", 31.0)
    _store(yahoo, DAY, 34.04)
    assert pc.live_usd_thb() == 34.04
    assert pc.usd_thb_state() == {"thb_per_usd_status": "last", "thb_per_usd_as_of": DAY}


def test_a_failed_pull_soon_after_a_good_one_keeps_the_live_rate(yahoo, monkeypatch):
    now = datetime.now(timezone.utc)
    _store(yahoo, DAY, 34.04)
    monkeypatch.setattr(pc, "_last_live", (now - timedelta(minutes=10), 34.3))
    assert pc.usd_thb_quote() == (34.3, "live", None)
    pc._live_fx_cache.clear()
    read = now - timedelta(hours=26)       # later than the stored close: still the newer of the two
    monkeypatch.setattr(pc, "_last_live", (read, 34.3))
    assert pc.usd_thb_quote() == (34.3, "last", read.date().isoformat())


def test_a_rate_nobody_ever_read_is_called_assumed(yahoo):
    assert pc.usd_thb_quote() == (33.5, "assumed", None)


def test_the_live_rate_comes_back_when_yahoo_does(yahoo):
    _store(yahoo, DAY, 34.04)
    assert pc.usd_thb_quote().status == "last"
    yahoo["THB=X"] = 34.5
    pc._live_fx_cache.clear()
    assert pc.usd_thb_quote() == (34.5, "live", None)


# ── TAIL correlation ──────────────────────────────────────────────────────────

def _returns(rows):
    rng = np.random.default_rng(1)
    return pd.DataFrame(rng.normal(0, .01, (rows, 4)), columns=list("ABCD"))


def test_a_correlation_level_that_was_not_computed_is_unknown(monkeypatch):
    from analytics import gaussian_hmm
    from routers import tail_risk as tr
    assert tr._compute_dcc_v1_signal(_returns(10)) == "UNKNOWN"
    assert tr._compute_dcc_v3_signal(_returns(40)) == "UNKNOWN"
    assert tr._compute_dcc_v1_signal(_returns(200)) in tr._DCC_RANK
    assert tr._compute_dcc_v3_signal(_returns(200)) in tr._DCC_RANK

    def broken(*_a, **_k):
        raise ValueError("no convergence")
    monkeypatch.setattr(gaussian_hmm, "fit", broken)
    assert tr._compute_dcc_v3_signal(_returns(200)) == "UNKNOWN"


@pytest.mark.parametrize("levels, states, reason", [
    (("NORMAL", "UNKNOWN"), ("off", "unknown"), "correlation model did not run"),
    (("SPIKE", "NORMAL"), ("on", "off"), None),
    (("UNKNOWN", "UNKNOWN"), ("unknown", "unknown"), "DCC asset download failed"),
])
def test_the_board_reads_each_level_on_its_own(levels, states, reason):
    from routers import tail_risk as tr
    out = tr._dcc_states(*levels)
    assert (out["dcc_v1"]["state"], out["dcc_hmm"]["state"]) == states
    assert out["dcc_hmm"]["reason"] == reason
