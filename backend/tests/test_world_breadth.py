"""World stock markets that are falling (world_breadth.py, bt_native.breadth). Fixed answers,
worked by hand: the kernel has no Python twin."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import native_ext
import world_breadth as wb
from persist_cache import PersistentStore

kernel = native_ext.require("breadth", wb.BREADTH_KERNEL_VERSION)
SESSION = "2026-12-24"


def m(*columns):
    return np.array(columns, dtype=np.float64).T


@pytest.fixture(autouse=True)
def store(monkeypatch):
    s = PersistentStore(None, max_age=1e12)
    monkeypatch.setattr(wb, "_store", s)
    monkeypatch.setattr(wb, "_running", False)
    monkeypatch.setattr(wb, "expected_session", lambda: SESSION)
    return s


# ── the kernel ───────────────────────────────────────────────────────────────

def test_states_by_hand():
    # Averages of 2 and 3 days. Last row: 12 over 11.5 and 11 · 8 between 7 and 8.67 · 9 under 9.5 and 10
    out = kernel.states(np.ascontiguousarray(m([10, 11, 12], [12, 6, 8], [11, 10, 9])), None, 2, 3, 0)
    assert list(out["last"]) == [kernel.UP, kernel.MIXED, kernel.DOWN]
    assert [list(out[k]) for k in ("down", "mixed", "up")] == [[0, 0, 1], [0, 0, 1], [0, 0, 1]]


def test_a_currency_that_falls_makes_a_rising_share_fall_in_dollars():
    usd, fx = m([100, 96.9, 93.6]), m([1.0, 0.95, 0.90])  # 100, 102, 104 at home
    assert kernel.states(usd, None, 2, 3, 0)["last"][0] == kernel.DOWN
    assert kernel.states(usd, fx, 2, 3, 0)["last"][0] == kernel.UP


def test_column_order_and_bad_input():
    a = m([10, 11, 12], [12, 6, 8], [11, 10, 9])
    c, f = kernel.states(np.ascontiguousarray(a), None, 2, 3, 0), kernel.states(np.asfortranarray(a), None, 2, 3, 0)
    assert list(c["last"]) == list(f["last"])
    with pytest.raises(ValueError, match="same shape"):
        kernel.states(a, a[:, :2], 2, 3, 0)
    with pytest.raises(ValueError, match="windows"):
        kernel.states(a, None, 3, 2, 0)


# ── the pull → the answer ────────────────────────────────────────────────────

def _closes(falling_in_dollars=("EWJ",), falling_at_home=("EWZ",), drop=()):
    """300 sessions. Every market rises except the ones named; Japan falls only because the yen does."""
    days = pd.bdate_range(end=SESSION, periods=300)
    up, down = np.linspace(100, 200, 300), np.linspace(200, 100, 300)
    data = {}
    for s, (_, fx) in wb.MARKETS.items():
        if s in drop:
            continue
        rate = np.linspace(1.0, 0.25, 300) if s in falling_in_dollars else np.ones(300)
        if fx and fx not in data:
            data[fx] = rate
        data[s] = down if s in falling_at_home else up * rate
    return pd.DataFrame(data, index=days)


def test_each_market_is_counted_once_in_both_ways():
    out = wb.build(_closes(), SESSION)
    api_schemas.WorldBreadth.model_validate(out)
    assert out["as_of"] == SESSION and out["total"] == 42 == sum(out["local"].values()) == sum(out["usd"].values())
    assert out["local"] == {"down": 1, "mixed": 0, "up": 41}
    assert out["usd"] == {"down": 2, "mixed": 0, "up": 40}
    japan = next(x for x in out["markets"] if x["symbol"] == "EWJ")
    assert (japan["name"], japan["local"], japan["usd"]) == ("Japan", "up", "down")
    # The line ends on the count above it.
    assert out["history"][-1] == {"date": SESSION, "local": 1, "usd": 2}


def test_a_day_that_has_not_closed_is_not_read():
    closes = _closes()
    closes.loc[pd.Timestamp("2026-12-28")] = 1.0  # a live crash of everything
    assert wb.build(closes, SESSION) == wb.build(_closes(), SESSION)


def test_missing_funds_are_named_and_too_many_are_refused():
    out = wb.build(_closes(drop=("TUR",)), SESSION)
    assert out["total"] == 41 and out["missing"] == ["Turkey"]
    with pytest.raises(ValueError, match="only 37 of 42"):
        wb.build(_closes(drop=("TUR", "EPU", "ECH", "KWT", "UAE")), SESSION)
    with pytest.raises(ValueError, match="SPY"):
        wb.build(_closes(drop=("SPY",)), SESSION)


def test_every_currency_is_asked_as_dollars_per_unit():
    assert len(wb.MARKETS) == 42 == len({name for name, _ in wb.MARKETS.values()})
    assert all(fx is None or fx.endswith("USD=X") for _, fx in wb.MARKETS.values())


# ── pull rules and the route ─────────────────────────────────────────────────

def test_one_pull_a_session_and_a_failure_keeps_the_last_answer(store, monkeypatch):
    monkeypatch.setattr(wb.cooldown, "active", lambda *_: None)
    monkeypatch.setattr(wb, "_download", lambda *_: _closes())
    assert wb._due(None, 0.0)
    wb._pull()
    entry = store.get("latest")
    assert not wb._due(entry, entry["tried"] + 9e6)  # the session is in: nothing to ask for
    monkeypatch.setattr(wb, "expected_session", lambda: "2026-12-28")
    assert not wb._due(entry, entry["tried"] + 60) and wb._due(entry, entry["tried"] + wb.RETRY_S + 1)

    def down(*_):
        raise ConnectionError("down")
    monkeypatch.setattr(wb, "_download", down)
    wb._pull()
    kept = store.get("latest")
    assert kept["data"] == entry["data"] and kept["ts"] == entry["ts"] and kept["error"] == "ConnectionError"
    assert not wb._running


def test_a_yahoo_cooldown_is_honoured(monkeypatch, store):
    monkeypatch.setattr(wb.cooldown, "active", lambda *_: "2026-12-28T12:00:00")
    monkeypatch.setattr(wb, "_download", lambda *_: pytest.fail("asked during a cooldown"))
    wb._pull()
    assert store.get("latest")["error"] == "RuntimeError"


def test_route_answers_at_once_and_matches_its_model(store, monkeypatch):
    from routers import world_breadth as router

    started = []
    monkeypatch.setattr(wb, "_schedule", lambda: started.append(1))
    app = FastAPI()
    app.include_router(router.router)
    client = TestClient(app)
    cold = api_schemas.WorldBreadthOut.model_validate(client.get("/api/world-breadth").json())
    assert cold.breadth is None and started == [1]
    now = __import__("time").time()
    store.put("latest", {"data": wb.build(_closes(), SESSION), "ts": now, "tried": now, "error": None})
    warm = api_schemas.WorldBreadthOut.model_validate(client.get("/api/world-breadth").json())
    assert warm.breadth.local.down == 1 and started == [1]
