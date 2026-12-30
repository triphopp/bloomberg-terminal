"""Cache policy of /api/ticker.

The bar used to show "MARKET DATA LOADING..." mid-session: every fetcher
swallows its own errors and returns empty, and the empty result was cached
like any other, so one upstream 429 blanked the crawl for a full minute.
These cover the three rules that replaced that.
"""
import threading
import time

import pytest

import routers.ticker as tk

_real_quiet = tk._market_quiet  # captured before the autouse stub


@pytest.fixture(autouse=True)
def clean_cache(monkeypatch):
    # Weekday cadence unless a test says otherwise — the suite must not change
    # behaviour depending on whether CI runs on a Saturday.
    monkeypatch.setattr(tk, "_market_quiet", lambda now=None: False)
    tk._cache.clear() if hasattr(tk._cache, "clear") else tk._cache._store.clear()
    with tk._refresh_lock:
        tk._inflight.clear()
        tk._last_attempt.clear()
    yield


def _payload(n_items: int) -> tuple[dict, bool]:
    items = [{"label": f"X{i}", "value": i, "type": "index"} for i in range(n_items)]
    return (
        {"items": items, "alerts": [], "has_critical": False,
         "timestamp": "t", "stale": False, "degraded": not items},
        not items,
    )


def test_degraded_build_does_not_replace_a_good_payload(monkeypatch):
    key = "ticker:test"
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(3))
    good = tk._build_and_store(key)
    assert len(good["items"]) == 3

    # Upstream now fails: every fetcher returns empty.
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(0))
    after = tk._build_and_store(key)

    assert len(after["items"]) == 3, "an empty build must not blank the crawl"
    assert after["stale"] is True
    assert len(tk._cache.get(key)[1]["items"]) == 3, "cache kept the empty payload"


def test_degraded_build_is_stored_when_there_is_nothing_better(monkeypatch):
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(0))
    out = tk._build_and_store("ticker:empty")
    assert out["items"] == []
    assert out["degraded"] is True


def test_stale_entry_is_served_and_refreshed_in_background(monkeypatch):
    key = tk._CACHE_KEY
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(2))
    tk._build_and_store(key)

    # Age the entry past FRESH_TTL without waiting for it.
    fetched_at, payload = tk._cache.get(key)
    tk._cache.set(key, (fetched_at - tk.FRESH_TTL - 1, payload))

    calls: list[int] = []

    def slower():
        calls.append(1)
        return _payload(5)

    monkeypatch.setattr(tk, "_build_ticker", slower)

    t0 = time.monotonic()
    out = tk.get_ticker(account_id="all")
    elapsed = time.monotonic() - t0

    assert out["stale"] is False, "past FRESH_TTL but inside the grace is a normal poll"
    assert len(out["items"]) == 2, "serves the old payload, not the new one"
    assert elapsed < 0.5, "stale read must not wait on the refresh"

    for _ in range(100):           # let the background thread land
        if calls:
            break
        time.sleep(0.02)
    assert len(calls) == 1, "a stale read must trigger exactly one refresh"


def test_fresh_entry_triggers_no_refresh(monkeypatch):
    key = tk._CACHE_KEY
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(2))
    tk._build_and_store(key)

    def boom():
        raise AssertionError("a fresh entry must be served with no work at all")

    monkeypatch.setattr(tk, "_build_ticker", boom)
    out = tk.get_ticker(account_id="all")
    assert out["stale"] is False


def test_every_account_id_reads_the_same_entry(monkeypatch):
    """The payload used to vary by account because the alert list carried that
    account's stop-loss breaches. With the stop engine gone nothing in the crawl
    is account-scoped, so a caller passing ?account_id=X must read the entry the
    startup prewarm filled instead of paying its own cold build."""
    builds: list[int] = []

    def counted():
        builds.append(1)
        return _payload(2)

    monkeypatch.setattr(tk, "_build_ticker", counted)
    tk.get_ticker(account_id="all")
    tk.get_ticker(account_id="dime")
    tk.get_ticker(account_id="finansia")

    assert len(builds) == 1, "a per-account key would rebuild for each caller"


