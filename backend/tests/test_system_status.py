"""system_status.py - what counts as a problem, when it is announced, and the
shape `ceres.exe` reads (tools/launcher/launcher.c: ready, ids, message, conflicts)."""
import json
import logging

import pytest

import system_status as ss

OK_FEED = [{"name": "yahoo", "active": True, "healthy": True, "auto_failover": True}]
BAD_FEED = [{**OK_FEED[0], "healthy": False}]
OK_SYNC = {"enabled": True, "reachable": True, "diverged": False, "last_conflicts": 0}


def test_healthy_is_silent():
    assert ss.problems(OK_FEED, OK_SYNC) == {}


def test_sync_switched_off_is_not_a_problem():
    off = {"enabled": False, "reachable": False, "last_conflicts": 3}
    assert ss.problems(OK_FEED, off) == {}
    assert ss.problems(OK_FEED, None) == {}


def test_each_problem_has_its_id():
    bad = {"enabled": True, "reachable": False, "diverged": True, "last_conflicts": 2}
    got = ss.problems(BAD_FEED, bad)
    assert list(got) == ["feed_down", "sync_offline", "sync_diverged", "sync_conflicts"]
    assert "2 conflicts" in got["sync_conflicts"]


def test_failover_says_another_feed_serves():
    spare = {"name": "other", "active": False, "healthy": True, "auto_failover": True}
    assert "another feed" in ss.problems([*BAD_FEED, spare], None)["feed_down"]
    assert "may be old" in ss.problems(BAD_FEED, None)["feed_down"]


def test_one_bad_scan_is_not_announced_and_the_end_is(caplog):
    m = ss.Monitor()
    caplog.set_level(logging.WARNING, logger="system_status")
    m.update({"feed_down": "x"})
    assert not m.snapshot()["ready"] and not caplog.records
    m.update({"feed_down": "x"})
    m.update({"feed_down": "x"})
    assert [r.getMessage() for r in caplog.records] == ["STATUS PROBLEM feed_down: x"]
    assert m.snapshot()["ids"] == "feed_down"
    m.update({})
    assert "STATUS OK feed_down" in caplog.records[-1].getMessage()
    assert m.snapshot()["ready"] and m.snapshot()["ids"] == ""


def test_a_blip_starts_the_count_again():
    m = ss.Monitor()
    for found in ({"feed_down": "x"}, {}, {"feed_down": "x"}):
        m.update(found)
    assert m.snapshot()["ids"] == ""


def test_more_conflicts_are_logged_again(caplog):
    m = ss.Monitor()
    caplog.set_level(logging.WARNING, logger="system_status")
    for n in (1, 1, 1, 3, 2):
        m.update({"sync_conflicts": f"{n}"}, n)
    assert [r.getMessage()[-1] for r in caplog.records] == ["1", "3"]
    assert m.snapshot()["conflicts"] == 2


def test_the_launcher_can_read_it():
    bad = {"enabled": True, "reachable": False, "diverged": True, "last_conflicts": 2}
    m = ss.Monitor()
    for _ in range(ss.CONFIRM):
        m.update(ss.problems(BAD_FEED, bad), 2)
    snap = m.snapshot()
    assert snap["message"].isascii() and not set('"\\') & set(snap["message"])
    assert len(snap["message"]) < 256                     # NOTIFYICONDATA.szInfo
    body = json.dumps(snap, separators=(",", ":"))        # as FastAPI writes it
    assert '"ready":true' in body and '"conflicts":2' in body and '"ids":"feed_down,' in body


def test_the_feed_is_probed_rarely_while_healthy(monkeypatch):
    import sources
    calls = []

    class Reg:
        active = "yahoo"
        rows = OK_FEED

        def status(self):
            calls.append(1)
            return self.rows

    reg = Reg()
    monkeypatch.setattr(sources, "registry", reg)
    monkeypatch.setattr(ss, "_feed", None)
    ss._providers(), ss._providers()
    assert len(calls) == 1
    monkeypatch.setattr(ss, "_feed", None)
    reg.rows = BAD_FEED
    ss._providers(), ss._providers()
    assert len(calls) == 3                                # failing: looked at every scan


