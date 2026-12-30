"""
Unit tests for backend/iv_scheduler.py

The gating logic is what matters here: get it wrong in one direction and the
series silently stops growing (a permanent hole — IV history cannot be
back-filled), get it wrong in the other and every pass re-probes the provider for
data it already has.

Run:
    cd backend
    python -m pytest tests/test_iv_scheduler.py -v
"""

import shutil
import sys
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, ".")

ET = ZoneInfo("America/New_York")


def _today() -> date:
    """The session a reading taken now is filed under — what the scheduler calls
    "today". Not `_today()`: that is the machine's date (the bug fixed 2026-10-06)."""
    import us_session

    return us_session.session_date()


@pytest.fixture()
def scratch_dir():
    """Private dir for the test DB — this box denies access to the system temp
    root, so pytest's own `tmp_path` cannot enumerate its base dir."""
    root = Path(__file__).parent / "_tmp"
    root.mkdir(exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=root))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture()
def env(scratch_dir, monkeypatch):
    import config

    monkeypatch.setattr(config, "DB_PATH", scratch_dir / "test.db", raising=False)
    import db

    monkeypatch.setattr(db, "DB_PATH", scratch_dir / "test.db", raising=False)
    db.init_db()
    db.init_portfolio_v2()

    import iv_scheduler

    monkeypatch.setattr(iv_scheduler, "ATTEMPTS_PATH", scratch_dir / "iv_attempts.json")
    monkeypatch.setattr(iv_scheduler, "_attempts", None)
    # Pinned: a pass during the first 45 minutes of a session does nothing, so the
    # run_once tests would depend on when CI runs.
    monkeypatch.setattr(iv_scheduler, "_opening", lambda *a, **k: False)
    monkeypatch.delenv("IV_SNAPSHOT_SYMBOLS", raising=False)
    monkeypatch.delenv("IV_SNAPSHOT_INTERVAL", raising=False)

    def pin(*symbols: str):
        with db.get_db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO pin_groups (id, name) VALUES ('g1', 'test')"
            )
            for i, s in enumerate(symbols):
                conn.execute(
                    "INSERT INTO pinned_assets (id, symbol, group_id) VALUES (?,?,'g1')",
                    (f"p{i}-{s}", s),
                )

    def snap(symbol: str, day: date, dte: int = 30, created_at: str | None = None):
        with db.get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO iv_snapshots (symbol, snapshot_date, expiry, dte,"
                " spot, atm_strike, iv_call, iv_put, iv_mid, source, created_at)"
                " VALUES (?,?,?,?,100,100,0.2,0.2,0.2,'test',?)",
                (
                    symbol,
                    day.isoformat(),
                    (day + timedelta(days=dte)).isoformat(),
                    dte,
                    created_at or f"{day.isoformat()} 12:00:00",
                ),
            )

    return {"iv": iv_scheduler, "db": db, "pin": pin, "snap": snap}


# ── Symbol universe ───────────────────────────────────────────────────────────

def test_universe_is_watchlist_union_existing_history(env):
    """A series started by opening the indicator on SPY must keep going even
    though SPY was never pinned — the gap could not be repaired later."""
    env["pin"]("AMD", "MSFT")
    env["snap"]("SPY", _today())

    assert env["iv"].target_symbols() == ["AMD", "MSFT", "SPY"]


def test_universe_deduplicates_and_uppercases(env):
    env["pin"]("amd", "AMD")
    env["snap"]("AMD", _today())
    assert env["iv"].target_symbols() == ["AMD"]


def test_env_override_replaces_the_db_universe(env, monkeypatch):
    env["pin"]("AMD")
    monkeypatch.setenv("IV_SNAPSHOT_SYMBOLS", "SPY, qqq ,NVDA")
    assert env["iv"].target_symbols() == ["SPY", "QQQ", "NVDA"]


def test_empty_universe_is_not_an_error(env):
    assert env["iv"].target_symbols() == []


# ── Self-gating ───────────────────────────────────────────────────────────────

def test_symbol_with_todays_row_is_not_re_recorded(env):
    today = _today()
    env["snap"]("AMD", today)
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), False) == []


def test_symbol_with_no_row_today_is_needed(env):
    today = _today()
    env["snap"]("AMD", today - timedelta(days=1))
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), False) == ["AMD"]


