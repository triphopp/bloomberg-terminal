"""call_origin: the upstream log names which of our code sent each call."""

from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import call_origin  # noqa: E402
import upstream_health as uh  # noqa: E402
import yahoo_gate  # noqa: E402

HERE = "tests/test_call_origin.py"


def _ask():
    return call_origin.current()


def _in_thread(fn):
    out = []
    t = threading.Thread(target=lambda: out.append(fn()))
    t.start()
    t.join(5)
    return out[0]


def test_names_the_function_and_where_it_started():
    assert _ask() == f"{HERE}:_ask < {HERE}:test_names_the_function_and_where_it_started"


def test_a_nested_function_goes_by_its_outer_name():
    def load():
        return call_origin.current()
    assert load() == f"{HERE}:test_a_nested_function_goes_by_its_outer_name"


def test_shared_layers_are_not_the_answer():
    """Through market_requests' pool the origin is the code that asked, not the pool."""
    from market_requests import MarketRequests
    mr = MarketRequests(workers=1)
    got = mr.get("yfinance", ("k",), call_origin.current, ttl=0)
    assert got == f"{HERE}:test_shared_layers_are_not_the_answer"


def test_carry_takes_the_origin_into_a_thread_and_leaves_no_trace():
    start = f"{HERE}:test_carry_takes_the_origin_into_a_thread_and_leaves_no_trace"
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(call_origin.carry(_ask)).result(5) == f"{HERE}:_ask < {start}"
        assert pool.submit(_ask).result(5) == f"{HERE}:_ask"      # same worker, not carried


def test_a_middleware_is_not_where_a_request_started():
    code = compile("class XMiddleware:\n    def __call__(self, f):\n        return f()\n",
                   str(Path(call_origin.__file__).parent / "routers" / "x.py"), "exec")
    ns: dict = {}
    exec(code, ns)  # noqa: S102 - a frame whose file sits under routers/
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(ns["XMiddleware"](), _ask).result(5) == f"{HERE}:_ask"


def test_code_that_is_not_ours_has_no_origin():
    assert _in_thread(call_origin.current) is not None            # the lambda above is ours
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(call_origin.current).result(5) is None


def test_bulk_download_threads_keep_the_origin(monkeypatch):
    import pandas as pd
    import yfinance as yf
    from yfinance import multi
    assert yahoo_gate.DOWNLOAD_ORIGIN_INSTALLED
    seen = {}

    class _Ticker:
        def __init__(self, ticker):
            self.ticker = ticker

        def history(self, **_kw):
            seen[self.ticker] = call_origin.current()
            return pd.DataFrame({"Close": [1.0]}, index=pd.to_datetime(["2026-12-01"]))

    monkeypatch.setattr(multi, "Ticker", _Ticker)
    raw = yf.download(["AAA", "BBB"], period="5d", progress=False, threads=2)
    assert set(seen.values()) == {f"{HERE}:test_bulk_download_threads_keep_the_origin"}
    assert list(raw["Close"].columns) == ["AAA", "BBB"]


def test_summary_and_snapshot_name_the_callers(monkeypatch, tmp_path):
    import json
    monkeypatch.setattr(uh, "LOG_PATH", tmp_path / "up.jsonl")
    uh.reset()
    t = 7_000_000.0
    monkeypatch.setattr(uh, "_last_summary", t)
    uh.record("Yahoo", None, now=t + 1)
    uh.record("Yahoo", None, now=t + uh.SUMMARY_EVERY_S)
    me = f"{HERE}:test_summary_and_snapshot_name_the_callers"
    event = [json.loads(x) for x in (tmp_path / "up.jsonl").read_text("utf-8").splitlines()][-1]
    assert event["sources"]["Yahoo"]["top_callers"] == {me: 2}
    assert uh.snapshot(now=t + uh.SUMMARY_EVERY_S)["sources"][0]["top_callers_10m"] == {me: 2}
    uh.reset()
