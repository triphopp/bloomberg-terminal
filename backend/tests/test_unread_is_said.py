"""What could not be read is not "there is none" (memory/reports/silent-errors-2026-12-28-risk-report.md).

Each of these answered an unreadable source with an empty value the rest of the app took
for a fact: no dividends, nobody pulling, nothing archived, a machine never seen before.
"""
import logging
import threading
from types import SimpleNamespace

import pytest


# ── the op-log identity ──────────────────────────────────────────────────────

@pytest.fixture()
def device(tmp_path, monkeypatch):
    monkeypatch.delenv("OPLOG_DEVICE_ID", raising=False)
    from sync import oplog
    return oplog, tmp_path / "book.db", tmp_path / ".oplog_device_book"


def test_a_machine_keeps_its_name(device):
    oplog, db, _ = device
    first = oplog.device_id(db)
    assert first and oplog.device_id(db) == first


def test_an_identity_that_cannot_be_read_is_never_replaced(device, monkeypatch):
    oplog, db, file = device
    first = oplog.device_id(db)
    path = type(file)
    real = path.read_text

    def locked(self, *a, **k):
        if self == file:
            raise PermissionError(13, "used by another process")
        return real(self, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(path, "read_text", locked)
        with pytest.raises(PermissionError):
            oplog.device_id(db)
    assert file.read_text(encoding="utf-8").strip() == first


# ── dividends the market paid ────────────────────────────────────────────────

@pytest.fixture()
def dividends(monkeypatch):
    import dividend_check
    from sources import market_data
    monkeypatch.setattr(dividend_check, "_cache", {})
    monkeypatch.setattr(dividend_check, "_failed", {})
    clock = SimpleNamespace(now=1_000_000.0, asked=0, answer=[])
    monkeypatch.setattr(dividend_check.time, "time", lambda: clock.now)

    def ask(_symbol):
        clock.asked += 1
        if isinstance(clock.answer, Exception):
            raise clock.answer
        return clock.answer

    monkeypatch.setattr(market_data, "get_dividends", ask)
    return dividend_check, clock


def test_yahoo_failing_is_not_a_stock_that_pays_nothing(dividends):
    dc, clock = dividends
    clock.answer = ConnectionError("no route")
    with pytest.raises(dc.MarketUnread):
        dc._market_dividends("PTT.BK")
    with pytest.raises(dc.MarketUnread):
        dc._market_dividends("PTT.BK")
    assert clock.asked == 1                                  # not asked again at once
    clock.now += dc._RETRY_S + 1
    clock.answer = [SimpleNamespace(ex_date="2026-03-01", amount=1.4)]
    assert dc._market_dividends("PTT.BK") == clock.answer    # and not held for six hours


def test_a_payer_that_turns_empty_is_unread_and_a_non_payer_is_not(dividends):
    dc, clock = dividends
    clock.answer = []
    assert dc._market_dividends("BRK-B") == []
    clock.answer = [SimpleNamespace(ex_date="2026-03-01", amount=1.4)]
    dc._market_dividends("PTT.BK")
    clock.now += dc._TTL + 1
    clock.answer = []
    with pytest.raises(dc.MarketUnread):
        dc._market_dividends("PTT.BK")


# ── the cache's waiters ──────────────────────────────────────────────────────

def test_who_waits_on_a_failed_load_gets_its_error():
    from cache import TTLCache
    cache, started, go, seen = TTLCache(ttl=60), threading.Event(), threading.Event(), []

    def load():
        started.set()
        go.wait(5)
        raise ValueError("the vendor refused")

    def ask():
        try:
            seen.append(cache.get_or_set("k", load))
        except ValueError as exc:
            seen.append(str(exc))

    threads = [threading.Thread(target=ask)]
    threads[0].start()
    assert started.wait(5)
    threads.append(threading.Thread(target=ask))
    threads[1].start()
    threads[1].join(0.2)                                     # it is waiting on the first one
    go.set()
    for t in threads:
        t.join(5)
    assert seen == ["the vendor refused"] * 2
    assert cache.get_or_set("k", lambda: 7) == 7             # and the next one starts afresh


# ── files on the Drive ───────────────────────────────────────────────────────

def test_a_lease_that_cannot_be_read_is_not_a_free_one(tmp_path, monkeypatch):
    import tape_drive
    assert tape_drive.read_lease(tmp_path) is None
    lease = tmp_path / tape_drive.LEASE_FILE
    lease.write_text('{"device": "b"}', encoding="utf-8")
    assert tape_drive.read_lease(tmp_path) == {"device": "b"}
    path = type(lease)

    def locked(self, *a, **k):
        raise PermissionError(13, "the Drive is syncing it")

    monkeypatch.setattr(path, "read_text", locked)
    with pytest.raises(OSError):
        tape_drive.read_lease(tmp_path)


def test_oi_not_listed_is_normal_and_a_key_error_is_not():
    import option_oi
    assert option_oi.has_none(LookupError("no listed options"))
    assert option_oi.has_none(option_oi.NoOpenInterest("shut"))
    assert not option_oi.has_none(KeyError("openInterest"))


def test_a_sync_folder_that_cannot_be_used_is_named_once(tmp_path, monkeypatch, caplog):
    from sync import config
    folder = tmp_path / config.FOLDER_NAME
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.write_text("a file where the folder should be", encoding="utf-8")
    monkeypatch.setattr(config, "_refused", set())
    monkeypatch.setattr(config, "_gdrive_roots", lambda: [tmp_path])
    with caplog.at_level(logging.WARNING):
        assert config._autodetect_dir() is None and config._autodetect_dir() is None
    assert len(caplog.records) == 1 and "cannot be used" in caplog.text
