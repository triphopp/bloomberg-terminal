"""request_lane + yahoo_gate.LaneGate: a page is served before a background job, and a
page gets the last reading while a new one is made (2026-12-28: PORT waited 11-46 s
behind the option-chain capture, and on USD/THB when Yahoo did not answer)."""
from __future__ import annotations

import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import call_origin  # noqa: E402
import request_lane as rl  # noqa: E402
import request_latency  # noqa: E402
import yahoo_gate  # noqa: E402
from cache import TTLCache  # noqa: E402

MAIN, SCREEN, BG = rl.MAIN, rl.SCREEN, rl.BACKGROUND


@pytest.fixture()
def page():
    """The test runs as a GET of PORT's book."""
    token = rl.set_mark(rl.for_request("GET", "/api/v2/portfolio/open-positions"))
    yield
    rl.reset(token)


def _until(cond, what: str):
    end = time.monotonic() + 5
    while not cond():
        assert time.monotonic() < end, what
        time.sleep(0.005)


def _age(c: TTLCache, key: str, seconds: float) -> None:
    c._store[key]["ts"] -= seconds


# ── lanes ─────────────────────────────────────────────────────────────────────

def test_a_request_is_marked_by_its_path_and_method():
    assert rl.for_request("GET", "/api/v2/portfolio/summary") == (MAIN, True)
    assert rl.for_request("GET", "/api/rotation") == (SCREEN, True)
    assert rl.for_request("POST", "/api/v2/portfolio/accounts") == (SCREEN, False)


def test_the_middleware_marks_the_request_and_only_it():
    import asyncio
    seen = []

    async def app(scope, receive, send):
        seen.append(rl.mark())

    async def go():
        await request_latency.LatencyMiddleware(app)(
            {"type": "http", "method": "GET", "path": "/api/v2/portfolio/summary"}, None, None)
        seen.append(rl.mark())
    asyncio.run(go())
    assert seen == [(MAIN, True), None]


def _some_loop():
    return rl.lane()


def test_unmarked_work_goes_by_where_it_started():
    out = []
    t = threading.Thread(target=lambda: out.append(rl.lane()))
    t.start(), t.join(5)
    assert out == [SCREEN]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(_some_loop).result(5) == BG


def test_carry_takes_the_mark_and_a_refresh_is_not_main(page):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(call_origin.carry(rl.mark)).result(5) == (MAIN, True)
        assert pool.submit(call_origin.carry(rl.mark, behind=True)).result(5) == (SCREEN, False)
        assert pool.submit(rl.mark).result(5) is None         # same worker, nothing left behind


# ── the gate ──────────────────────────────────────────────────────────────────

def _queue(gate, lanes):
    """Ask for a turn per lane, in this order; returns the list the turns are noted in."""
    got = []

    def ask(lane, name):
        gate.acquire(lane)
        got.append(name)
    for i, lane in enumerate(lanes):
        before = sum(gate.snapshot()["waiting"].values())
        threading.Thread(target=ask, args=(lane, (lane, i)), daemon=True).start()
        _until(lambda: sum(gate.snapshot()["waiting"].values()) > before or len(got) > i, "asked")
    return got


def test_the_main_figures_go_first_then_the_page_then_the_job():
    gate = yahoo_gate.LaneGate(1)
    gate.acquire(MAIN)
    got = _queue(gate, [BG, SCREEN, BG, MAIN, SCREEN])
    for n, lane in enumerate([MAIN, MAIN, SCREEN, SCREEN, BG], start=1):
        gate.release(lane)
        _until(lambda: len(got) == n, "next turn")
    assert got == [(MAIN, 3), (SCREEN, 1), (SCREEN, 4), (BG, 0), (BG, 2)]


def test_background_never_holds_more_than_half_and_one_slot_is_kept_for_main():
    gate = yahoo_gate.LaneGate(6)
    got = _queue(gate, [BG] * 6)
    _until(lambda: len(got) == 3, "three jobs run")
    time.sleep(0.05)
    assert gate.snapshot() == {"running": {"main": 0, "screen": 0, "background": 3},
                               "waiting": {"main": 0, "screen": 0, "background": 3}}
    pages = _queue(gate, [SCREEN] * 3)
    _until(lambda: len(pages) == 2, "two page requests run")
    main = _queue(gate, [MAIN])
    _until(lambda: len(main) == 1, "the last slot is main's")
    assert sum(gate.snapshot()["running"].values()) == 6