def test_front_week_row_does_not_count_as_covered(env):
    """Opening the OPTIONS tab during an expiry week leaves a 0–4 DTE row, which
    the σ-band endpoint excludes — so the day is still uncovered."""
    today = _today()
    env["snap"]("AMD", today, dte=3)
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), False) == ["AMD"]


def test_zero_iv_row_does_not_count_as_covered(env):
    today = _today()
    env["snap"]("AMD", today)
    with env["db"].get_db() as conn:
        conn.execute("UPDATE iv_snapshots SET iv_mid = 0 WHERE symbol = 'AMD'")
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), False) == ["AMD"]


def test_empty_symbol_list_short_circuits(env):
    assert env["iv"].symbols_needing_snapshot([], _today().isoformat(), False) == []


def test_gating_reports_only_the_missing_ones(env):
    today = _today()
    env["snap"]("AMD", today)
    env["snap"]("MSFT", today, dte=2)          # front week → still missing
    needing = env["iv"].symbols_needing_snapshot(
        ["AMD", "MSFT", "NVDA"], today.isoformat(), False
    )
    assert needing == ["MSFT", "NVDA"]


# ── Refresh after the close ───────────────────────────────────────────────────

def test_mid_session_row_is_refreshed_after_the_close(env):
    """A snapshot taken at 11:00 ET is a mid-session IV; once the close has passed
    it should be replaced by a closing-side mark."""
    today = _today()
    mid_session_utc = datetime.combine(today, time(11, 0), ET).astimezone(timezone.utc)
    env["snap"]("AMD", today, created_at=mid_session_utc.strftime("%Y-%m-%d %H:%M:%S"))

    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), True) == ["AMD"]
    # Before the close, the same row is good enough — no needless request.
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), False) == []


def test_post_close_row_is_not_refreshed_again(env):
    today = _today()
    after_utc = datetime.combine(today, time(17, 30), ET).astimezone(timezone.utc)
    env["snap"]("AMD", today, created_at=after_utc.strftime("%Y-%m-%d %H:%M:%S"))
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), True) == []


def test_unparseable_timestamp_is_treated_as_done(env):
    """Better to skip one refresh than to re-record on every pass forever."""
    today = _today()
    env["snap"]("AMD", today, created_at="not-a-timestamp")
    assert env["iv"].symbols_needing_snapshot(["AMD"], today.isoformat(), True) == []


# ── Close detection ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "et_hour,expected",
    [(9, False), (12, False), (15, False), (16, True), (17, True), (23, True)],
)
def test_after_us_close_boundary(env, et_hour, expected):
    # A Wednesday: on a weekend every hour is after Friday's close.
    stamp = datetime(2026, 10, 7, et_hour, 30, tzinfo=ET).astimezone(timezone.utc)
    assert env["iv"]._after_us_close(stamp) is expected


def test_after_us_close_converts_from_utc(env):
    """20:30 UTC is 16:30 ET in summer — the naive reading of the UTC hour would
    get this wrong in both directions depending on the season."""
    utc_2030 = datetime(2026, 10, 7, 20, 30, tzinfo=timezone.utc)  # a Wednesday
    et_hour = utc_2030.astimezone(ET).hour
    assert env["iv"]._after_us_close(utc_2030) is (et_hour >= 16)


# ── run_once ──────────────────────────────────────────────────────────────────

def test_run_once_skips_without_touching_the_network(env, monkeypatch):
    env["pin"]("AMD")
    env["snap"]("AMD", _today())

    import routers.options as opt

    def boom(*a, **k):
        raise AssertionError("must not hit the provider when the day is covered")

    monkeypatch.setattr(opt, "record_snapshot_now", boom)
    # Pinned: after 16:00 ET a pre-close row is re-recorded on purpose, so the
    # result would depend on when CI runs.
    monkeypatch.setattr(env["iv"], "_after_us_close", lambda *a, **k: False)

    out = env["iv"].run_once()
    assert out["skipped"] == "all covered"


def test_run_once_records_missing_symbols(env, monkeypatch):
    env["pin"]("AMD", "MSFT")
    calls: list[str] = []

    def fake(symbol, expiry=None, target_dte=30):
        calls.append(symbol)
        env["snap"](symbol, _today())
        return {"symbol": symbol}

    monkeypatch.setattr("routers.options.record_snapshot_now", fake)

    out = env["iv"].run_once()
    assert sorted(calls) == ["AMD", "MSFT"]
    assert out["recorded"] == 2
    assert out["failed"] == 0


