"""tape_drive.py — the recorded tape on the shared Drive folder, read from any
machine. Two "machines" here = two local cache folders sharing one temp Drive."""
import gzip
import json
from datetime import date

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


def records(n0, n1):
    return np.array([(OPEN_MS + i * 100, 10 + i / 1000, 1.0, 1, 0) for i in range(n0, n1)], dtype=tape_store.RECORD)


def piece(drive, n0, n1, device="win"):
    folder = drive / "SPY" / DAY
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{n0:09d}-{n1:09d}-{device}.bin.gz").write_bytes(gzip.compress(records(n0, n1).tobytes()))


def meta(drive, n):
    (drive / "SPY" / f"{DAY}.json").write_text(json.dumps(
        {"prints": n, "driveRecords": n, "covered": [[OPEN_MS, OPEN_MS + 390 * 60_000]], "gex": []}))


def test_a_day_in_pieces_and_a_joined_day_read_the_same(drive, machines):
    piece(drive, 0, 5)
    piece(drive, 5, 9)
    piece(drive, 12, 20)                                # its predecessor never arrived: left out
    meta(drive, 9)
    machines("mac")                                     # nothing local
    assert tape_store.print_days("SPY") == [DAY] and tape_store.recorded_symbols() == ["SPY"]
    assert tape_store.read_prints("SPY", DAY).tobytes() == records(0, 9).tobytes()
    assert tape_flow.day_bars("SPY", DAY).cols["count"].sum() == 9
    (drive / "SPY" / f"{DAY}.bin.gz").write_bytes(gzip.compress(records(0, 9).tobytes()))
    assert tape_store.read_prints("SPY", DAY).tobytes() == records(0, 9).tobytes()


def test_the_longer_copy_wins(drive, machines):
    folder = tape_store.bin_path("SPY", DAY).parent
    folder.mkdir(parents=True)
    tape_store.bin_path("SPY", DAY).write_bytes(records(0, 7).tobytes())
    piece(drive, 0, 5)
    assert len(tape_store.read_prints("SPY", DAY)) == 7
    piece(drive, 5, 12)
    assert len(tape_store.read_prints("SPY", DAY)) == 12


def test_lease_one_writer_and_takeover(drive):
    drive.mkdir(parents=True)
    assert tape_drive.hold_lease(drive, "win", now=1000)[0]
    assert not tape_drive.hold_lease(drive, "mac", now=1100)[0]          # live: not taken
    assert tape_drive.hold_lease(drive, "win", now=1100)[0]              # renewed
    stale = 1100 + tape_drive.LEASE_STALE_S + 1
    ok, lease = tape_drive.hold_lease(drive, "mac", now=stale)
    assert ok and lease["took_from"] == "win"
    assert not tape_drive.hold_lease(drive, "win", now=stale + 1)[0]


def test_chain_prefers_the_longest_piece_and_stops_at_a_gap(tmp_path):
    p = tmp_path
    found = [(0, 5, "b", p / "x"), (0, 5, "a", p / "y"), (5, 9, "a", p / "z"),
             (5, 7, "b", p / "w"), (12, 20, "a", p / "v")]
    picked, end = tape_drive.chain(found)
    assert [q.name for q in picked] == ["y", "z"] and end == 9


def test_symbol_folder_names_are_checked(drive):
    (drive / "..bad").mkdir(parents=True)
    (drive / "SPY").mkdir()
    assert tape_drive.symbols() == ["SPY"]
    assert tape_store.days("../SPY") == []
