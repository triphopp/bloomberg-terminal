"""tape_drive.py — the recorded tape on the shared Drive folder, read from any
machine. Two "machines" here = two local cache folders sharing one temp Drive."""
from datetime import date, datetime, timezone

import numpy as np
import pytest

import tape_drive
import tape_store
from analytics import tape_flow

DAY = "2026-12-02"
OPEN_MS = tape_flow.session_origin_ms(date(2026, 12, 2))


@pytest.fixture
def drive(tmp_path, monkeypatch):
    shared = tmp_path / "drive" / "tape"
    monkeypatch.setattr(tape_drive, "root", lambda: shared)
    tape_drive._read_cache.clear()
    return shared


@pytest.fixture
def machines(tmp_path, monkeypatch):
    """Switch which machine's local folder tape_store writes to."""
    def use(name):
        monkeypatch.setattr(tape_store, "CACHE_DIR", tmp_path / name / "tape")
    use("win")
    return use


def row(t, price, side="B"):
    return {"time": str(t), "price": str(price), "volume": "1", "side": side, "trading_session": "RTH"}


def pull(n0, n1, asked=10**6):
    rows = [row(OPEN_MS + i * 100, 10 + i / 1000) for i in range(n0, n1)]
    return tape_store.apply_pull("SPY", DAY, list(reversed(rows)), asked, OPEN_MS + n1 * 100)


def test_pieces_chain_and_another_machine_reads_them(drive, machines):
    pull(0, 5)
    assert tape_drive.upload("SPY", DAY, "win") == {"uploaded": 5, "driveRecords": 5}
    pull(3, 9)
    assert tape_drive.upload("SPY", DAY, "win") == {"uploaded": 4, "driveRecords": 9}
    assert tape_drive.upload("SPY", DAY, "win") == {"uploaded": 0, "driveRecords": 9}    # meta only
    names = sorted(p.name for p in (drive / "SPY" / DAY).iterdir())
    assert names == ["000000000-000000005-win.bin.gz", "000000005-000000009-win.bin.gz"]

    here = tape_store.read_prints("SPY", DAY, drive=False)
    machines("mac")                                     # nothing local on the Mac
    assert tape_store.days("SPY") == [DAY] and tape_store.symbols() == ["SPY"]
    there = tape_store.read_prints("SPY", DAY)
    assert there.tobytes() == here.tobytes()
    meta = tape_store.read_meta("SPY", DAY)
    assert meta["driveRecords"] == 9 and meta["writer"] == "win" and "driveUploaded" not in meta
    # the analysis reads it the same on either machine
    assert tape_flow.day_bars("SPY", DAY).cols["count"].sum() == 9


def test_lease_one_writer_and_takeover(drive):
    drive.mkdir(parents=True)
    assert tape_drive.hold_lease(drive, "win", now=1000)[0]
    assert not tape_drive.hold_lease(drive, "mac", now=1100)[0]          # live: not taken
    assert tape_drive.hold_lease(drive, "win", now=1100)[0]              # renewed
    stale = 1100 + tape_drive.LEASE_STALE_S + 1
    ok, lease = tape_drive.hold_lease(drive, "mac", now=stale)
    assert ok and lease["took_from"] == "win"
    assert not tape_drive.hold_lease(drive, "win", now=stale + 1)[0]


def test_takeover_continues_the_numbering_and_the_old_copy_stays_out(drive, machines):
    pull(0, 5)
    tape_drive.upload("SPY", DAY, "win")
    pull(5, 7)                                          # recorded on Windows, never sent
    machines("mac")
    assert tape_drive.seed_local("SPY", DAY) == 5
    assert tape_store.read_meta("SPY", DAY, drive=False)["driveUploaded"] == 5
    pull(5, 12)                                         # the Mac goes on from record 5
    assert tape_drive.upload("SPY", DAY, "mac") == {"uploaded": 7, "driveRecords": 12}
    machines("win")
    out = tape_drive.upload("SPY", DAY, "win")
    assert "skipped" in out and "12" in out["skipped"]
    # Windows now reads the Drive's longer day, not its own 7 records
    assert len(tape_store.read_prints("SPY", DAY)) == 12