def test_a_job_that_waited_long_enough_is_served_before_a_new_page_request(monkeypatch):
    gate = yahoo_gate.LaneGate(1)
    gate.acquire(SCREEN)
    got = _queue(gate, [BG])
    gate._waiting[0].since -= 2 * yahoo_gate.AGE_S
    late = _queue(gate, [SCREEN])
    gate.release(SCREEN)
    _until(lambda: got == [(BG, 0)], "the old one first")
    assert late == []


def test_background_reads_do_not_fill_the_pool_a_page_uses(page):
    from market_requests import MarketRequests
    mr = MarketRequests(workers=1)
    stuck = threading.Event()

    def _bg_loop():
        return mr.submit("yfinance", ("slow",), lambda: stuck.wait(5), ttl=0)
    token = rl.set_mark(rl.Mark(BG))
    try:
        _bg_loop()
    finally:
        rl.reset(token)
    assert mr.get("yfinance", ("quick",), lambda: "price", ttl=0, timeout=2) == "price"
    stuck.set()
    mr.close()


# ── the last value first ──────────────────────────────────────────────────────

def test_a_page_never_waits_long_for_the_rate_and_a_write_does(monkeypatch, page):
    import portfolio_currency as pc
    answer = threading.Event()

    def slow():
        answer.wait(5)
        return pc.UsdThb(35.0, "live")
    monkeypatch.setattr(pc, "_read_usd_thb", slow)
    monkeypatch.setattr(pc, "_last_known_usd_thb", lambda: pc.UsdThb(34.0, "last", "2026-12-25"))
    monkeypatch.setattr(pc, "PAGE_WAIT_S", 0.05)
    monkeypatch.setattr(pc, "_served", None)
    pc._live_fx_cache.clear()
    try:
        assert pc.usd_thb_quote() == (34.0, "last", "2026-12-25")
        assert pc.usd_thb_state() == {"thb_per_usd_status": "last", "thb_per_usd_as_of": "2026-12-25"}
        answer.set()
        _until(lambda: pc.usd_thb_quote().rate == 35.0, "the read lands behind")
        assert pc.usd_thb_state()["thb_per_usd_status"] == "live"

        # Past its time: the page gets it at once, a write waits for the new one.
        again = threading.Event()
        monkeypatch.setattr(pc, "_read_usd_thb", lambda: (again.wait(5), pc.UsdThb(36.0, "live"))[1])
        _age(pc._live_fx_cache, "USD/THB", 600)
        assert pc.usd_thb_quote().rate == 35.0
        again.set()
        _until(lambda: pc.usd_thb_quote().rate == 36.0, "refreshed")
        monkeypatch.setattr(pc, "_read_usd_thb", lambda: pc.UsdThb(37.0, "live"))
        _age(pc._live_fx_cache, "USD/THB", 600)
        token = rl.set_mark(rl.for_request("POST", "/api/v2/portfolio/trades"))
        try:
            assert pc.usd_thb_quote().rate == 37.0
        finally:
            rl.reset(token)
    finally:
        answer.set()
        pc._live_fx_cache.clear()


ROWS = {("call", 100.0): {"last": 5.0, "bid": 4.9, "ask": 5.1, "iv": 0.3}}