class _Clock:
    """Yahoo answering `status` for every symbol, at a time and phase set by the test."""

    def __init__(self, env, monkeypatch):
        self.iv, self.asked, self.status = env["iv"], [], 422
        self.now, self.closed, self.day = 1_000_000.0, False, "2026-12-16"
        monkeypatch.setattr("routers.options.record_snapshot_now", self._answer)
        monkeypatch.setattr(self.iv.time, "time", lambda: self.now)
        monkeypatch.setattr(self.iv, "_after_us_close", lambda *a, **k: self.closed)
        monkeypatch.setattr(self.iv, "session_today", lambda: self.day)
        self._patch = monkeypatch

    def _answer(self, symbol, expiry=None, target_dte=30):
        from fastapi import HTTPException
        self.asked.append(symbol)
        raise HTTPException(status_code=self.status, detail="x")

    def restart(self):
        self._patch.setattr(self.iv, "_attempts", None)

    def run(self, after: float = 0) -> list[str]:
        """The symbols a pass `after` seconds later asks for."""
        self.now += after
        self.asked.clear()
        self.iv.run_once()
        return list(self.asked)


def test_after_the_close_a_symbol_is_tried_once_even_across_restarts(env, monkeypatch):
    """2026-12-17: the try was kept in memory, so nine restarts asked nine times."""
    env["pin"]("AMD", "MSFT")
    yahoo = _Clock(env, monkeypatch)
    yahoo.closed = True
    assert yahoo.run() == ["AMD", "MSFT"]
    for _ in range(3):
        yahoo.restart()
        assert yahoo.run(after=6 * 3600) == []
    yahoo.day = "2026-12-17"                       # a new session starts clean
    assert yahoo.run() == ["AMD", "MSFT"]


def test_a_failure_in_the_session_is_retried_later_then_once_after_the_close(env, monkeypatch):
    """The session is the only time its IV exists: one early miss must not cost the day."""
    env["pin"]("THINLY")
    yahoo = _Clock(env, monkeypatch)
    assert yahoo.run() == ["THINLY"]
    yahoo.restart()
    assert yahoo.run(after=60) == []
    for _ in range(yahoo.iv.MAX_SESSION_TRIES - 1):
        assert yahoo.run(after=yahoo.iv.RETRY_S) == ["THINLY"]
    assert yahoo.run(after=yahoo.iv.RETRY_S) == []  # enough for one session
    yahoo.closed = True
    assert yahoo.run() == ["THINLY"]
    assert yahoo.run(after=yahoo.iv.RETRY_S) == []


def test_no_chain_rests_for_the_session_and_a_failed_request_only_briefly(env, monkeypatch):
    env["pin"]("^VIX")
    yahoo = _Clock(env, monkeypatch)
    yahoo.status = 404
    assert yahoo.run() == ["^VIX"]
    yahoo.closed = True
    assert yahoo.run(after=9 * 3600) == []
    yahoo.day, yahoo.status = "2026-12-17", 500
    assert yahoo.run() == ["^VIX"]                 # after the close, but not the chain's fault
    assert yahoo.run(after=60) == []
    assert yahoo.run(after=yahoo.iv.RETRY_S) == ["^VIX"]


def test_a_rate_limit_stops_the_pass(env, monkeypatch):
    env["pin"]("AMD", "MSFT", "NVDA")
    yahoo = _Clock(env, monkeypatch)
    yahoo.status = 429
    assert yahoo.run() == ["AMD"]


def test_an_unreadable_attempts_file_is_not_an_error(env, monkeypatch):
    env["pin"]("AMD")
    yahoo = _Clock(env, monkeypatch)
    for text in ("{broken", "[]", '{"session": "2026-12-16", "symbols": null}'):
        env["iv"].ATTEMPTS_PATH.write_text(text, encoding="utf-8")
        yahoo.restart()
        yahoo.now += 10 * env["iv"].RETRY_S
        assert yahoo.run() == ["AMD"]


# ── When to run ───────────────────────────────────────────────────────────────

def _et(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=ET)


def test_opening_is_the_first_45_minutes_of_a_weekday(env):
    import importlib

    import iv_scheduler
    opening = importlib.util.module_from_spec(iv_scheduler.__spec__)
    iv_scheduler.__spec__.loader.exec_module(opening)      # the fixture pins _opening
    for at, expected in ((_et(16, 9, 29), False), (_et(16, 9, 30), True), (_et(16, 10, 14), True),
                         (_et(16, 10, 15), False), (_et(19, 9, 45), False)):   # 19 = a Saturday
        assert opening._opening(at) is expected


