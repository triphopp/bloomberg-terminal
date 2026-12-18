"""sip_stream.py — the websocket side of the US order flow.

The claim that matters: a session built from the stream is the session a REST pull
builds, array for array, however the messages were cut into frames, across a drop,
and across the seam where the two meet. No network: frames are handed to the hub, and
one test runs the real connection code against a small server on this machine.
"""
import asyncio
import json
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

import alpaca_client
import config
import sip_prints as sp
import sip_stream as ss

DAY = date(2026, 12, 17)
OPEN = datetime(2026, 12, 17, 14, 30, tzinfo=timezone.utc)
MIN = 60_000_000_000
NS0 = int(OPEN.timestamp()) * 10**9


def _ts(sec: float) -> str:
    return (OPEN + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.%f") + "000Z"


def _tape(minutes=12, seed=3):
    """Trades and quotes of one stock from a minute before the open, as both APIs send them."""
    rng = np.random.default_rng(seed)
    trades, quotes, px = [], [], 50.0
    for i in range(int((minutes + 1) * 60 / 0.4)):
        sec = -60 + i * 0.4
        px = round(px + rng.choice([-0.01, 0, 0.01]), 2)
        quotes.append({"T": "q", "S": "TEST", "t": _ts(sec), "bp": round(px - 0.01, 2), "ap": round(px + 0.01, 2)})
        if rng.random() < 0.6:
            trades.append({"T": "t", "S": "TEST", "i": i, "x": "D" if rng.random() < 0.4 else "Q",
                           "p": round(px + rng.choice([-0.01, 0, 0.01]), 2), "s": int(rng.integers(1, 9000)),
                           "c": ["@", "F"] if rng.random() < 0.1 else ["@"], "t": _ts(sec + 0.1)})
    return trades, quotes


@pytest.fixture
def store(tmp_path, monkeypatch):
    """An empty session store whose REST side answers from `_tape`."""
    trades, quotes = _tape()
    monkeypatch.setattr(sp, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(sp, "_mem", {})
    monkeypatch.setattr(sp, "_jobs", {})
    monkeypatch.setattr(config, "ALPACA_STREAM_FEED", "auto")

    def pages(kind, symbol, start, end, feed="sip", urgent=False):
        data = trades if kind == "trades" else quotes
        lo, hi = start.strftime("%Y-%m-%dT%H:%M:%S.%f"), end.strftime("%Y-%m-%dT%H:%M:%S.%f")
        rows = [r for r in data if lo <= r["t"][:26] < hi]
        if rows:
            yield rows

    monkeypatch.setattr(alpaca_client, "pages", pages)
    return trades, quotes


def _hub(from_min: float) -> ss.Hub:
    hub = ss.Hub()
    hub.phase = "open"
    hub._lines["TEST"] = ss.Line("TEST", DAY, from_ns=NS0 + int(from_min * MIN))
    return hub


def _feed(hub, rows, frame=37):
    rows = sorted(rows, key=lambda r: r["t"])
    for i in range(0, len(rows), frame):
        hub.on_frame(rows[i:i + frame])


def _rest(until_min: int) -> sp.Session:
    """What a single REST pull up to that minute gives, without touching the store."""
    mem, sp._mem = sp._mem, {}
    folder = sp.CACHE_DIR
    sp.CACHE_DIR = folder / "rest"
    try:
        return sp.pull("TEST", DAY, now=OPEN + timedelta(minutes=until_min) + alpaca_client.BASIC_DELAY)
    finally:
        sp._mem, sp.CACHE_DIR = mem, folder


def _same(a: sp.Session, b: sp.Session):
    assert (a.until_ns, a.prints, a.dropped, a.last_price, a.last_sign, a.tick, a.complete) == \
           (b.until_ns, b.prints, b.dropped, b.last_price, b.last_sign, b.tick, b.complete)
    np.testing.assert_array_equal(a.mid, b.mid)
    np.testing.assert_array_equal(a.grid_minute, b.grid_minute)
    np.testing.assert_array_equal(a.grid_k, b.grid_k)
    for part in ("grid", "bars", "blocks", "sweeps"):
        x, y = getattr(a, part), getattr(b, part)
        assert x.keys() == y.keys()
        for k in x:
            np.testing.assert_array_equal(x[k], y[k], err_msg=f"{part}.{k}")


# ── The stream builds what REST builds ────────────────────────────────────────

@pytest.mark.parametrize("frame", [1, 37, 5000])
def test_streamed_session_equals_a_rest_pull(store, frame):
    hub = _hub(-1)
    _feed(hub, store[0] + store[1], frame)
    hub.advance(NS0 + 10 * MIN)
    got = sp.held("TEST", DAY)
    assert got.until_ns >= NS0 + 10 * MIN
    _same(got, _rest((got.until_ns - NS0) // MIN))
    _same(sp.load("TEST", DAY), got)                # and that is what is on disk


def test_seam_waits_for_rest_then_equals_one_pull(store):
    hub = _hub(5)
    late = [r for r in store[0] + store[1] if r["t"] >= _ts(4 * 60)]
    _feed(hub, late)
    assert sp.held("TEST", DAY) is None and not hub.covers("TEST", DAY)   # minutes 0–4 unknown: nothing sealed
    assert hub.state("TEST")["state"] == "joining"
    sp.pull("TEST", DAY, now=OPEN + timedelta(minutes=4) + alpaca_client.BASIC_DELAY)
    hub.seal_all()
    assert not hub.covers("TEST", DAY)                                    # still a minute short
    sp.pull("TEST", DAY, now=OPEN + timedelta(minutes=6) + alpaca_client.BASIC_DELAY)   # past the seam
    hub.seal_all()
    assert hub.covers("TEST", DAY) and hub.state("TEST")["live"]
    got = sp.held("TEST", DAY)
    assert got.until_ns > NS0 + 6 * MIN
    _same(got, _rest((got.until_ns - NS0) // MIN))


def test_view_adds_the_minute_in_progress_and_leaves_the_store_alone(store):
    hub = _hub(-1)
    upto = 7 * 60 + 30
    rows = [r for r in store[0] + store[1] if r["t"] < _ts(upto)]
    _feed(hub, rows)
    sealed, view = sp.held("TEST", DAY), hub.view("TEST", DAY)
    assert sealed.until_ns == NS0 + 7 * MIN and view is not sealed
    want = sum(r["s"] for r in store[0] if _ts(0) <= r["t"] < _ts(upto))
    assert view.bars["volume"].sum() == want
    assert sealed.bars["volume"].sum() == sum(r["s"] for r in store[0] if _ts(0) <= r["t"] < _ts(7 * 60))
    assert hub.view("TEST", DAY) is view                                  # nothing new → not computed again
    sp.live_source, before = hub, sp.live_source
    try:
        assert sp.sessions("TEST", [DAY], live=True)[0][0] is view
        assert sp.sessions("TEST", [DAY])[0][0] is sealed                 # a study gets whole minutes
        assert not sp._jobs                                               # and REST is not asked
    finally:
        sp.live_source = before


def test_cancelled_and_corrected_prints(store):
    hub = _hub(-1)
    q = {"T": "q", "S": "TEST", "t": _ts(0.5), "bp": 9.99, "ap": 10.01}
    t = {"T": "t", "S": "TEST", "x": "Q", "p": 10.01, "c": ["@"]}
    hub.on_frame([q, {**t, "i": 1, "s": 100, "t": _ts(1)}, {**t, "i": 2, "s": 200, "t": _ts(2)},
                  {**t, "i": 2, "x": "D", "s": 400, "t": _ts(2)}])        # ids repeat across venues
    hub.on_frame([{"T": "x", "S": "TEST", "i": 1, "x": "Q", "p": 10.01, "s": 100, "a": "C", "t": _ts(3)},
                  {"T": "c", "S": "TEST", "x": "Q", "oi": 2, "ci": 9, "cp": 9.99, "cs": 50, "cc": ["@"], "t": _ts(3)}])
    v = hub.view("TEST", DAY)
    assert v.bars["volume"].tolist() == [450.0] and v.bars["sell"].tolist() == [50.0]
    hub.on_frame([{"T": "x", "S": "TEST", "i": 77, "x": "Q", "t": _ts(4)}])
    assert hub.status()["symbols"][0]["lateFixes"] == 1


def test_the_one_that_reaches_further_stays(store):
    far = _rest(8)
    sp.commit(far)
    sp.commit(_rest(5))                                                   # a slow REST pull comes in late
    assert sp.held("TEST", DAY) is far and sp.load("TEST", DAY).until_ns == far.until_ns


def test_last_minute_completes_the_session(store):
    hub = _hub(-1)
    _feed(hub, store[0] + store[1])
    hub.advance(NS0 + 389 * MIN + 59 * 10**9)
    assert not sp.held("TEST", DAY).complete
    hub.advance(NS0 + 400 * MIN)
    done = sp.held("TEST", DAY)
    assert done.complete and done.until_ns == NS0 + 390 * MIN


# ── Feed, clock, slots ────────────────────────────────────────────────────────

def test_feed_follows_the_plan_and_iex_is_not_a_choice(monkeypatch):
    for plan, want, feed in [("basic", "auto", "delayed_sip"), ("plus", "auto", "sip"),
                             ("plus", "delayed_sip", "delayed_sip"), ("basic", "off", None), ("basic", "iex", None)]:
        monkeypatch.setattr(config, "ALPACA_DATA_PLAN", plan)
        monkeypatch.setattr(config, "ALPACA_STREAM_FEED", want)
        assert ss.feed_name() == feed


def test_streams_only_on_the_feeds_own_session_clock():
    at = lambda h, m, d=17: datetime(2026, 12, d, h, m, tzinfo=timezone.utc).timestamp()  # noqa: E731
    assert ss.stream_day(at(14, 35), 900) is None             # 09:20 on the delayed feed
    assert ss.stream_day(at(14, 35), 0) == DAY
    assert ss.stream_day(at(21, 10), 900) == DAY              # 15:55 there, the market has shut
    assert ss.stream_day(at(21, 16), 900) is None
    assert ss.stream_day(at(16, 0, 19), 0) is None            # Saturday


def test_first_to_ask_keeps_the_slot_and_watched_beats_lingering(monkeypatch):
    monkeypatch.setitem(ss.MAX_SYMBOLS, "delayed_sip", 2)
    monkeypatch.setattr(config, "ALPACA_STREAM_FEED", "delayed_sip")
    hub = ss.Hub()
    monkeypatch.setattr(hub, "_ensure_thread", lambda: None)
    for i, s in enumerate(("AAA", "BBB", "CCC")):
        hub.acquire(s)
        hub._since[s] = float(i)
    hub.phase = "open"
    assert hub._wanted("delayed_sip") == ["AAA", "BBB"]
    assert hub.state("CCC")["state"] == "full"
    hub.release("AAA")
    assert hub._wanted("delayed_sip") == ["BBB", "CCC"]


# ── REST: slices, budget, workers ─────────────────────────────────────────────

def test_slices_lose_nothing_and_double_nothing(monkeypatch):
    """Alpaca's `end` is inclusive, so a print on a slice's edge is sent twice."""
    monkeypatch.setattr(alpaca_client, "PAGE_LIMIT", 50)
    stamps = [_ts(i) for i in range(3600)]                    # one a second: every edge is hit
    calls, lock = [], threading.Lock()

    def pages(kind, symbol, start, end, feed="sip", urgent=False):
        lo, hi = start.strftime("%Y-%m-%dT%H:%M:%S.%f"), end.strftime("%Y-%m-%dT%H:%M:%S.%f")
        rows = [{"t": t} for t in stamps if lo <= t[:26] <= hi]
        for i in range(0, len(rows), 50):
            with lock:
                calls.append(start)
            yield rows[i:i + 50]

    monkeypatch.setattr(alpaca_client, "pages", pages)
    job = {"pages": 0, "quotes": 0, "prints": 0}
    parts = sp._collect("trades", "X", OPEN, OPEN + timedelta(hours=1), job, lambda rows: [r["t"] for r in rows], False)
    assert [t for p in parts for t in p] == stamps
    assert len(set(calls)) > 5 and job["pages"] == len(calls)


def test_a_failed_slice_fails_the_pull(monkeypatch):
    monkeypatch.setattr(alpaca_client, "PAGE_LIMIT", 2)

    def pages(kind, symbol, start, end, feed="sip", urgent=False):
        if start > OPEN + timedelta(minutes=10):
            raise alpaca_client.AlpacaError(500, "down")
        yield [{"t": _ts(0)}, {"t": _ts(60)}]

    monkeypatch.setattr(alpaca_client, "pages", pages)
    with pytest.raises(alpaca_client.AlpacaError):
        sp._collect("trades", "X", OPEN, OPEN + timedelta(hours=2), {"pages": 0, "prints": 0}, len, False)


def test_back_filling_leaves_calls_for_the_session_in_progress(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(alpaca_client.time, "monotonic", lambda: clock[0])

    def sleep(s):
        clock[0] += s

    monkeypatch.setattr(alpaca_client.time, "sleep", sleep)
    b = alpaca_client._Budget(10, 3)
    for _ in range(7):
        b.take()
    assert clock[0] == 1000.0
    for _ in range(3):
        b.take(urgent=True)                       # the reserve is there at once
    assert clock[0] == 1000.0
    b.take()                                      # the next old-session call waits for room
    assert clock[0] >= 1060.0
    assert len(b._times) <= 10


def test_the_session_in_progress_goes_first_and_has_a_worker(monkeypatch):
    old, today = date(2026, 12, 16), DAY
    jobs = {("OLD", old): {"state": "queued", "asked": 9.0},
            ("NEW", today): {"state": "queued", "asked": 1.0, "current": True},
            ("TOP", today): {"state": "queued", "asked": 0.0, "current": True, "topup": True}}
    monkeypatch.setattr(sp, "_jobs", jobs)
    # Workers other tests started stay parked on the old condition, off these jobs.
    monkeypatch.setattr(sp, "_wake", threading.Condition())
    assert sp._next_job()[0] == "TOP"
    assert sp._next_job(current_only=True)[0] == "NEW"
    woke = []
    t = threading.Thread(target=lambda: woke.append(sp._next_job(current_only=True)[0]), daemon=True)
    t.start()
    t.join(0.2)
    assert not woke and jobs[("OLD", old)]["state"] == "queued"           # never an old session
    with sp._wake:
        jobs[("NOW", today)] = {"state": "queued", "current": True}
        sp._wake.notify_all()
    t.join(5)
    assert woke == ["NOW"]


def test_in_progress_is_read_on_the_plans_clock(monkeypatch):
    monkeypatch.setattr(config, "ALPACA_DATA_PLAN", "basic")
    assert not sp.in_progress(DAY, OPEN + timedelta(minutes=10))          # the plan is still before the open
    assert sp.in_progress(DAY, OPEN + timedelta(minutes=20))
    assert not sp.in_progress(DAY, OPEN + timedelta(days=1))


# ── The event stream the chart reads ──────────────────────────────────────────

def test_event_stream_pushes_the_tail_and_gives_the_slot_back(store, monkeypatch):
    from routers import orderflow

    hub = _hub(-1)
    _feed(hub, [r for r in store[0] + store[1] if r["t"] < _ts(7 * 60 + 30)])
    monkeypatch.setattr(hub, "_ensure_thread", lambda: None)
    monkeypatch.setattr(ss, "hub", hub)
    monkeypatch.setattr(sp, "live_source", hub)
    monkeypatch.setattr(sp, "recent_sessions", lambda n, now=None: [DAY])
    monkeypatch.setattr(alpaca_client, "configured", lambda: True)
    monkeypatch.setattr(orderflow, "_STREAM_TICK_S", 0.01)
    gone = []

    class Request:
        async def is_disconnected(self):
            return bool(gone)

    async def read():
        res = await orderflow.stream(Request(), "TEST", "1m", 300, 12)
        got = []
        async for chunk in res.body_iterator:
            got.append(chunk)
            if len(got) == 3:
                assert hub._refs == {"TEST": 1}
                hub.on_frame([{"T": "t", "S": "TEST", "i": -1, "x": "Q", "p": 50.0, "s": 7, "c": ["@"], "t": _ts(7 * 60 + 31)}])
            if len(got) == 4:
                gone.append(1)
        return got

    got = asyncio.run(read())
    assert len(got) == 4                                                  # nothing new → nothing sent
    assert json.loads(got[1].split("data: ")[1])["live"] is True
    first, second = (json.loads(g.split("data: ")[1]) for g in got[2:])
    whole = orderflow.footprint("TEST", "1m", 300, 12)
    assert second["candles"] == json.loads(json.dumps(whole["candles"][-3:])) and second["step"] == whole["step"]
    assert second["candles"][-1]["volume"] == first["candles"][-1]["volume"] + 7
    assert whole["live"] and whole["through"] == second["through"]
    assert not hub._refs and "TEST" in hub._released


# ── The connection itself, against a server on this machine ───────────────────

def test_connects_subscribes_seals_and_comes_back_after_a_drop(store, monkeypatch):
    from websockets.asyncio.server import serve

    trades, quotes = store
    rows = sorted(trades + quotes, key=lambda r: r["t"])
    asked, conns, port, stop = [], [], [], threading.Event()

    async def handler(ws):
        conns.append(1)
        await ws.send(json.dumps([{"T": "success", "msg": "connected"}]))
        asked.append(json.loads(await ws.recv()))
        await ws.send(json.dumps([{"T": "success", "msg": "authenticated"}]))
        sub = json.loads(await ws.recv())
        asked.append(sub)
        await ws.send(json.dumps([{"T": "subscription", "trades": sub["trades"], "quotes": sub["quotes"]}]))
        half = _ts(5 * 60 + 20)
        part = [r for r in rows if r["t"] < half] if len(conns) == 1 else [r for r in rows if r["t"] >= _ts(6 * 60)]
        for i in range(0, len(part), 200):
            await ws.send(json.dumps(part[i:i + 200]))
        if len(conns) == 1:
            await asyncio.sleep(0.3)
            return                                # the link goes away mid-minute
        await ws.wait_closed()

    def server():
        async def main():
            async with serve(handler, "127.0.0.1", 0) as s:
                port.append(s.sockets[0].getsockname()[1])
                while not stop.is_set():
                    await asyncio.sleep(0.02)
        asyncio.run(main())

    threading.Thread(target=server, daemon=True).start()
    until = time.time() + 10
    while not port and time.time() < until:
        time.sleep(0.01)

    monkeypatch.setattr(config, "ALPACA_STREAM_URL", f"ws://127.0.0.1:{port[0]}")
    monkeypatch.setattr(ss.http_tls, "shared_context", lambda: None)
    monkeypatch.setattr(ss, "BACKOFF_S", (0.05,))
    # The drop is staged: it must not reach logs/upstream.jsonl, where agents look for real ones.
    seen = []
    monkeypatch.setattr(ss.upstream_health, "record", lambda source, kind, **kw: seen.append(kind))
    monkeypatch.setattr(ss, "stream_day", lambda now, delay: DAY)
    monkeypatch.setattr(alpaca_client, "configured", lambda: True)
    # The tape is yesterday's: the seam is put where each connection's rows begin.
    monkeypatch.setattr(ss.Hub, "on_subscribed", lambda self, syms, now, delay: [
        setattr(self._lines[s], "from_ns", NS0 + (-1 if len(conns) == 1 else 7) * MIN) for s in syms])
    rest = []
    monkeypatch.setattr(sp, "top_up", lambda s, d: rest.append(
        sp.pull(s, d, now=OPEN + timedelta(minutes=8) + alpaca_client.BASIC_DELAY)))

    hub = ss.Hub()
    hub.acquire("TEST")
    try:
        want = NS0 + 11 * MIN
        while time.time() < until + 20:
            got = sp.held("TEST", DAY)
            if got is not None and got.until_ns >= want:
                break
            time.sleep(0.02)
        assert len(conns) == 2 and rest                # dropped once, REST closed the gap
        assert asked[0]["action"] == "auth" and asked[1] == {"action": "subscribe", "trades": ["TEST"], "quotes": ["TEST"]}
        _same(got, _rest((got.until_ns - NS0) // MIN))
        assert hub.state("TEST")["live"]
    finally:
        hub.release("TEST")
        hub._released.clear()
        stop.set()
        hub._poke()
        end = time.time() + 15
        while hub.phase != "idle" and time.time() < end:   # its thread outlives the patches above
            time.sleep(0.02)
    assert seen.count(None) == 2 and "connection" in seen and hub.phase == "idle"
