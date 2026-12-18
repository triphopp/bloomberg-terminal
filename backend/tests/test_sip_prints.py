"""sip_prints.py (SIP prints → signed, reduced sessions) and routers/orderflow.py.

No network: Alpaca pages are faked. The numbers are checked against plain loops
over the same prints, so a vectorised shortcut can never drift from the meaning.
"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import alpaca_client
import sip_prints as sp
from routers import orderflow

DAY = date(2026, 12, 17)  # a Thursday; 09:30 ET = 14:30 UTC
OPEN = datetime(2026, 12, 17, 14, 30, tzinfo=timezone.utc)


def _ts(sec: float) -> str:
    t = OPEN + timedelta(seconds=sec)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f") + "000Z"


def _trade(sec, p, s, x="Q", c=("@",), **kw):
    return {"t": _ts(sec), "p": p, "s": s, "x": x, "c": list(c), "z": "C", **kw}


def _quote(sec, bp, ap):
    return {"t": _ts(sec), "bp": bp, "ap": ap, "bs": 1, "as": 1}


# ── Parsing ────────────────────────────────────────────────────────────────────

def test_drops_prints_that_are_not_a_price_at_that_moment():
    rows = [
        _trade(1, 10.0, 100),
        _trade(2, 10.0, 100, c=("@", "W")),          # average price
        _trade(3, 10.0, 100, c=("@", "4")),          # derivatively priced
        _trade(4, 10.0, 100, c=("@", "Z")),          # out of sequence
        _trade(5, 10.0, 100, u="canceled"),
        _trade(6, 10.0, 100, u="corrected"),          # the corrected print stays
        _trade(7, 10.0, 100, c=("@", "I")),           # odd lot stays
    ]
    pr = sp.parse_trades(rows)
    assert len(pr.t) == 3 and pr.dropped == 4


def test_marks_off_exchange_sweeps_and_auctions():
    pr = sp.parse_trades([_trade(1, 10, 1, x="D"), _trade(2, 10, 1, c=("F",)), _trade(3, 10, 1, c=("O",))])
    assert pr.off.tolist() == [True, False, False]
    assert pr.sweep.tolist() == [False, True, False]
    assert pr.auction.tolist() == [False, False, True]


def test_end_is_exclusive():
    pr = sp.parse_trades([_trade(59.9, 10, 1), _trade(60, 10, 1)], end_ns=int((OPEN + timedelta(seconds=60)).timestamp() * 1e9))
    assert len(pr.t) == 1


# ── Signing ────────────────────────────────────────────────────────────────────

def test_quote_rule_then_tick_rule_at_the_midpoint():
    qt, bid, ask = sp.parse_quotes([_quote(0, 10.00, 10.02)])
    pr = sp.parse_trades([
        _trade(1, 10.02, 1),   # at the offer → buy
        _trade(2, 10.00, 1),   # at the bid → sell
        _trade(3, 10.015, 1),  # above mid → buy
        _trade(4, 10.005, 1),  # below mid → sell
        _trade(5, 10.01, 1),   # at mid, price up from 10.005 → buy (tick rule)
        _trade(6, 10.01, 1),   # at mid, no change → last change was up → buy
    ])
    assert sp.sign(pr, qt, bid, ask).tolist() == [1, -1, 1, -1, 1, 1]


def test_quote_must_come_before_the_print():
    qt, bid, ask = sp.parse_quotes([_quote(2, 10.00, 10.02)])
    pr = sp.parse_trades([_trade(1, 10.02, 1), _trade(1.5, 10.00, 1)])
    # no quote yet: the first print has no change (0), the second ticks down
    assert sp.sign(pr, qt, bid, ask).tolist() == [0, -1]


def test_auction_prints_are_unsigned_and_crossed_quotes_are_ignored():
    qt, bid, ask = sp.parse_quotes([_quote(0, 10.05, 10.00), _quote(0.5, 10.00, 10.02)])
    assert len(qt) == 1  # the crossed quote is dropped
    pr = sp.parse_trades([_trade(1, 10.02, 1, c=("O",)), _trade(2, 10.02, 1)])
    assert sp.sign(pr, qt, bid, ask).tolist() == [0, 1]


def test_tick_rule_carries_the_previous_part():
    signs = sp.tick_signs(np.array([10.0, 10.0, 9.9]), prev_price=9.0, prev_sign=-1)
    assert signs.tolist() == [1, 1, -1]
    assert sp.tick_signs(np.array([10.0]), prev_price=10.0, prev_sign=-1).tolist() == [-1]


# ── Reduction ──────────────────────────────────────────────────────────────────

def _session(rows, quotes, tick=0.01):
    pr = sp.parse_trades(rows)
    qt, bid, ask = sp.parse_quotes(quotes)
    side = sp.sign(pr, qt, bid, ask)
    sess = sp.Session("TEST", DAY, tick, int(OPEN.timestamp() * 1e9), True)
    sp.merge(sess, sp.reduce_prints(pr, side, DAY, tick))
    return sess, pr, side


def _rows():
    rng = np.random.default_rng(7)
    rows, quotes = [], []
    px = 50.0
    for i in range(900):
        sec = i * 2.3
        px = round(px + rng.choice([-0.01, 0, 0.01]), 2)
        quotes.append(_quote(sec - 0.01, round(px - 0.01, 2), round(px + 0.01, 2)))
        side = rng.choice([-1, 1])
        p = round(px + 0.01 * side, 2) if rng.random() < 0.7 else px
        x = "D" if rng.random() < 0.4 else "Q"
        c = ("@", "F") if rng.random() < 0.05 else ("@",)
        rows.append(_trade(sec, p, int(rng.integers(1, 5000)), x=x, c=c))
    return rows, quotes


def test_minute_bars_and_grid_equal_plain_loops():
    rows, quotes = _rows()
    sess, pr, side = _session(rows, quotes)
    minute = (pr.t - int(OPEN.timestamp() * 1e9)) // 60_000_000_000
    for m in np.unique(minute)[:5]:
        sel = minute == m
        j = int(np.nonzero(sess.bar_minute == m)[0][0])
        assert sess.bars["volume"][j] == pytest.approx(pr.s[sel].sum())
        assert sess.bars["buy"][j] == pytest.approx(pr.s[sel & (side > 0)].sum())
        assert sess.bars["off"][j] == pytest.approx(pr.s[sel & pr.off].sum())
        assert sess.bars["open"][j] == pr.p[sel][0] and sess.bars["close"][j] == pr.p[sel][-1]
        run = np.cumsum(np.where(side[sel] > 0, pr.s[sel], np.where(side[sel] < 0, -pr.s[sel], 0)))
        assert sess.bars["min_delta"][j] == pytest.approx(min(0.0, run.min()))
        assert sess.bars["max_delta"][j] == pytest.approx(max(0.0, run.max()))
    total = sum(sess.grid[c].sum() for c in ("buy", "sell", "neutral"))
    assert total == pytest.approx(pr.s.sum())
    assert sess.grid["off"].sum() == pytest.approx(pr.s[pr.off].sum())


def test_a_session_in_two_parts_equals_one_pull():
    rows, quotes = _rows()
    whole, _, _ = _session(rows, quotes)
    cut = OPEN + timedelta(minutes=17)
    first = [r for r in rows if r["t"] < _ts(17 * 60)]
    second = [r for r in rows if r["t"] >= _ts(17 * 60)]
    pr1 = sp.parse_trades(first)
    qt, bid, ask = sp.parse_quotes(quotes)
    s1 = sp.sign(pr1, qt, bid, ask)
    sess = sp.Session("TEST", DAY, 0.01, int(cut.timestamp() * 1e9), False)
    sp.merge(sess, sp.reduce_prints(pr1, s1, DAY, 0.01))
    pr2 = sp.parse_trades(second)
    nz = s1[s1 != 0]
    s2 = sp.sign(pr2, qt, bid, ask, float(pr1.p[-1]), int(nz[-1]))
    sp.merge(sess, sp.reduce_prints(pr2, s2, DAY, 0.01))
    a = sp.footprint([whole], 5, 300, 12)
    b = sp.footprint([sess], 5, 300, 12)
    assert a == b


def test_footprint_candles_compose_minutes():
    rows, quotes = _rows()
    sess, pr, side = _session(rows, quotes)
    fp = sp.footprint([sess], 5, 300, 12)
    c0 = fp["candles"][0]
    sel = pr.t < int((OPEN + timedelta(minutes=5)).timestamp() * 1e9)
    assert c0["volume"] == pytest.approx(pr.s[sel].sum(), abs=1e-3)
    assert c0["totalBuyVol"] == pytest.approx(pr.s[sel & (side > 0)].sum(), abs=1e-3)
    assert sum(lv["buyVol"] + lv["sellVol"] for lv in c0["levels"]) == pytest.approx(
        c0["totalBuyVol"] + c0["totalSellVol"], abs=1e-2)
    run = np.cumsum(np.where(side[sel] > 0, pr.s[sel], np.where(side[sel] < 0, -pr.s[sel], 0)))
    assert c0["minDelta"] == pytest.approx(min(0.0, run.min()), abs=1e-3)
    assert c0["maxDelta"] == pytest.approx(max(0.0, run.max()), abs=1e-3)
    # stamped on the exchange wall clock, as if UTC (09:30 → "09:30Z")
    assert c0["openTime"] == int(datetime(2026, 12, 17, 9, 30, tzinfo=timezone.utc).timestamp() * 1000)
    step = fp["step"]
    for lv in c0["levels"]:
        assert round(lv["priceLow"] / step, 6) == round(lv["priceLow"] / step)


def test_profile_and_dark_levels():
    rows, quotes = _rows()
    sess, pr, _ = _session(rows, quotes)
    prof = sp.profile(sess)
    assert prof["total"] == pytest.approx(pr.s.sum(), abs=0.1)
    assert prof["offShare"] == pytest.approx(pr.s[pr.off].sum() / pr.s.sum(), abs=1e-3)
    assert prof["val"] <= prof["poc"] < prof["vah"]
    dk = sp.dark([sess], 5, 200_000, 50_000)
    assert len(dk["levels"]) <= 5
    shares = [lv["share"] for lv in dk["levels"]]
    assert shares == sorted(shares, reverse=True)
    prices = sorted(lv["priceLow"] for lv in dk["levels"])
    assert all(b - a > 3 * dk["step"] - 1e-9 for a, b in zip(prices, prices[1:]))
    assert all(b["notional"] >= 200_000 for b in dk["blocks"])


def test_sweeps_group_prints_within_20ms_on_one_side():
    quotes = [_quote(0, 9.99, 10.00)]
    rows = [_trade(1.000, 10.00, 20_000, c=("F",)), _trade(1.005, 10.00, 20_000, x="K", c=("F",)),
            _trade(1.500, 10.00, 20_000, c=("F",))]
    sess, _, _ = _session(rows, quotes)
    assert sess.sweeps["s"].tolist() == [40_000.0, 20_000.0]
    assert sess.sweeps["prints"].tolist() == [2, 1]


def test_files_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "CACHE_DIR", tmp_path)
    rows, quotes = _rows()
    sess, _, _ = _session(rows, quotes)
    sp.save(sess)
    back = sp.load("TEST", DAY)
    assert sp.footprint([back], 15, 300, 12) == sp.footprint([sess], 15, 300, 12)


# ── Pull + router (Alpaca faked) ───────────────────────────────────────────────

@pytest.fixture
def fake_alpaca(tmp_path, monkeypatch):
    rows, quotes = _rows()
    monkeypatch.setattr(sp, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(sp, "_mem", {})
    monkeypatch.setattr(sp, "_jobs", {})
    monkeypatch.setattr(alpaca_client, "configured", lambda: True)

    def pages(kind, symbol, start, end, feed="sip", urgent=False):
        data = rows if kind == "trades" else quotes
        lo, hi = start.strftime("%Y-%m-%dT%H:%M:%S.%f"), end.strftime("%Y-%m-%dT%H:%M:%S.%f")
        sel = [r for r in data if lo <= r["t"][:26] < hi]
        for i in range(0, len(sel), 400):
            yield sel[i:i + 400]

    monkeypatch.setattr(alpaca_client, "pages", pages)
    return rows


def test_pull_tops_up_by_whole_minutes(fake_alpaca):
    mid = OPEN + timedelta(minutes=12, seconds=40)
    part = sp.pull("TEST", DAY, now=mid + sp.alpaca_client.BASIC_DELAY)
    assert not part.complete
    assert part.until_ns == int((OPEN + timedelta(minutes=12)).timestamp() * 1e9)
    full = sp.pull("TEST", DAY, now=OPEN + timedelta(hours=8))
    assert full.complete and full.prints == len(sp.parse_trades(fake_alpaca).t)


def test_router_answers_pending_then_the_footprint(fake_alpaca, monkeypatch):
    monkeypatch.setattr(sp, "recent_sessions", lambda n, now=None: [DAY])
    app = FastAPI()
    app.include_router(orderflow.router)
    client = TestClient(app)
    r = client.get("/api/orderflow/TEST/footprint", params={"interval": "5m"})
    assert r.status_code == 200
    for _ in range(100):
        r = client.get("/api/orderflow/TEST/footprint", params={"interval": "5m"})
        if not r.json()["pending"]:
            break
        import time
        time.sleep(0.05)
    body = r.json()
    assert body["candles"] and body["days"] == [DAY.isoformat()] and body["step"] > 0
    assert client.get("/api/orderflow/TEST/dark").json()["levels"]
    assert client.get("/api/orderflow/TEST/profile").json()["ready"]
    assert client.get("/api/orderflow/PTT.BK/footprint").status_code == 422
    assert client.get("/api/orderflow/TEST/footprint", params={"interval": "4h"}).status_code == 422


def test_router_says_when_keys_are_missing(monkeypatch):
    monkeypatch.setattr(alpaca_client, "configured", lambda: False)
    app = FastAPI()
    app.include_router(orderflow.router)
    r = TestClient(app).get("/api/orderflow/AAPL/footprint")
    assert r.status_code == 424 and "ALPACA_API_KEY_ID" in r.json()["detail"]


def test_scheduler_puts_idle_symbols_first_then_the_last_asked(monkeypatch):
    d1, d2 = date(2026, 12, 16), date(2026, 12, 17)
    jobs = {
        ("BUSY", d1): {"state": "queued", "asked": 5.0},
        ("BUSY", d2): {"state": "running", "asked": 1.0},
        ("OLD", d2): {"state": "queued", "asked": 2.0},
        ("NEW", d1): {"state": "queued", "asked": 9.0},
        ("NEW", d2): {"state": "queued", "asked": 9.0},
    }
    monkeypatch.setattr(sp, "_jobs", jobs)
    monkeypatch.setattr(sp, "_running_syms", Counter({"BUSY": 1}))
    sym, day, _ = sp._next_job()
    assert (sym, day) == ("NEW", d2)          # asked last, newest day first
    sym, day, _ = sp._next_job()
    assert (sym, day) == ("OLD", d2)          # a symbol with nothing running before a second NEW
    sym, day, _ = sp._next_job()
    assert (sym, day) == ("NEW", d1)          # then a second session of a running symbol
    sym, day, _ = sp._next_job()
    assert (sym, day) == ("BUSY", d1)


def test_day_profile_uses_sip_prints_only_for_a_held_finished_session(monkeypatch):
    from routers import volume_profile as vp

    sess, _, _ = _session(*_rows())
    monkeypatch.setattr(vp.alpaca_client, "configured", lambda: True)
    monkeypatch.setattr(vp.alpaca_client, "realtime", lambda: False)
    monkeypatch.setattr(vp.sip_prints, "sessions", lambda sym, days: ([sess], {}))
    out = vp._sip_profile("TEST", DAY.isoformat())
    assert out is not None and out["source"].startswith("SIP prints")
    assert out["total"] == sp.profile(sess)["total"]
    assert vp._sip_profile("PTT.BK", DAY.isoformat()) is None       # not a US ticker
    sess.complete = False
    assert vp._sip_profile("TEST", DAY.isoformat()) is None         # still trading, 15 min behind
    monkeypatch.setattr(vp.sip_prints, "sessions", lambda sym, days: ([], {}))
    assert vp._sip_profile("TEST", DAY.isoformat()) is None         # not pulled yet → Yahoo
    monkeypatch.setattr(vp.alpaca_client, "configured", lambda: False)
    assert vp._sip_profile("TEST", DAY.isoformat()) is None