def test_ended_day_is_joined_and_pieces_removed(drive, machines):
    pull(0, 5)
    tape_drive.upload("SPY", DAY, "win")
    pull(5, 8)
    tape_drive.upload("SPY", DAY, "win")
    before = tape_store.read_prints("SPY", DAY, drive=False).tobytes()
    assert tape_drive.join_day("SPY", DAY) == {"joined": 8}
    assert not (drive / "SPY" / DAY).exists() and (drive / "SPY" / f"{DAY}.bin.gz").exists()
    machines("mac")
    tape_drive._read_cache.clear()
    assert tape_store.read_prints("SPY", DAY).tobytes() == before
    assert tape_store.days("SPY") == [DAY]
    assert tape_drive.join_day("SPY", DAY) == {"skipped": "already joined"}


def test_join_waits_for_a_piece_still_syncing(drive, machines):
    pull(0, 5)
    tape_drive.upload("SPY", DAY, "win")
    pull(5, 8)
    tape_drive.upload("SPY", DAY, "win")
    (drive / "SPY" / DAY / "000000005-000000008-win.bin.gz").unlink()     # not arrived yet
    assert "skipped" in tape_drive.join_day("SPY", DAY)
    assert (drive / "SPY" / DAY / "000000000-000000005-win.bin.gz").exists()


def test_chain_prefers_the_longest_piece_and_stops_at_a_gap(tmp_path):
    p = tmp_path
    found = [(0, 5, "b", p / "x"), (0, 5, "a", p / "y"), (5, 9, "a", p / "z"),
             (5, 7, "b", p / "w"), (12, 20, "a", p / "v")]
    picked, end = tape_drive.chain(found)
    assert [q.name for q in picked] == ["y", "z"] and end == 9


def test_a_reader_machine_never_calls_webull(drive, machines, monkeypatch):
    import webull_client as wb
    drive.mkdir(parents=True)
    tape_drive.hold_lease(drive, "win", now=__import__("time").time())
    monkeypatch.setattr(tape_drive, "device", lambda: "mac")
    monkeypatch.setattr(wb, "configured", lambda: True)
    monkeypatch.setattr(wb, "call", lambda *a, **k: pytest.fail("a reader pulled Webull"))
    monkeypatch.setenv("TAPE_INTERVAL", "20")
    rec = tape_store.Recorder()
    assert rec.tick(datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)) == 30.0
    assert rec.state == "reader" and rec.drive["state"] == "reader"
    assert rec.status()["drive"]["lease"]["device"] == "win"


def test_never_role_reads_only(drive, monkeypatch):
    import webull_client as wb
    drive.mkdir(parents=True)
    monkeypatch.setenv("TAPE_RECORDER", "never")
    monkeypatch.setenv("TAPE_INTERVAL", "20")
    monkeypatch.setattr(wb, "configured", lambda: True)
    rec = tape_store.Recorder()
    assert rec.tick(datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)) == 30.0
    assert rec.state == "reader" and tape_drive.read_lease(drive) is None


def test_local_prune_keeps_what_the_drive_has_not_got(drive, machines, monkeypatch):
    old = "2026-11-01"
    for day in (old, "2026-11-02"):
        tape_store.apply_pull("SPY", day, [row(OPEN_MS, 10)], 10**6, OPEN_MS)
    tape_drive.upload("SPY", old, "win")              # sent; 11-02 never was
    rec = tape_store.Recorder()
    rec._maybe_prune(datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))
    assert tape_store.local_days("SPY") == ["2026-11-02"]
    assert tape_store.days("SPY") == [old, "2026-11-02"]          # the Drive still has 11-01


def test_symbol_folder_names_are_checked(drive):
    (drive / "..bad").mkdir(parents=True)
    (drive / "SPY").mkdir()
    assert tape_drive.symbols() == ["SPY"]
    assert tape_store.days("../SPY") == []