def test_a_page_gets_the_held_chain_and_a_failed_read_does_not_replace_it(monkeypatch, page):
    import portfolio_options as po
    monkeypatch.setattr(po, "_chain_cache", TTLCache(ttl=300, maxsize=5))
    key, pulls = "ZZZ|2027-01-15", []

    def load(result):
        monkeypatch.setattr(po, "_load_chain_rows", lambda u, e: (pulls.append(1), result)[1])
    load(ROWS)
    assert po._chain_rows("ZZZ", "2027-01-15") == ROWS
    read_at = po._read_at("ZZZ", "2027-01-15")
    assert abs(datetime.fromisoformat(read_at) - datetime.now(timezone.utc)) < timedelta(seconds=5)

    load({})                                           # Yahoo stops answering
    _age(po._chain_cache, key, 600)
    assert po._chain_rows("ZZZ", "2027-01-15") == ROWS
    _until(lambda: len(pulls) == 2 and key not in po._chain_cache._inflight, "read again behind")
    assert po._chain_rows("ZZZ", "2027-01-15") == ROWS
    assert datetime.fromisoformat(po._read_at("ZZZ", "2027-01-15")) < datetime.now(timezone.utc) - timedelta(minutes=9)

    _age(po._chain_cache, key, po.HELD_CHAIN_S)        # too old to be shown as today's
    assert po._chain_rows("ZZZ", "2027-01-15") == {}


def test_a_job_waits_for_a_new_chain(monkeypatch):
    import portfolio_options as po
    monkeypatch.setattr(po, "_chain_cache", TTLCache(ttl=300, maxsize=5))
    po._chain_cache.set("ZZZ|2027-01-15", ROWS)
    _age(po._chain_cache, "ZZZ|2027-01-15", 600)
    new = {("put", 90.0): {"last": 1.0}}
    monkeypatch.setattr(po, "_load_chain_rows", lambda u, e: new)
    assert po._chain_rows("ZZZ", "2027-01-15") == new


def test_a_failed_tree_input_is_held_but_never_served_past_its_time(monkeypatch, page):
    import portfolio_options as po
    monkeypatch.setattr(po, "_american_cache", TTLCache(ttl=300, maxsize=5))
    failed, calls = (None, {}, "no chain"), []
    monkeypatch.setattr(po, "_load_american_inputs", lambda u, e: (calls.append(1), failed)[1])
    assert po.american_inputs("ZZZ", "2027-01-15") == po.american_inputs("ZZZ", "2027-01-15") == failed
    assert len(calls) == 1                             # not asked again on every load
    _age(po._american_cache, "ZZZ|2027-01-15", 600)
    monkeypatch.setattr(po, "_load_american_inputs", lambda u, e: (None, {}, None))
    assert po.american_inputs("ZZZ", "2027-01-15") == (None, {}, None)


def test_a_spot_that_failed_is_asked_again(monkeypatch, page):
    import portfolio_options as po
    monkeypatch.setattr(po, "_spot_cache", TTLCache(ttl=60, maxsize=5))
    monkeypatch.setattr(po, "_load_spot", lambda s: None)
    assert po.underlying_spot("zzz") is None
    monkeypatch.setattr(po, "_load_spot", lambda s: 101.5)
    assert po.underlying_spot("zzz") == 101.5


# ── the capture gives way ─────────────────────────────────────────────────────

def test_a_pass_waits_while_a_page_loads_and_no_longer_than_told(monkeypatch):
    monkeypatch.setattr(request_latency, "foreground_inflight", lambda: 5)
    assert 0.05 <= request_latency.let_pages_pass(0.05, poll_s=0.01) < 1
    monkeypatch.setattr(request_latency, "foreground_inflight", lambda: 1)
    assert request_latency.let_pages_pass(60) < 0.05


def test_the_option_capture_asks_before_each_symbol(monkeypatch):
    import option_oi
    order = []
    monkeypatch.setattr(option_oi, "market_open", lambda now: True)
    monkeypatch.setattr(option_oi, "target_symbols", lambda: ["AAA", "BBB"])
    monkeypatch.setattr(option_oi, "load", lambda s: None)
    monkeypatch.setattr(option_oi, "needs_capture", lambda snap, now: True)
    monkeypatch.setattr(option_oi, "_empty_today", {})
    monkeypatch.setattr(option_oi, "capture", lambda s, now: order.append(s))
    monkeypatch.setattr(option_oi.request_latency, "let_pages_pass",
                        lambda left: (order.append(left), 100)[1])
    assert option_oi.run_pass() == ["AAA", "BBB"]
    assert order == [180, "AAA", 80, "BBB"]            # one allowance for the whole pass
