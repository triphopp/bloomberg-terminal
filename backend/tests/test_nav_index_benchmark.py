"""The index line of GET /nav-index when Yahoo sends too few daily bars (2026-12-27).

^SET.BK comes with ONE daily bar for every range. The line was missing, and where the
curve ran past that bar's date (a weekend) the bar was carried forward: the index read
+0.0 % for the year and the whole portfolio return was called excess."""
import sqlite3
from contextlib import contextmanager

import pandas as pd
import pytest

import api_schemas
import history_fallback as hf
import market_snapshots
import nav_history
import price_bars
import price_frames
from routers import performance

SYM = "^SET.BK"
START, END = "2026-01-01", "2026-12-27"          # a Sunday: past the last Thai session
SESSIONS = pd.bdate_range("2025-12-01", "2026-12-25")


def _nav_rows():
    return [{"snapshot_date": d.strftime("%Y-%m-%d"), "nav_with_cash": 1000.0 + i, "invested_capital": 1000.0,
             "invested_before_day": 1000.0, "cash_adjustment": 0.0, "source": "live", "basis": "observed"}
            for i, d in enumerate(pd.date_range(START, END))]


def _hourly(days=SESSIONS, first=1000.0, step=1.0):
    idx, rows = [], []
    for n, d in enumerate(days):
        for h in (10, 14, 16):
            idx.append(pd.Timestamp(f"{d.date()} {h}:00", tz="Asia/Bangkok"))
            c = first + step * n + (0 if h == 16 else 50)      # only the last hour is the close
            rows.append({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


def _one_bar(close=1467.69):
    return pd.DataFrame([dict.fromkeys(hf.OHLCV, close)],
                        index=pd.DatetimeIndex([pd.Timestamp("2026-12-25", tz="Asia/Bangkok")]))


@pytest.fixture
def yahoo(monkeypatch):
    """frame = the bulk download; daily / hourly = the per-symbol history (None = it fails)."""
    state = {"frame": pd.DataFrame({SYM: [1467.69]}, index=pd.DatetimeIndex(["2026-12-25"])),
             "daily": _one_bar(), "hourly": _hourly(), "calls": []}

    def history(sym, period, interval, **kw):
        state["calls"].append((sym, interval))
        out = state["hourly" if interval == "1h" else "daily"]
        if out is None:
            raise RuntimeError("Yahoo is down")
        return out

    conn = sqlite3.connect(":memory:")                          # never this machine's own closes
    conn.execute("CREATE TABLE price_bars_daily (symbol TEXT, date TEXT, close REAL, source TEXT, fetched_at TEXT, "
                 "PRIMARY KEY (symbol, date))")

    @contextmanager
    def own_db():
        yield conn

    monkeypatch.setattr(nav_history, "get_db", own_db)
    monkeypatch.setattr(nav_history, "history", lambda *a, **k: _nav_rows())
    monkeypatch.setattr(price_frames, "fetch_close_frame", lambda syms, days: state["frame"])
    monkeypatch.setattr(market_snapshots, "get_history", history)
    return state


def _index():
    return nav_history.index("acc", 365, SYM, "THB", "observed")


def test_one_daily_bar_is_rebuilt_from_hourly_bars(yahoo):
    out = _index()
    closes = {d.date().isoformat(): 1000.0 + n for n, d in enumerate(SESSIONS)}
    closes["2026-12-25"] = 1467.69                              # Yahoo's own bar is kept
    want = round(1467.69 / closes["2026-01-01"] * 100 - 100, 2)
    assert (out["benchmark_available"], out["benchmark_resampled_from"]) == (True, "1h")
    assert out["bench_pct"] == want
    assert out["excess_pct"] == round(out["port_twr_pct"] - want, 2)
    by_day = {p["date"]: p["bench_index"] for p in out["points"]}
    assert by_day[START] == 100
    assert by_day["2026-06-15"] == round(closes["2026-06-15"] / closes["2026-01-01"] * 100, 3)
    assert by_day[END] == by_day["2026-12-25"]                  # the weekend holds Friday's close


@pytest.mark.parametrize("hourly", [None, _hourly(SESSIONS[-3:])], ids=["down", "three days"])
def test_a_bar_or_two_is_no_benchmark_never_zero_percent(yahoo, hourly):
    yahoo["hourly"] = hourly
    out = _index()
    assert out["benchmark_available"] is False
    assert out["bench_pct"] is None and out["excess_pct"] is None and out["benchmark_resampled_from"] is None
    assert all(p["bench_index"] is None for p in out["points"])
    assert out["port_twr_pct"] is not None                      # the portfolio line stays


def test_closes_older_than_yahoo_still_keeps_come_from_our_own(yahoo):
    """Hourly bars reach back ~730 sessions, a day less every day (2027-01-01)."""
    whole = _index()
    yahoo["hourly"] = _hourly(SESSIONS[60:], first=1060.0)
    later = _index()
    assert later["benchmark_available"] and later["bench_pct"] == whole["bench_pct"]
    assert later["points"] == whole["points"]


def test_an_unfinished_session_is_not_kept_and_a_kept_close_not_replaced(yahoo):
    _index()
    with nav_history.get_db() as conn:
        kept = dict(price_bars.closes_for(conn, [SYM], "")[SYM])
        again = price_bars.keep_closes(conn, SYM, [(d, 1.0) for d in kept], price_bars.SOURCE_HOURLY)
        assert again == 0 and dict(price_bars.closes_for(conn, [SYM], "")[SYM]) == kept
    assert "2026-12-25" not in kept and kept["2026-12-24"] == 1000.0 + len(SESSIONS) - 2


def test_hourly_bars_answer_when_the_daily_request_fails(yahoo):
    yahoo["daily"], yahoo["frame"] = None, pd.DataFrame()
    assert _index()["benchmark_resampled_from"] == "1h"


def test_a_whole_series_is_used_as_it_is(yahoo):
    yahoo["frame"] = pd.DataFrame({SYM: range(1000, 1000 + len(SESSIONS))}, index=SESSIONS, dtype=float)
    out = _index()
    assert out["benchmark_available"] and out["benchmark_resampled_from"] is None
    assert yahoo["calls"] == []                                 # no second request


def test_covers_needs_both_ends_and_enough_days():
    s = pd.Series(1.0, index=SESSIONS)
    assert hf.covers(s, START, END)
    assert not hf.covers(s[s.index >= "2026-03-01"], START, END)       # starts later than the book
    assert not hf.covers(s[s.index <= "2026-07-17"], START, END)       # stopped months ago
    assert not hf.covers(s.iloc[[20, 21, -2, -1]], START, END)         # both ends, nothing between
    assert not hf.covers(s.iloc[-1:], "2026-12-25", END)
    assert hf.covers(s, "2026-12-24", END)                             # a book three days old


@pytest.mark.parametrize("benchmark", [SYM, ""])
def test_the_answer_matches_its_model(yahoo, benchmark):
    out = nav_history.index("acc", 365, benchmark, "THB", "observed")
    assert api_schemas.NavIndexOut.model_validate(out).points


def test_no_curve_matches_its_model(yahoo, monkeypatch):
    monkeypatch.setattr(nav_history, "history", lambda *a, **k: [])
    assert api_schemas.NavIndexOut.model_validate(_index()).note


def test_the_route_documents_its_model():
    route = next(r for r in performance.router.routes if r.path.endswith("/nav-index"))
    assert route.responses[200]["model"] is api_schemas.NavIndexOut