def test_a_pass_in_the_opening_asks_nothing(env, monkeypatch):
    env["pin"]("AMD")
    yahoo = _Clock(env, monkeypatch)
    monkeypatch.setattr(env["iv"], "_opening", lambda *a, **k: True)
    assert yahoo.run() == []


def test_the_next_pass_never_sleeps_through_the_first_quotes(env):
    wait, hours3 = env["iv"].next_wait, 3 * 3600
    assert wait(hours3, 0, _et(16, 9, 0)) == 75 * 60 + 5        # wakes at 10:15
    assert wait(hours3, 0, _et(16, 9, 40)) == 35 * 60 + 5
    assert wait(hours3, 0, _et(16, 11, 0)) == hours3            # all covered
    assert wait(hours3, 5, _et(16, 11, 0)) == env["iv"].RETRY_S + 5
    assert wait(hours3, 5, _et(16, 18, 0)) == hours3            # shut: nothing to hurry for
    assert wait(7 * 86400, 0, _et(18, 11, 0)) == 3 * 86400 - 45 * 60 + 5   # Fri → Mon 10:15


def test_a_422_symbol_is_not_retried_again_today(env, monkeypatch):
    """Measured on a real box this was 3 symbols × 8 passes of futile requests
    per day before the day-scoped skip existed."""
    from fastapi import HTTPException

    env["pin"]("THINLY")
    calls: list[str] = []

    def fake(symbol, expiry=None, target_dte=30):
        calls.append(symbol)
        raise HTTPException(status_code=422, detail="no usable ATM quote")

    monkeypatch.setattr("routers.options.record_snapshot_now", fake)

    first = env["iv"].run_once()
    assert (first["failed"], first["noQuote"]) == (0, 1)     # a dead chain is not a failed request
    env["iv"].run_once()
    env["iv"].run_once()
    assert calls == ["THINLY"]


def test_a_422_symbol_is_retried_the_next_day(env, monkeypatch):
    env["pin"]("THINLY")
    yesterday = (_today() - timedelta(days=1)).isoformat()
    env["iv"]._note_failure(yesterday, "THINLY", 422, True)

    calls: list[str] = []

    def fake(symbol, expiry=None, target_dte=30):
        calls.append(symbol)
        env["snap"](symbol, _today())
        return {"symbol": symbol}

    monkeypatch.setattr("routers.options.record_snapshot_now", fake)
    env["iv"].run_once()
    assert calls == ["THINLY"]


def test_one_bad_symbol_does_not_abort_the_pass(env, monkeypatch):
    env["pin"]("AMD", "BOOM", "MSFT")

    def fake(symbol, expiry=None, target_dte=30):
        if symbol == "BOOM":
            raise RuntimeError("provider exploded")
        env["snap"](symbol, _today())
        return {"symbol": symbol}

    monkeypatch.setattr("routers.options.record_snapshot_now", fake)

    out = env["iv"].run_once()
    assert out["recorded"] == 2
    assert out["failed"] == 1


# ── Interval config ───────────────────────────────────────────────────────────

def test_interval_defaults_and_overrides(env, monkeypatch):
    assert env["iv"].interval_seconds() == env["iv"].DEFAULT_INTERVAL

    monkeypatch.setenv("IV_SNAPSHOT_INTERVAL", "900")
    assert env["iv"].interval_seconds() == 900

    monkeypatch.setenv("IV_SNAPSHOT_INTERVAL", "0")
    assert env["iv"].interval_seconds() == 0


def test_bad_interval_falls_back_to_the_default(env, monkeypatch):
    monkeypatch.setenv("IV_SNAPSHOT_INTERVAL", "nonsense")
    assert env["iv"].interval_seconds() == env["iv"].DEFAULT_INTERVAL


def test_disabled_recorder_starts_no_thread(env, monkeypatch):
    import threading

    monkeypatch.setenv("IV_SNAPSHOT_INTERVAL", "0")
    monkeypatch.setattr(env["iv"], "_started", False, raising=False)
    before = threading.active_count()
    env["iv"].start_background_recorder()
    assert threading.active_count() == before


