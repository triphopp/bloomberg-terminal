"""Overnight switch (overnight_quotes.py).

No test here reaches Webull. What is held: the window is 20:00–04:00 ET Sunday
night to Friday morning; a print is taken only when its own time is inside the
session in progress (an after-hours or regular price is never shown as
overnight); every refusal turns the source off without raising, and while it is
off no request goes out; a quote outside the window asks nothing.
"""
import json
from datetime import datetime, timedelta

import pytest

import overnight_quotes as oq

ET = oq.ET


def at(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=ET)


def ms(dt):
    return int(dt.timestamp() * 1000)


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body
        self.text = json.dumps(body)
        self.ok = status < 400

    def json(self):
        return self._body


@pytest.fixture()
def fake(monkeypatch):
    """Webull stand-in: records calls, answers with whatever `fake.reply` holds."""
    class F:
        calls: list = []
        reply = Reply(200, [])
    F.calls = []
    monkeypatch.setattr(oq.wb, "configured", lambda: True)
    monkeypatch.setattr(oq.wb, "active_token", lambda: "t")

    def call(method, path, token=None, query=None, **_):
        F.calls.append(query)
        return F.reply
    monkeypatch.setattr(oq.wb, "call", call)
    monkeypatch.setattr(oq, "_quotes", oq.TTLCache(ttl=15, maxsize=64))
    monkeypatch.setattr(oq, "_state", {"source": None, "status": "idle", "reason": None,
                                       "off_until": 0.0, "checked_at": None})
    return F


# 2026-10-21 is a Wednesday.
@pytest.mark.parametrize("now,start", [
    (at(2026, 10, 21, 20, 0), at(2026, 10, 21, 20)),      # Wed evening
    (at(2026, 10, 22, 3, 59), at(2026, 10, 21, 20)),      # Thu early morning
    (at(2026, 10, 25, 21, 0), at(2026, 10, 25, 20)),      # Sunday evening opens the week
    (at(2026, 10, 23, 2, 0), at(2026, 10, 22, 20)),       # Friday early morning closes it
])
def test_window_open(now, start):
    assert oq.window_start(now) == start


@pytest.mark.parametrize("now", [
    at(2026, 10, 21, 4, 0),     # pre-market
    at(2026, 10, 21, 12, 0),    # regular
    at(2026, 10, 21, 19, 59),   # after-hours
    at(2026, 10, 23, 20, 0),    # Friday night: no session
    at(2026, 10, 24, 2, 0),     # Saturday early morning
    at(2026, 10, 24, 21, 0),    # Saturday night
])
def test_window_shut(now):
    assert oq.window_start(now) is None


def test_pick_takes_only_a_print_inside_the_session():
    start, now = at(2026, 10, 21, 20), at(2026, 10, 22, 1)
    after_hours = {"symbol": "NVDA", "close": "216.47", "price": "221.06",
                   "last_trade_time": ms(at(2026, 10, 21, 16)),
                   "extend_hour_last_price": "221.06", "extend_hour_last_trade_time": ms(at(2026, 10, 21, 19, 59))}
    assert oq._pick(after_hours, start, now) is None

    night = {**after_hours, "ovn_last_price": "222.00", "ovn_trade_time": ms(at(2026, 10, 22, 0, 30))}
    q = oq._pick(night, start, now)
    assert q["overnightPrice"] == 222.0 and q["overnightSource"] == "Webull"
    assert q["overnightChange"] == round(222.0 - 216.47, 4)          # against the last regular close
    assert q["overnightChangePercent"] == round((222.0 - 216.47) / 216.47 * 100, 4)

    # No named overnight field: the extended price counts only when stamped inside the window.
    ext = {**after_hours, "extend_hour_last_trade_time": ms(at(2026, 10, 21, 23))}
    assert oq._pick(ext, start, now)["overnightPrice"] == 221.06


def test_outside_window_asks_nothing(fake, monkeypatch):
    monkeypatch.setattr(oq, "window_start", lambda now=None: None)
    assert oq.quotes(["NVDA"]) == {}
    assert fake.calls == []


def test_no_subscription_turns_it_off_quietly(fake, monkeypatch):
    monkeypatch.setattr(oq, "window_start", lambda now=None: at(2026, 10, 21, 20))
    fake.reply = Reply(403, {"error_code": "MARKET_DATA_NOT_SUBSCRIBED",
                             "message": "please subscribe to NIGHT TRADING STOCK QUOTES."})
    assert oq.quotes(["NVDA", "AAPL"]) == {}
    st = oq.status()
    assert st["status"] == "off" and "NIGHT TRADING" in st["reason"] and st["off_for_s"] > 25 * 60
    assert oq.quotes(["TSLA"]) == {}
    assert len(fake.calls) == 1                     # off: the second ask never went out
    assert fake.calls[0]["overnight_required"] == "true"


def test_unreachable_never_raises(fake, monkeypatch):
    monkeypatch.setattr(oq, "window_start", lambda now=None: at(2026, 10, 21, 20))

    def boom(*a, **k):
        raise oq.wb.WebullError(424, "Webull unreachable: ConnectionError")
    monkeypatch.setattr(oq.wb, "call", boom)
    assert oq.quote("NVDA") is None
    assert oq.status()["status"] == "off"


def test_entitled_answer_is_used_and_batched(fake, monkeypatch):
    start = datetime.now(ET) - timedelta(hours=1)     # _fetch judges prints against the real clock
    monkeypatch.setattr(oq, "window_start", lambda now=None: start)
    t = ms(datetime.now(ET)) - 60_000
    fake.reply = Reply(200, [{"symbol": "NVDA", "close": "100", "ovn_price": "101", "ovn_time": t},
                             {"symbol": "AAPL", "close": "200", "price": "200", "last_trade_time": ms(start) - 1}])
    got = oq.quotes(["nvda", "AAPL", "^GSPC", "BTC-USD"])
    assert set(got) == {"NVDA"} and got["NVDA"]["overnightPrice"] == 101.0
    assert len(fake.calls) == 1 and fake.calls[0]["symbols"] == "AAPL,NVDA"   # indices / crypto never asked
    assert oq.quotes(["NVDA", "AAPL"]) == got       # cached, AAPL's "none" included
    assert len(fake.calls) == 1
    assert oq.status()["status"] == "on"
