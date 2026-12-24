"""The Rust SIP kernel (native/bt_native, `bt_native.sip`) against its numpy
twins in sip_prints.py (`_sign_numpy`, `_reduce_numpy`, `_candles_numpy`, `_levels_numpy`, …).

Same rules and the same sums in the same order, so every array is equal bit for
bit, not just close. The twin's own behaviour is pinned in test_sip_prints.py,
which runs with or without the build.
"""
from datetime import date

import numpy as np
import pytest

import sip_prints as sp

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None or not hasattr(_installed, "sip"),
                                 reason="bt_native.sip not built")
DAY = date(2026, 12, 17)
START = int(sp.session_bounds(DAY)[0].timestamp() * 1e9)


def session(n, nq, seed):
    rng = np.random.default_rng(seed)
    span = 390 * 60 * 10**9
    qt = np.sort(START - 10**9 + rng.integers(0, span, nq)).astype(np.int64)
    mid = np.round(50 + np.cumsum(rng.choice([-0.01, 0.0, 0.01], nq)), 2)
    bid = np.round(mid - rng.choice([0.0, 0.01, 0.02], nq), 2)
    ask = np.round(mid + rng.choice([0.0, 0.01, 0.02], nq), 2)   # some locked
    t = np.sort(START - 2 * 10**9 + rng.integers(0, span + 4 * 10**9, n)).astype(np.int64)
    t[5:9] = t[5]                                               # equal stamps
    p = np.round(np.interp(t, qt, mid) + rng.choice([-0.02, -0.01, 0, 0.005, 0.01, 0.02], n), 3)
    s = rng.integers(1, 30_000, n).astype(np.float64)
    off = rng.random(n) < 0.45
    sweep = rng.random(n) < 0.08
    auction = np.zeros(n, bool)
    auction[[0, n // 2, n - 1]] = True
    pr = sp.Prints(t, p, s, off, sweep, auction)
    return pr, qt, bid, ask


def sign_args(pr, qt, bid, ask, prev_price, prev_sign):
    return (pr.t, pr.p, pr.auction.astype(np.uint8), qt, bid, ask, prev_price, prev_sign)


@needs_build
@pytest.mark.parametrize("seed,prev", [(1, (float("nan"), 0)), (2, (49.99, -1)), (3, (50.5, 1))])
def test_sign_equals_twin(seed, prev):
    pr, qt, bid, ask = session(20_000, 30_000, seed)
    args = sign_args(pr, qt, bid, ask, *prev)
    rs, rq, rl = _installed.sip.sign(*args)
    ns, nq, nl = sp._sign_numpy(*args)
    assert rs.dtype == np.int8 and rq.dtype == np.uint8
    np.testing.assert_array_equal(rs, ns)
    np.testing.assert_array_equal(rq, nq)
    assert int(rl) == nl


@needs_build
def test_sign_with_no_quotes_is_the_tick_rule():
    pr, _, _, _ = session(500, 10, 4)
    e = np.empty(0)
    args = sign_args(pr, e.astype(np.int64), e, e, float("nan"), 0)
    rs, rq, _ = _installed.sip.sign(*args)
    ns, nq, _ = sp._sign_numpy(*args)
    np.testing.assert_array_equal(rs, ns)
    assert not rq.any() and not nq.any()


@needs_build
@pytest.mark.parametrize("seed,tick", [(5, 0.01), (6, 0.001), (7, 0.05)])
def test_reduce_equals_twin(seed, tick):
    pr, qt, bid, ask = session(40_000, 40_000, seed)
    side, q, _ = sp._sign_numpy(*sign_args(pr, qt, bid, ask, float("nan"), 0))
    args = (pr.t, pr.p, pr.s, pr.off.astype(np.uint8), pr.sweep.astype(np.uint8), side, q, START, tick)
    r = _installed.sip.reduce(*args, sp.SESSION_MINUTES, sp.BLOCK_KEEP, sp.SWEEP_KEEP, sp.SWEEP_GAP_NS)
    n = sp._reduce_numpy(*args)
    np.testing.assert_array_equal(r["grid_minute"], n["grid_minute"])
    np.testing.assert_array_equal(r["grid_k"], n["grid_k"])
    for c in sp.GRID_COLS:
        np.testing.assert_array_equal(r[f"grid_{c}"], n["grid"][c], err_msg=c)
    np.testing.assert_array_equal(r["bar_minute"], n["bar_minute"])
    for c in sp.BAR_COLS:
        np.testing.assert_array_equal(r[f"bar_{c}"], n["bars"][c], err_msg=c)
    for c in sp.BLOCK_COLS:
        np.testing.assert_array_equal(r[f"block_{c}"].astype(n["blocks"][c].dtype), n["blocks"][c], err_msg=c)
    for c in sp.SWEEP_COLS:
        np.testing.assert_array_equal(r[f"sweep_{c}"], n["sweeps"][c], err_msg=c)
    assert len(n["sweeps"]["t"]) > 0 and len(n["blocks"]["t"]) > 0


@needs_build
def test_reduce_of_nothing():
    e = np.empty(0)
    r = _installed.sip.reduce(e.astype(np.int64), e, e, e.astype(np.uint8), e.astype(np.uint8),
                              e.astype(np.int8), e.astype(np.uint8), START, 0.01,
                              sp.SESSION_MINUTES, sp.BLOCK_KEEP, sp.SWEEP_KEEP, sp.SWEEP_GAP_NS)
    assert len(r["bar_minute"]) == 0 and len(r["grid_k"]) == 0


def test_module_uses_the_kernel_when_built():
    assert sp.engine() == ("rust" if _installed is not None and hasattr(_installed, "sip") else "numpy")


def _session_obj(seed):
    pr, qt, bid, ask = session(30_000, 30_000, seed)
    side, q, _ = sp._sign_numpy(*sign_args(pr, qt, bid, ask, float("nan"), 0))
    sess = sp.Session("TEST", DAY, 0.01, START, True)
    sp.merge(sess, sp._reduce_numpy(pr.t, pr.p, pr.s, pr.off.astype(np.uint8), pr.sweep.astype(np.uint8),
                                    side, q, START, 0.01))
    return sess


def _fractional(sess, seed):
    """Sizes with a fraction (they exist), so the order of a sum shows in its last bits."""
    rng = np.random.default_rng(seed)
    for part in (sess.bars, sess.grid):
        for c in part:
            if c not in ("open", "high", "low", "close", "prints"):
                part[c] = part[c] * rng.uniform(0.3, 1.7, len(part[c]))
    sess.mid = np.where(rng.random(sp.SESSION_MINUTES) < 0.1, np.nan, rng.normal(50, 1, sp.SESSION_MINUTES))
    return sess


def _twin_of(monkeypatch, call):
    """The same call through the kernel and through the twin."""
    rust = call()
    with monkeypatch.context() as m:
        m.setattr(sp, "_native", None)
        return rust, call()


@needs_build
@pytest.mark.parametrize("m", [1, 2, 5, 15, 60])
def test_candles_and_levels_equal_twin(m, monkeypatch):
    sess = _fractional(_session_obj(20 + m), m)
    keep = sess.bar_minute % 7 != 3                          # minutes without a print
    sess.bar_minute, sess.bars = sess.bar_minute[keep], {c: v[keep] for c, v in sess.bars.items()}
    assert sp._native is not None
    (ri, rc), (ni, nc) = _twin_of(monkeypatch, lambda: sp._candle_cols(sess, m))
    np.testing.assert_array_equal(ri, ni)
    assert len(rc) == len(nc) == len(sp.CANDLE_COLS)
    for name, a, b in zip(sp.CANDLE_COLS, rc, nc):
        np.testing.assert_array_equal(a, b, err_msg=name)
    for from_min, step in ((0, 0.01), (0, 0.05), (387, 0.02), (391, 0.1)):
        (ri, rc), (ni, nc) = _twin_of(monkeypatch, lambda: sp._level_cols(sess, from_min // m * m, m, step))
        np.testing.assert_array_equal(ri, ni)
        assert len(rc) == len(nc) == len(sp.LEVEL_IN) + 2
        for a, b in zip(rc, nc):
            np.testing.assert_array_equal(a, b)
    empty = sp.Session("TEST", DAY, 0.01, START, False)
    sp.merge(empty, sp._reduce_numpy(*[np.empty(0, t) for t in (np.int64, float, float, np.uint8, np.uint8, np.int8, np.uint8)],
                                     START, 0.01))
    for call in (lambda: sp._candle_cols(empty, m), lambda: sp._level_cols(empty, 0, m, 0.01)):
        for ids, cols in _twin_of(monkeypatch, call):
            assert len(ids) == 0 and all(len(c) == 0 for c in cols)


def _stray_session():
    """100.00–100.05 on the exchanges for ten minutes, and off-exchange reports elsewhere."""
    rows = []                                                       # minute, price, size, off
    for m in range(10):
        rows += [(m, 100.0 + c / 100, 100.0, False) for c in range(6)]
        rows.append((m, 100.02, 50.0, True))
    rows += [(3, 105.0, 7.0, True), (4, 97.0, 5.0, True),           # far away: strays
             (5, 100.08, 9.0, True),                                # 3 ticks above the market: a trade
             (6, 101.0, 11.0, False),                               # far, but on an exchange: a trade
             (12, 103.0, 3.0, True)]                                # alone, no exchange print around it
    rows.sort(key=lambda r: r[0])
    minute = np.array([r[0] for r in rows], np.int64)
    t = START + minute * 60 * 10**9 + np.arange(len(rows), dtype=np.int64) * 10**6
    p, s = np.array([r[1] for r in rows]), np.array([r[2] for r in rows])
    off, none = np.array([r[3] for r in rows]), np.zeros(len(rows), np.uint8)
    sess = sp.Session("TEST", DAY, 0.01, START, False)
    sp.merge(sess, sp._reduce_numpy(t.astype(np.int64), p, s, off.astype(np.uint8), none,
                                    np.ones(len(rows), np.int8), none, START, 0.01))
    return sess


@pytest.mark.parametrize("engine", ["installed", "numpy"])
def test_strays_leave_the_candle_and_trades_stay(engine, monkeypatch):
    if engine == "numpy":
        monkeypatch.setattr(sp, "_native", None)
    sess = _stray_session()
    c = {x["cid"]: x for x in sp.candles([sp.without_strays(sess)], 1)}
    assert (c[3]["low"], c[3]["high"], c[3]["close"]) == (100.0, 100.05, 100.05)   # the stray came last
    assert (c[4]["low"], c[4]["high"], c[4]["close"]) == (100.0, 100.05, 100.0)
    assert c[5]["high"] == 100.08
    assert c[6]["high"] == 101.0
    assert c[12]["high"] == 103.0
    assert c[3]["volume"] == 657.0                                  # every share still counts
    levels = {x["openTime"]: x["levels"] for x in sp.footprint([sess], 1, 300, 12)["candles"]}
    at3 = levels[int(sp.wall_ms(DAY, 3))]
    assert max(lv["priceHigh"] for lv in at3) < 100.2
    assert sess.bars["high"].max() == 105.0                         # what is stored is not touched


@needs_build
@pytest.mark.parametrize("seed", [41, 42, 43])
def test_clean_equals_twin(seed, monkeypatch):
    sess = _session_obj(seed)
    rng = np.random.default_rng(seed)
    only_off = rng.random(len(sess.grid_k)) < 0.2                   # rows no exchange traded at, some far away
    sess.grid["off"] = np.where(only_off, sess.grid["buy"] + sess.grid["sell"] + sess.grid["neutral"], 0.0)
    lone = np.isin(sess.grid_minute, [50, 51, 52, 53])              # minutes with no exchange print around
    sess.grid["off"][lone] = (sess.grid["buy"] + sess.grid["sell"] + sess.grid["neutral"])[lone]
    # The top row of some minutes and the bottom row of others go far from the market.
    last = np.flatnonzero(np.diff(sess.grid_minute, append=-1))
    first = np.r_[0, last[:-1] + 1]
    total = sess.grid["buy"] + sess.grid["sell"] + sess.grid["neutral"]
    for rows, jump in ((last[::5], 400), (first[2::7], -400)):
        sess.grid_k[rows] += jump
        sess.grid["off"][rows] = total[rows]
        sess.bars["high" if jump > 0 else "low"][np.searchsorted(sess.bar_minute, sess.grid_minute[rows])] = sess.grid_k[rows] * 0.01
    a, b = _twin_of(monkeypatch, lambda: sp.without_strays(sess))
    assert 0 < len(a.grid_k) < len(sess.grid_k)
    np.testing.assert_array_equal(a.grid_k, b.grid_k)
    for c in ("open", "high", "low", "close"):
        np.testing.assert_array_equal(a.bars[c], b.bars[c], err_msg=c)
    assert (a.bars["low"] <= a.bars["high"]).all()


def test_footprint_adds_up_and_its_tail_is_its_end(monkeypatch):
    """Runs with or without the build."""
    sess = _session_obj(31)
    whole = sp.footprint([sess], 5, 300, 12)
    assert [c["openTime"] for c in whole["candles"]] == sorted({c["openTime"] for c in whole["candles"]})
    assert sum(c["volume"] for c in whole["candles"]) == sess.bars["volume"].sum()
    for c in whole["candles"]:
        assert sum(lv["buyVol"] for lv in c["levels"]) == pytest.approx(c["totalBuyVol"])
        assert sum(lv["offVol"] for lv in c["levels"]) == pytest.approx(c["offVol"])
        # every share is on a level: what the volume profile adds up is the candle's volume
        assert sum(lv["buyVol"] + lv["sellVol"] + lv["neutralVol"] for lv in c["levels"]) == pytest.approx(c["volume"])
        lows = [lv["priceLow"] for lv in c["levels"]]
        assert lows == sorted(set(lows)) and lows[0] <= c["low"] + 1e-9 and c["high"] < c["levels"][-1]["priceHigh"] + 1e-9
    tail = sp.footprint([sess], 5, 300, 12, tail=3)
    assert tail == {"step": whole["step"], "candles": whole["candles"][-3:]}
    monkeypatch.setattr(sp, "_native", None)
    assert sp.footprint([sess], 5, 300, 12) == whole


@needs_build
def test_candle_kernel_refuses_what_it_cannot_read():
    sess = _session_obj(32)
    minute = np.ascontiguousarray(sess.bar_minute, np.int16)
    cols = [np.ascontiguousarray(sess.bars[c], np.float64) for c in sp.CANDLE_IN]
    for bad in ((minute[::-1].copy(), cols, sess.mid, 5), (minute, cols[:-1], sess.mid, 5),
                (minute, cols, sess.mid[:100].copy(), 5), (minute, cols, sess.mid, 0)):
        with pytest.raises(ValueError):
            _installed.sip.candles(*bad)


@needs_build
@pytest.mark.parametrize("bar_s", [60, 300, 1800])
def test_tape_bars_equal_twin(bar_s):
    from analytics import tape_flow

    sess = _session_obj(11)
    m, n = bar_s // 60, 390 * 60 // bar_s
    cols = [np.ascontiguousarray(sess.bars[c], np.float64) for c in tape_flow._SIP_COLS]
    minute = np.ascontiguousarray(sess.bar_minute, np.int16)
    rust = _installed.sip.tape_bars(minute, *cols, m, n)
    twin = tape_flow._sip_tape_bars_numpy(minute, cols, m, n)
    for name, a, b in zip(tape_flow.COLUMNS, rust, twin):
        np.testing.assert_array_equal(a, b, err_msg=name)


def test_sip_tape_bars_add_up():
    """Runs with or without the build: the tape columns account for every share."""
    from analytics import tape_flow

    sess = _session_obj(12)
    c = tape_flow.sip_bars(sess, 300)
    total = c["buyQuote"] + c["sellQuote"] + c["buyTick"] + c["sellTick"] + c["unsigned"]
    np.testing.assert_allclose(total, c["volume"])
    assert c["volume"].sum() == sess.bars["volume"].sum()
    assert c["count"].sum() == sess.bars["prints"].sum()
    with pytest.raises(ValueError):
        tape_flow.sip_bars(sess, 30)


def test_sip_day_bars_keep_the_recorders_gex_and_have_no_holes(monkeypatch):
    from analytics import tape_flow

    sess = _session_obj(13)
    monkeypatch.setattr(sp, "sessions", lambda sym, days: ([sess], {"pending": 0}))
    monkeypatch.setattr(tape_flow.tape_store, "read_meta",
                        lambda s, d: {"gex": [{"net": 5.0, "spot": 50.0}], "holes": [[1, 2]]})
    monkeypatch.setattr(tape_flow.tape_store, "days", lambda s: [DAY.isoformat(), "2026-12-16"])
    db = tape_flow.day_bars("TEST", DAY.isoformat(), 60, "sip")
    assert db.meta["holes"] == [] and db.meta["gex"][0]["net"] == 5.0 and db.meta["source"] == "sip"
    assert db.covered.all()
    assert tape_flow.days("TEST", "sip") == [DAY.isoformat()]        # 12-16 not held → left out
    monkeypatch.setattr(tape_flow.tape_store, "print_days", lambda s: ["2026-12-16"])
    assert tape_flow.days("TEST", "webull") == ["2026-12-16"]          # what the recorder left
    sess.complete, sess.until_ns = False, START + 100 * 60 * 10**9
    db = tape_flow.day_bars("TEST", DAY.isoformat(), 60, "sip")
    assert db.covered.sum() == 100                                     # bars after the pull are not covered


@pytest.mark.parametrize("seed", [1, 2])
def test_minute_mids_equal_twin(seed):
    rng = np.random.default_rng(seed)
    start = 1_766_000_000_000_000_000
    qt = np.sort(start - 30_000_000_000 + rng.integers(0, 390 * 60_000_000_000, 5000)).astype(np.int64)
    bid = 100 + rng.normal(0, 0.5, 5000)
    ask = bid + rng.choice([0.01, 0.02, 0.0, -0.01], 5000, p=[0.6, 0.3, 0.05, 0.05])
    bid[::97] = 0.0
    for lo, hi in ((0, 390), (17, 120), (389, 390), (5, 5)):
        twin = sp._minute_mids_numpy(qt, bid, ask, start, lo, hi)
        np.testing.assert_array_equal(sp.minute_mids(qt, bid, ask, start, lo, hi), twin)
        assert len(twin) == hi - lo
    one = sp._minute_mids_numpy(np.array([start + 10], np.int64), np.array([10.0]), np.array([10.02]), start, 0, 2)
    assert one[0] == pytest.approx(10.01) and one[1] == pytest.approx(10.01)
    none = sp._minute_mids_numpy(np.array([start + 61_000_000_000], np.int64), np.array([10.0]), np.array([10.02]), start, 0, 2)
    assert np.isnan(none[0]) and none[1] == pytest.approx(10.01)