# ── The scheduler → recorder call path ────────────────────────────────────────
#
# Every other test here mocks the recorder away, which is exactly why a real
# defect survived: the loop called the FastAPI *endpoint coroutine*, whose
# `target_dte` default is a `Query` marker object rather than an int, so each
# scheduled snapshot died in pick_snapshot_expiry with "unsupported operand
# type(s) for -: 'int' and 'Query'". Recorded as failed, per symbol, silently.
# These exercise the seam itself instead of stubbing it.

def test_run_once_calls_a_plain_function_not_the_endpoint(env):
    """The endpoint coroutine must not be what the loop invokes."""
    import inspect

    import routers.options as opt

    src = inspect.getsource(env["iv"].run_once)
    assert "record_snapshot_now" in src
    assert "record_iv_snapshot" not in src
    assert not inspect.iscoroutinefunction(opt.record_snapshot_now)


def test_recorder_defaults_are_real_values_not_query_markers(env):
    """Regression guard: a FastAPI default leaking into the core function is
    invisible until something calls it off the web path."""
    import inspect

    import routers.options as opt

    for name, param in inspect.signature(opt.record_snapshot_now).parameters.items():
        if param.default is inspect.Parameter.empty:
            continue
        assert not type(param.default).__name__.startswith("Query"), name

    assert opt.record_snapshot_now.__defaults__ == (None, opt.IV_SNAPSHOT_TARGET_DTE)


def test_the_whole_path_records_with_the_provider_stubbed(env, monkeypatch):
    """End to end through the real recorder — only the provider is faked, so a
    signature or type error anywhere in between still surfaces."""
    import pandas as pd

    import routers.options as opt

    env["pin"]("FAKE")
    today = _today()

    class _Chain:
        calls = pd.DataFrame(
            {"strike": [100.0], "impliedVolatility": [0.30], "lastPrice": [1.0]}
        )
        puts = pd.DataFrame(
            {"strike": [100.0], "impliedVolatility": [0.34], "lastPrice": [1.0]}
        )

    class _Ticker:
        options = [
            (today + timedelta(days=d)).isoformat() for d in (1, 9, 31, 120)
        ]
        info = {"regularMarketPrice": 100.0}

        def option_chain(self, expiry):
            return _Chain()

    monkeypatch.setattr(opt.market_data, "get_ticker", lambda s: _Ticker())

    out = env["iv"].run_once()
    assert out["recorded"] == 1, out

    with env["db"].get_db() as conn:
        row = conn.execute(
            "SELECT symbol, dte, iv_mid FROM iv_snapshots WHERE symbol = 'FAKE'"
        ).fetchone()

    assert row is not None
    assert row["dte"] == 31          # nearest to the 30-day target, front week skipped
    assert row["iv_mid"] == pytest.approx(0.32)   # (0.30 + 0.34) / 2


def test_placeholders_of_a_shut_market_never_replace_the_days_reading(env, monkeypatch):
    """After the close Yahoo answers bid 0 / ask 0 and IV 1/32: on 2026-12-15 that
    overwrote UNH's 37.9 % with 3.13 %."""
    import pandas as pd
    from fastapi import HTTPException

    import market_snapshots as ms
    import routers.options as opt

    side = pd.DataFrame({"strike": [99.0, 100.0], "impliedVolatility": [0.0156, 0.0313],
                         "bid": [0.0, 0.0], "ask": [0.0, 0.0]})

    class _Chain:
        calls = puts = side

    class _Ticker:
        options = [(_today() + timedelta(days=31)).isoformat()]

        @property
        def info(self):
            raise AssertionError("the batched quote has the spot")

        def option_chain(self, expiry):
            return _Chain()

    monkeypatch.setattr(ms, "_v7_fetch", lambda chunk: [
        {"symbol": s, "regularMarketPrice": 100.0} for s in chunk])
    monkeypatch.setattr(opt.market_data, "get_ticker", lambda s: _Ticker())
    env["snap"]("UNH", _today(), dte=31)
    with pytest.raises(HTTPException) as err:
        opt.record_snapshot_now("UNH")
    assert err.value.status_code == 422
    with env["db"].get_db() as conn:
        assert conn.execute("SELECT iv_mid FROM iv_snapshots").fetchone()[0] == 0.2


def test_a_stored_placeholder_does_not_cover_the_day(env):
    today = _today()
    env["snap"]("UNH", today)
    with env["db"].get_db() as conn:
        conn.execute("UPDATE iv_snapshots SET iv_mid = 0.0313")
    assert env["iv"].symbols_needing_snapshot(["UNH"], today.isoformat(), False) == ["UNH"]
