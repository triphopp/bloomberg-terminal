"""sip_archive.py — finished SIP sessions on the shared Drive, pulled ahead for the WATCHLIST."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

import alpaca_client
import chain_store
import config
import gex_log
import sip_archive
import sip_prints as sp
import tape_drive
import tape_store
from tests.test_sip_native import _session_obj

NIGHT = datetime(2026, 12, 24, 3, 0, tzinfo=timezone.utc)      # 22:00 ET, 12-23


@pytest.fixture
def drive(tmp_path, monkeypatch):
    shared = tmp_path / "drive" / "sip-prints"
    monkeypatch.setenv("SIP_ARCHIVE", "auto")
    monkeypatch.setattr(sip_archive, "root", lambda: shared)
    monkeypatch.setattr(sip_archive, "LIST_TTL_S", 0)
    monkeypatch.setattr(sip_archive, "_tries", {})
    monkeypatch.setattr(sip_archive, "_no_options", {})
    monkeypatch.setattr(tape_drive, "root", lambda: None)
    monkeypatch.setattr(tape_drive, "device", lambda: "win")
    monkeypatch.setattr(tape_store, "CACHE_DIR", tmp_path / "tape")
    monkeypatch.setattr(sp, "CACHE_DIR", tmp_path / "win")
    monkeypatch.setattr(sp, "_mem", {})
    monkeypatch.setattr(sp, "_jobs", {})
    return shared


def session(day, complete=True):
    sess = _session_obj(3)
    sess.symbol, sess.day, sess.complete = "MSFT", day, complete
    return sess


def days_back(n, end=date(2026, 12, 23)):
    return [end - timedelta(days=i) for i in range(n)][::-1]


def test_a_finished_session_is_shared_and_one_in_progress_is_not(drive, tmp_path, monkeypatch):
    a, b = date(2026, 12, 22), date(2026, 12, 23)
    sp.save(session(a))
    sp.save(session(b, complete=False))
    assert sip_archive.held_days("MSFT") == {a.isoformat()}
    monkeypatch.setattr(sp, "CACHE_DIR", tmp_path / "mac")               # the other machine has no file
    there = sp.load("MSFT", a)
    assert there is not None and there.complete
    np.testing.assert_array_equal(there.bars["volume"], session(a).bars["volume"])
    assert sp.load("MSFT", b) is None
    (drive / "MSFT" / f"{a}.npz").write_bytes(b"PK half")                # still syncing
    assert sp.load("MSFT", a) is None


def test_local_prune_keeps_what_the_drive_has_not_got(drive, monkeypatch):
    monkeypatch.setattr(config, "SIP_KEEP_DAYS", 2)
    days = days_back(5)
    lost = days[0]
    real = sip_archive.put
    monkeypatch.setattr(sip_archive, "put", lambda p, s, d: d != lost and real(p, s, d))
    for d in days:
        sp.save(session(d))
    here = sorted(p.stem for p in (sp.CACHE_DIR / "MSFT").glob("*.npz"))
    assert here == [str(lost), str(days[3]), str(days[4])]
    monkeypatch.setattr(sip_archive, "put", real)
    assert sip_archive.send_backlog() == 1 and sip_archive.send_backlog() == 0
    assert len(sip_archive.held_days("MSFT")) == 5


def test_without_the_drive_this_machine_keeps_the_long_window(drive, monkeypatch):
    monkeypatch.setattr(sip_archive, "root", lambda: None)
    monkeypatch.setattr(config, "SIP_KEEP_DAYS", 2)
    monkeypatch.setattr(config, "SIP_ARCHIVE_DAYS", 4)
    for d in days_back(6):
        sp.save(session(d))
    assert len(list((sp.CACHE_DIR / "MSFT").glob("*.npz"))) == 4


def test_drive_prune_touches_only_old_sessions(drive, monkeypatch):
    monkeypatch.setattr(config, "SIP_ARCHIVE_DAYS", 3)
    for d in days_back(5):
        sp.save(session(d))
    (drive / "MSFT" / "note.txt").write_text("mine")
    (drive / "recorder.json").write_text("{}")
    assert sip_archive.prune() == 2
    assert sorted(p.name for p in (drive / "MSFT").iterdir()) == \
        ["2026-12-21.npz", "2026-12-22.npz", "2026-12-23.npz", "note.txt"]


def test_memory_drops_the_least_recently_used_but_never_one_in_progress(drive, monkeypatch):
    monkeypatch.setattr(sp, "MEM_SESSIONS", 3)
    days = days_back(5)
    sp.save(session(days[0], complete=False))
    for d in days[1:]:
        sp.save(session(d))
    for d in days[:3]:
        sp.held("MSFT", d)
    sp.held("MSFT", days[1])                                             # used again
    sp.held("MSFT", days[3])
    assert {k[1] for k in sp._mem} == {days[0], days[1], days[3]}


@pytest.fixture
def watched(drive, monkeypatch):
    monkeypatch.setattr(sip_archive, "watchlist", lambda: ["LLY", "MSFT"])
    monkeypatch.setattr(alpaca_client, "configured", lambda: True)
    monkeypatch.setattr(sip_archive.random, "shuffle", lambda x: x.sort())
    for sym in ("LLY", "MSFT", "OTHER"):
        for d in ("2026-12-21", "2026-12-22", "2026-12-23"):
            gex_log.add(sym, d, {"capturedAt": d, "net": 1.0})
    return drive


def test_missing_is_the_watchlists_days_with_a_reading_newest_first(watched):
    sp.save(session(date(2026, 12, 22)))
    todo = [(s, d.isoformat()) for s, d in sip_archive.missing(NIGHT)]
    assert todo == [("LLY", "2026-12-23"), ("MSFT", "2026-12-23"), ("LLY", "2026-12-22"),
                    ("LLY", "2026-12-21"), ("MSFT", "2026-12-21")]
    during = datetime(2026, 12, 23, 17, 0, tzinfo=timezone.utc)          # 12-23 not over
    assert ("LLY", date(2026, 12, 23)) not in sip_archive.missing(during)


def test_pull_missing_goes_one_by_one_and_stops_at_the_open(watched, monkeypatch):
    pulled, open_after = [], 2

    def pull(sym, day):
        pulled.append((sym, day.isoformat()))
        return {"state": "error", "error": "x"} if sym == "LLY" else {"state": "done"}

    monkeypatch.setattr(sp, "pull_behind", pull)
    monkeypatch.setattr(sip_archive, "finished", lambda day, now: True)
    monkeypatch.setattr(chain_store, "is_open", lambda now=None: len(pulled) >= open_after)
    assert sip_archive.pull_missing() == 1
    assert pulled == [("LLY", "2026-12-23"), ("MSFT", "2026-12-23")]
    st = sip_archive.status()
    assert st["state"] == "market_open" and st["left"] == 4 and st["lastError"]["symbol"] == "LLY"
    # a session that keeps failing is given up on, the rest go on
    open_after = 10**6
    for _ in range(sip_archive.MAX_TRIES):
        sip_archive.pull_missing()
    assert not [x for x in sip_archive.missing(NIGHT) if x[0] == "LLY"]


def test_a_machine_without_the_lease_only_reads(watched, monkeypatch):
    watched.mkdir(parents=True)
    tape_drive.hold_lease(watched, "mac")
    monkeypatch.setattr(sp, "pull_behind", lambda *a: pytest.fail("a reader pulled"))
    monkeypatch.setattr(sip_archive, "finished", lambda day, now: True)
    monkeypatch.setattr(chain_store, "is_open", lambda now=None: False)
    assert sip_archive.pull_missing() == 0
    st = sip_archive.status()
    assert st["state"] == "reader" and st["drive"]["lease"]["device"] == "mac"


def test_what_is_fetched_ahead_waits_behind_what_a_page_asks(drive, monkeypatch):
    from collections import Counter
    monkeypatch.setattr(sp, "_wake_workers", lambda: None)
    monkeypatch.setattr(sp, "_running_syms", Counter({"NVDA": 1}))
    ahead, asked = date(2026, 12, 23), date(2026, 12, 1)
    job = sp.pull_behind("MSFT", ahead)
    sp._jobs[("NVDA", asked)] = {"state": "queued", "asked": 1.0}
    assert sp._next_job()[:2] == ("NVDA", asked)
    assert job["state"] == "queued" and sp._next_job()[:2] == ("MSFT", ahead)


def test_first_snapshots_are_paced_and_a_refusal_waits_a_day(drive, monkeypatch):
    import option_oi
    asked = []

    def capture(sym, now):
        asked.append(sym)
        if sym == "BAD":
            raise LookupError("no options")

    monkeypatch.setattr(option_oi, "interval_seconds", lambda: 1200)
    monkeypatch.setattr(option_oi, "market_open", lambda now: True)
    monkeypatch.setattr(option_oi, "target_symbols", lambda: ["MSFT"])
    monkeypatch.setattr(option_oi, "capture", capture)
    monkeypatch.setattr(sip_archive, "watchlist", lambda: ["BAD", "MSFT", "UNH", "V", "VRT", "VST"])
    assert sip_archive.first_snapshots(NIGHT) == ["UNH", "V", "VRT"]
    asked.clear()
    sip_archive.first_snapshots(NIGHT)
    assert "BAD" not in asked and "MSFT" not in asked


def test_watchlist_is_the_us_pins(monkeypatch):
    import contextlib
    import db

    class Conn:
        def execute(self, _):
            return [("msft",), ("BH.BK",), ("^MOVE",), ("CL=F",), ("285A.T",)]

    monkeypatch.setattr(db, "get_db", lambda: contextlib.nullcontext(Conn()))
    monkeypatch.setenv("SIP_ARCHIVE_SYMBOLS", "spy")
    assert sip_archive.watchlist() == ["MSFT", "SPY"]