def test_entry_past_the_grace_is_flagged_stale(monkeypatch):
    key = tk._CACHE_KEY
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(2))
    tk._build_and_store(key)
    fetched_at, payload = tk._cache.get(key)
    tk._cache.set(key, (fetched_at - tk.FRESH_TTL - tk.STALE_GRACE - 1, payload))

    out = tk.get_ticker(account_id="all")
    assert out["stale"] is True, "refreshes have been failing — the bar must say so"


def test_a_healthy_poll_cycle_never_reads_stale():
    """The bug this replaced: the flag was tied to FRESH_TTL, and with refresh-on-
    read every 90s poll finds an entry ~81s old, so the bar said STALE on
    nearly every poll while the data was fine."""
    poll = 90
    # One failed refresh still reads live; two in a row reads STALE.
    assert 2 * poll < tk.FRESH_TTL + tk.STALE_GRACE <= 3 * poll


def test_ttls_are_ordered():
    assert tk.FRESH_TTL < 90, "frontend polls /api/ticker every 90s"
    # A quiet TTL at or past STALE_TTL would evict the entry before the refresh
    # and turn every weekend read into a blocking cold build.
    assert tk.FRESH_TTL < tk.QUIET_FRESH_TTL < tk.STALE_TTL


@pytest.mark.parametrize(
    "utc, quiet",
    [
        ("2026-09-25T20:59:00+00:00", False),  # Fri 16:59 EDT
        ("2026-09-25T21:00:00+00:00", True),   # Fri 17:00 EDT — FX closes
        ("2026-09-26T12:00:00+00:00", True),   # Sat
        ("2026-09-27T20:59:00+00:00", True),   # Sun 16:59 EDT
        ("2026-09-27T21:00:00+00:00", False),  # Sun 17:00 EDT — FX opens
        ("2026-09-29T03:00:00+00:00", False),  # Mon night ET
        ("2026-12-11T22:00:00+00:00", True),   # Fri 17:00 EST (winter)
    ],
)
def test_quiet_window_follows_the_fx_week(utc, quiet):
    from datetime import datetime

    # The autouse fixture stubs _market_quiet; test the real one.
    assert _real_quiet(datetime.fromisoformat(utc)) is quiet


def test_weekend_reads_do_not_refresh_every_poll(monkeypatch):
    monkeypatch.setattr(tk, "_market_quiet", lambda now=None: True)
    key = tk._CACHE_KEY
    monkeypatch.setattr(tk, "_build_ticker", lambda: _payload(2))
    tk._build_and_store(key)
    fetched_at, payload = tk._cache.get(key)
    tk._cache.set(key, (fetched_at - 5 * 60, payload))  # 5 min old

    def boom():
        raise AssertionError("weekend entry inside QUIET_FRESH_TTL must not rebuild")

    monkeypatch.setattr(tk, "_build_ticker", boom)
    out = tk.get_ticker(account_id="all")
    assert out["stale"] is False


# ── Process shutdown ──────────────────────────────────────────────────────────
# The whole suite passed and the process then aborted with a core dump:
#   [ticker] heatmap commodities error: cannot schedule new futures after
#            interpreter shutdown
#   terminate called without an active exception
# One test does `import main` for a single helper, which used to fire the
# prewarm at module scope. Its daemon thread outlived the suite and was still
# building thread pools while the interpreter tore itself down.


def test_prewarm_hangs_off_the_lifespan_not_module_scope():
    """Read main.py rather than importing it: importing runs the sync pull and
    three schedulers, and re-running those to prove a point about side effects
    would be the same mistake in a smaller font."""
    import ast
    import pathlib

    source = pathlib.Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))

    def calls_prewarm(node) -> bool:
        return any(
            isinstance(n, ast.Attribute)
            and n.attr == "prewarm"
            and isinstance(n.value, ast.Name)
            and n.value.id == "ticker"
            for n in ast.walk(node)
        )

    module_level = [n for n in tree.body if isinstance(n, ast.Expr)]
    assert not any(calls_prewarm(n) for n in module_level), (
        "ticker.prewarm() at module scope means `import main` pulls the market"
    )

    lifespans = [
        n
        for n in tree.body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "lifespan"
    ]
    assert lifespans, "main.py has no lifespan to hang startup work off"
    assert calls_prewarm(lifespans[0]), "the lifespan should be what warms the ticker"


