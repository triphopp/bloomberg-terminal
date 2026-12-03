"""The Rust tape kernel (native/bt_native, `bt_native.tape`) against the numpy
twin in analytics/tape_flow.py (`_bars_numpy`).

Same signing (Webull side, else the tick rule carried over zero ticks) and the
same sums in the same order, so the columns are equal, not just close. The
twin's own behaviour is pinned on a hand-made tape in test_twin_by_hand, which
runs with or without the build. Loader rules are in tests/test_native_ext.py.
"""
import numpy as np
import pytest

import native_ext
from analytics import tape_flow

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")
RNG = np.random.default_rng(7)
NAMES = tape_flow.COLUMNS


def tape(n, origin, span_ms):
    t = np.sort(origin - 5_000 + RNG.integers(0, span_ms + 10_000, n)).astype(np.int64)
    # a random walk on a 1-cent grid: plenty of zero ticks
    price = np.round(100 + np.cumsum(RNG.choice([-0.01, 0.0, 0.0, 0.01], n)), 2)
    size = RNG.integers(1, 500, n).astype(np.float64)
    side = RNG.choice(np.array([0, 1, 2], dtype=np.uint8), n, p=[0.6, 0.2, 0.2])
    # prints the kernel must skip: bad price / size
    if n > 20:
        price[[3, 11]] = [np.nan, -1.0]
        size[[5, 17]] = [0.0, np.inf]
    return t, price, size, side


def as_dict(cols):
    return dict(zip(NAMES, cols))


def assert_same(a, b):
    for name in NAMES:
        np.testing.assert_array_equal(a[name], b[name], err_msg=name)


@needs_build
def test_installed_build_is_current_and_in_use():
    # Fails when native/bt_native/src changed after the last build: rebuild with
    # python backend/native/bt_native/build.py
    assert tape_flow.NATIVE_STATUS == "rust", tape_flow.NATIVE_STATUS
    assert tape_flow.engine() == "rust"
    assert _installed.SOURCE_HASH == native_ext.source_hash()


@needs_build
@pytest.mark.parametrize("n", [0, 1, 2, 50, 20_000, 300_000])
@pytest.mark.parametrize("bar_ms", [1_000, 60_000, 300_000])
def test_bars_equal_numpy(n, bar_ms):
    origin, n_bars = 1_796_000_000_000, 390 * 60_000 // bar_ms
    t, price, size, side = tape(n, origin, n_bars * bar_ms)
    rust = as_dict(_installed.tape.bars(t, price, size, side, origin, bar_ms, n_bars))
    ref = as_dict(tape_flow._bars_numpy(t, price, size, side, origin, bar_ms, n_bars))
    assert_same(rust, ref)


@needs_build
def test_wrapper_uses_either_engine_alike(monkeypatch):
    origin = 1_796_000_000_000
    t, price, size, side = tape(5000, origin, 390 * 60_000)
    rust = tape_flow.bars(t, price, size, side, origin, 60_000, 390)
    monkeypatch.setattr(tape_flow, "_native", None)
    assert tape_flow.engine() == "numpy"
    assert_same(rust, tape_flow.bars(t, price, size, side, origin, 60_000, 390))


@needs_build
def test_bad_input_is_refused():
    one = np.ones(3)
    with pytest.raises(ValueError):
        _installed.tape.bars(np.zeros(3, np.int64), one, np.ones(2), np.zeros(3, np.uint8), 0, 1000, 5)
    with pytest.raises(ValueError):
        _installed.tape.bars(np.zeros(3, np.int64), one, one, np.zeros(3, np.uint8), 0, 0, 5)


def test_twin_by_hand():
    # bar 0: B 10 @10.00 · N @10.00 (no change yet → unsigned) · N up @10.01 (tick buy)
    # bar 1: N same @10.01 (zero tick keeps buy) · S @10.00 · N same @10.00 (keeps the
    #        down tick the S print made, though S itself is quote-sided) · a print before
    #        the origin moved nothing it should not
    t = np.array([-500, 100, 200, 300, 1100, 1200, 1300, 2500], dtype=np.int64)
    price = np.array([9.99, 10.00, 10.00, 10.01, 10.01, 10.00, 10.00, 10.02])
    size = np.array([7, 10, 20, 30, 40, 50, 60, 70], dtype=float)
    side = np.array([0, 1, 0, 0, 0, 2, 0, 0], dtype=np.uint8)
    c = as_dict(tape_flow._bars_numpy(t, price, size, side, 0, 1000, 3))
    # the 9.99 before the origin makes the 10.00 B print an up tick, so the N print
    # at 10.00 after it carries a buy, not unsigned
    assert c["buyQuote"].tolist() == [10, 0, 0]
    assert c["sellQuote"].tolist() == [0, 50, 0]
    assert c["buyTick"].tolist() == [50, 40, 70]
    assert c["sellTick"].tolist() == [0, 60, 0]
    assert c["unsigned"].tolist() == [0, 0, 0]
    assert c["volume"].tolist() == [60, 150, 70]
    assert c["count"].tolist() == [3, 3, 1]
    assert c["open"].tolist() == [10.00, 10.01, 10.02]
    assert c["close"].tolist() == [10.01, 10.00, 10.02]
    assert c["high"].tolist() == [10.01, 10.01, 10.02] and c["low"].tolist() == [10.00, 10.00, 10.02]
    # without the earlier print the first N print has no tick yet
    c = as_dict(tape_flow._bars_numpy(t[1:], price[1:], size[1:], side[1:], 0, 1000, 3))
    assert c["unsigned"].tolist() == [20, 0, 0] and c["buyTick"].tolist() == [30, 40, 70]
    # empty bars: prices NaN, sums 0
    c = as_dict(tape_flow._bars_numpy(t, price, size, side, 0, 1000, 4))
    assert np.isnan(c["open"][3]) and c["count"][3] == 0 and c["volume"][3] == 0
