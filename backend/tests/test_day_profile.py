"""day_profile.py — the session volume profile behind DEPTH → VOL BY PRICE · DAY."""

import time

import numpy as np
import pandas as pd
import pytest

import day_profile as dp


def test_spread_keeps_every_share():
    edges = np.round(np.arange(10.0, 11.01, 0.01), 2)
    lows = np.array([10.10, 10.50, 10.20])
    highs = np.array([10.30, 10.50, 10.21])   # the second is a one-price bar
    vols = np.array([2_000.0, 700.0, 50.0])
    out = dp.spread(lows, highs, vols, edges)
    assert out.sum() == pytest.approx(vols.sum())
    assert out[50] == pytest.approx(700.0)                 # one-price bar: all at 10.50
    assert out[10:30].sum() == pytest.approx(2_000.0 + 50.0)  # 10.10–10.30 even, plus the third bar
    assert out[10] == pytest.approx(100.0)                # 2000 over 20 cents


def test_value_area_grows_toward_the_heavier_side():
    vol = np.array([1, 1, 5, 20, 10, 1, 1], dtype=float)  # total 39, 70% = 27.3
    poc, lo, hi = dp.value_area(vol)
    assert poc == 3
    assert (lo, hi) == (3, 4)                              # 20 + 10 = 30 ≥ 27.3: stops there
    poc, lo, hi = dp.value_area(np.array([1, 1, 9, 20, 10, 1, 1], dtype=float))  # 70% of 43 = 30.1
    assert (lo, hi) == (2, 4)                              # 20 + 10, then the 9 a bin lower beats the 1 a bin higher


def _frame(rows):
    idx = pd.date_range("2026-12-08 09:30", periods=len(rows), freq="1min", tz="America/New_York")
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx)


def test_build_reports_poc_va_vwap():
    f = _frame([
        (54.00, 54.10, 54.00, 54.05, 1_000),
        (54.05, 54.06, 54.04, 54.05, 50_000),   # the heavy minute: POC near 54.05
        (54.05, 54.30, 54.05, 54.25, 2_000),
    ])
    p = dp.build(f)
    assert p["step"] == 0.01
    assert 54.04 <= p["poc"] <= 54.05
    assert p["val"] <= p["poc"] < p["vah"]
    assert p["total"] == 53_000
    typical = np.array([(54.10 + 54.00 + 54.05) / 3, (54.06 + 54.04 + 54.05) / 3, (54.30 + 54.05 + 54.25) / 3])
    assert p["vwap"] == pytest.approx((typical * [1_000, 50_000, 2_000]).sum() / 53_000, abs=1e-6)
    assert sum(v for _, v in p["levels"]) == pytest.approx(53_000, rel=1e-6)
    assert p["open"] == 54.0 and p["last"] == 54.25 and p["bars"] == 3


def test_build_empty_is_none():
    assert dp.build(_frame([(1, 1, 1, 1, 0)])) is None


def test_full_session_is_cheap():
    rng = np.random.default_rng(0)
    px = 100 + np.cumsum(rng.normal(0, 0.05, 960))
    f = _frame([(p, p + 0.05, p - 0.05, p, 1_000) for p in px])
    dp.build(f)
    t = time.perf_counter()
    dp.build(f)
    assert time.perf_counter() - t < 0.25   # ~ms; the time is Yahoo's answer