def test_no_new_work_starts_once_the_process_is_stopping(monkeypatch):
    monkeypatch.setattr(tk._stopping, "is_set", lambda: True)
    started: list[threading.Thread] = []
    monkeypatch.setattr(
        threading, "Thread", lambda **kw: started.append(kw) or pytest.fail("started a thread")
    )
    tk._start(lambda: None, "should-not-run")
    assert started == []


def test_a_build_during_shutdown_reports_degraded_without_a_pool(monkeypatch):
    """`ThreadPoolExecutor` raises at shutdown; the abort came from building one
    anyway. The build has to answer without touching a pool."""
    monkeypatch.setattr(tk._stopping, "is_set", lambda: True)

    def boom(*a, **kw):
        raise AssertionError("must not build a thread pool while stopping")

    monkeypatch.setattr(tk, "ThreadPoolExecutor", boom)
    payload, degraded = tk._build_ticker()
    assert degraded is True
    assert payload["items"] == []


def test_shutdown_joins_the_threads_it_started():
    done = threading.Event()
    tk._start(lambda: done.wait(5), "ticker-test-join")
    try:
        assert any(t.name == "ticker-test-join" for t in tk._threads)
    finally:
        done.set()
    tk._shutdown()
    assert not any(t.is_alive() for t in tk._threads if t.name == "ticker-test-join")
    tk._stopping.clear()  # other tests still need to start threads


def _row(label, value, change=1.0, pct=0.5):
    return {"label": label, "value": value, "change": change, "pct": pct, "type": "index", "_rank": 0}


def _fetchers(monkeypatch, indices=(), fx=(), regime=None):
    monkeypatch.setattr(tk, "_fetch_indices", lambda: list(indices))
    monkeypatch.setattr(tk, "_fetch_commodities_and_vix", lambda: [])
    monkeypatch.setattr(tk, "_fetch_fx", lambda: list(fx))
    monkeypatch.setattr(tk, "_fetch_regime", lambda: regime)
    monkeypatch.setattr(tk, "_fetch_fear_greed", lambda: None)
    monkeypatch.setattr(tk, "_fetch_alerts", lambda: [])


def test_one_nan_does_not_refuse_the_whole_strip(monkeypatch, caplog):
    """2026-12-28: a blank Close made one change NaN and /api/ticker answered 500."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    nan, inf = float("nan"), float("inf")
    _fetchers(
        monkeypatch,
        indices=[_row("SPX", 6000.0), _row("NDX", nan)],
        fx=[_row("USD/JPY", 150.0, change=nan, pct=inf)],
        regime={"label": "REGIME", "value": None, "type": "regime", "regime_score": nan},
    )
    app = FastAPI()
    app.include_router(tk.router)
    answer = TestClient(app).get("/api/ticker")

    assert answer.status_code == 200
    rows = {r["label"]: r for r in answer.json()["items"]}
    assert list(rows) == ["SPX", "USD/JPY", "REGIME"]  # no value = no row
    assert rows["SPX"]["change"] == 1.0
    assert rows["USD/JPY"]["value"] == 150.0
    assert rows["USD/JPY"]["change"] is None and rows["USD/JPY"]["pct"] is None
    assert rows["REGIME"]["regime_score"] is None
    assert "NDX" in caplog.text and "USD/JPY" in caplog.text


def test_a_build_of_nothing_but_nan_is_degraded(monkeypatch):
    _fetchers(monkeypatch, indices=[_row("SPX", float("nan"))])
    payload, degraded = tk._build_ticker()
    assert degraded and payload["items"] == []