@pytest.mark.parametrize("raw,want", [("", 60), ("0", 0), ("15", 15), ("abc", 60)])
def test_interval(monkeypatch, raw, want):
    monkeypatch.setenv("SYSTEM_STATUS_INTERVAL", raw)
    assert ss.interval_seconds() == want


# -- since 2026-12-28: our own errors, Google Calendar, pages held back --------------

ERR = [{"id": "aaaaaaaa", "group": 'web crash PORT: TypeError "x" \u0e01 \\ find'}, {"id": "bbbbbbbb", "group": "crisis"}]


def test_our_own_errors_are_a_problem_the_launcher_can_read():
    got = ss.problems(OK_FEED, OK_SYNC, ERR)
    assert list(got) == ["errors_aaaaaaaa"]                        # named after the newest
    text = got["errors_aaaaaaaa"]
    assert text.startswith("2 app errors in 24 h, newest: web crash PORT: TypeError x find")
    assert text.isascii() and not set('"\\') & set(text)


def test_an_error_counts_at_once_and_another_one_is_another_id(caplog):
    m = ss.Monitor()
    caplog.set_level(logging.WARNING, logger="system_status")
    m.update(ss.problems(OK_FEED, OK_SYNC, ERR[1:]))
    assert m.snapshot()["ids"] == "errors_bbbbbbbb"
    m.update(ss.problems(OK_FEED, OK_SYNC, ERR))
    assert m.snapshot()["ids"] == "errors_aaaaaaaa"                # no scan without one: no "all clear" between
    m.update({})
    assert m.snapshot()["ids"] == "" and not caplog.records        # the error log has them already


def test_errors_nobody_files_are_said():
    assert list(ss.problems(OK_FEED, OK_SYNC, None)) == ["errors_off"]
    m = ss.Monitor()
    m.update(ss.problems(OK_FEED, OK_SYNC, None))
    assert m.snapshot()["ids"] == ""                               # a build in progress is not news


def test_calendar_and_pages_held_back():
    held = {**OK_SYNC, "last_result": {"pages": {"skipped": [{"slug": "a"}, {"slug": "b"}]}}}
    got = ss.problems(OK_FEED, held, [], calendar_off=True)
    assert list(got) == ["sync_pages", "gcal_off"] and "2 research pages" in got["sync_pages"]
    assert ss.problems(OK_FEED, {**OK_SYNC, "last_result": None}, []) == {}


def test_every_id_fits_the_launcher():
    bad = {"enabled": True, "reachable": False, "diverged": True, "last_conflicts": 2,
           "last_result": {"pages": {"skipped": [1]}}}
    m = ss.Monitor()
    for errors in ([], [], ERR):
        m.update(ss.problems(BAD_FEED, bad, errors, True), 2)
    snap = m.snapshot()
    assert len(snap["ids"]) < 128                                  # g_statusIds
    assert snap["message"].startswith("2 app errors")              # what came last is not cut off
    assert len(json.dumps(snap)) < 4096                            # checkStatus body


def test_a_look_that_fails_does_not_blind_the_others(monkeypatch):
    def boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(ss, "monitor", ss.Monitor())
    monkeypatch.setattr(ss, "_providers", lambda: BAD_FEED)
    monkeypatch.setattr(ss, "_sync", boom)
    monkeypatch.setattr(ss, "_errors", lambda: ERR)
    monkeypatch.setattr(ss, "_calendar_off", lambda: True)
    for _ in range(ss.CONFIRM):
        ss.scan()
    assert ss.monitor.snapshot()["ids"].split(",") == ["errors_aaaaaaaa", "feed_down", "gcal_off"]
