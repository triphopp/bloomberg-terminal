"""bt_native.strikemap — a fund's strikes as levels of what it tracks. Fixed answers, worked
by hand: the kernel has no Python twin (proxy_levels.py)."""
import numpy as np
import pytest

import native_ext
import proxy_levels

kernel = native_ext.require("strikemap", proxy_levels.STRIKEMAP_KERNEL_VERSION)


def f(*x):
    return np.array(x, dtype=np.float64)


def t(*x):
    return np.array(x, dtype=np.int64)


def test_the_ratio_is_the_median_of_shared_bars_only():
    # the future trades on after the fund's last bar (4): 900 never meets a stale 20
    r = kernel.pair_ratio(t(1, 2, 3, 4, 5, 6), f(110, 111, 330, 220, 900, 900),
                          t(2, 3, 4), f(10, 30, 20), 8)
    assert r == {"ratio": 11.0, "bars": 3, "last": 4, "spread": pytest.approx(0.1 / 11)}


def test_no_shared_bar_is_none_and_bad_input_is_refused():
    assert kernel.pair_ratio(t(1), f(5), t(2), f(5), 4) is None
    assert kernel.pair_ratio(t(), f(), t(), f(), 4) is None
    with pytest.raises(ValueError, match="ascending"):
        kernel.pair_ratio(t(2, 1), f(1, 1), t(1), f(1), 4)
    with pytest.raises(ValueError, match="same length"):
        kernel.pair_ratio(t(1, 2), f(1), t(1), f(1), 4)


def test_levels_by_hand():
    out = kernel.levels(f(90, 100, 110, 130), f(0, 10, 500, 40), f(400, 10, 0, 0), 100.0, 2.0, 0.10, 2,
                        130.0, 90.0, 104.0)
    assert out == [
        {"price": 180.0, "proxyPrice": 90.0, "callOi": 0.0, "putOi": 400.0, "rank": 2,
         "callWall": False, "putWall": True, "zeroGamma": False},
        {"price": 208.0, "proxyPrice": 104.0, "callOi": 0.0, "putOi": 0.0, "rank": None,
         "callWall": False, "putWall": False, "zeroGamma": True},
        {"price": 220.0, "proxyPrice": 110.0, "callOi": 500.0, "putOi": 0.0, "rank": 1,
         "callWall": False, "putWall": False, "zeroGamma": False},
        {"price": 260.0, "proxyPrice": 130.0, "callOi": 40.0, "putOi": 0.0, "rank": None,
         "callWall": True, "putWall": False, "zeroGamma": False},
    ]


def test_levels_refuse_a_missing_price():
    for spot, ratio in ((0.0, 1.0), (100.0, 0.0), (float("nan"), 1.0)):
        with pytest.raises(ValueError, match="positive"):
            kernel.levels(f(100), f(1), f(1), spot, ratio, 0.1, 3)
    assert kernel.levels(f(), f(), f(), 100.0, 1.0, 0.1, 3) == []
