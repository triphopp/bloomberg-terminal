"""gex_log.py — one GEX reading per OI capture, kept per day, shared between machines."""
import json
from datetime import datetime, timezone

import pytest

import chain_store
import gex_log

DAY = "2026-12-22"
AFTER = datetime(2026, 12, 22, 22, 0, tzinfo=timezone.utc)     # 17:00 ET
DURING = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)    # 11:00 ET


@pytest.fixture
def drive(tmp_path, monkeypatch):
    shared = tmp_path / "drive" / "gex-readings"
    monkeypatch.setattr(gex_log, "drive_root", lambda: shared)
    monkeypatch.setattr(gex_log, "LIST_TTL_S", 0)
    return shared


@pytest.fixture
def machine(tmp_path, monkeypatch):
    def use(name):
        monkeypatch.setattr(gex_log, "CACHE_DIR", tmp_path / name)
        monkeypatch.setattr(gex_log, "_device", lambda: name)
    use("win")
    return use


def reading(at, net=1.0, **more):
    return {"capturedAt": at, "net": net, "spot": 100.0, **more}


def test_two_machines_write_their_own_file_and_read_both(drive, machine):
    assert gex_log.add("MSFT", DAY, reading("b", 2.0))
    assert not gex_log.add("MSFT", DAY, reading("b", 9.0))              # one per capture
    machine("mac")
    assert gex_log.days("MSFT") == [DAY] and gex_log.symbols() == ["MSFT"]
    assert gex_log.add("MSFT", DAY, reading("a", 1.0))
    assert [r["net"] for r in gex_log.readings("MSFT", DAY)] == [1.0, 2.0]
    assert sorted(p.name for p in (drive / "MSFT").iterdir()) == [f"{DAY}.mac.json", f"{DAY}.win.json"]


def test_a_reading_from_the_chain_only_stands_in():
    chain, live = reading("z", 5.0, **{"from": "chain"}), reading("a", 1.0)
    assert gex_log.merge([chain]) == [chain]
    assert gex_log.merge([chain], [live]) == [live]


def test_a_day_written_while_the_drive_was_away_is_sent_later(tmp_path, monkeypatch, machine):
    monkeypatch.setattr(gex_log, "drive_root", lambda: None)
    gex_log.add("MSFT", DAY, reading("a"))
    shared = tmp_path / "drive"
    monkeypatch.setattr(gex_log, "drive_root", lambda: shared)
    assert gex_log.send_backlog() == 1 and gex_log.send_backlog() == 0
    assert json.loads((shared / "MSFT" / f"{DAY}.win.json").read_text())["gex"][0]["capturedAt"] == "a"


def test_unreadable_files_and_bad_names_give_nothing(machine):
    gex_log.add("MSFT", DAY, reading("a"))
    gex_log._path("MSFT", DAY).write_text("{half")
    assert gex_log.readings("MSFT", DAY) == []
    assert gex_log.days("../x") == [] and gex_log.days("^SPX") == [] and gex_log.days("BH.BK") == []
    with pytest.raises(ValueError):
        gex_log.add("../x", DAY, reading("a"))


def test_the_drive_folder_is_never_inside_the_repository(monkeypatch):
    from sync import config as sync_config
    monkeypatch.setattr(sync_config, "sync_dir", lambda: gex_log.REPO_ROOT)
    assert gex_log.drive_root() is None


@pytest.fixture
def chains(monkeypatch):
    docs = {DAY: {"at": "1", "quotedShare": 0.9}, "2026-12-21": {"at": "1", "quotedShare": 0.05},
            "2026-12-25": {"at": "1", "quotedShare": 0.9}}
    monkeypatch.setattr(chain_store, "sessions", lambda s: {d: ["last"] for d in docs})
    monkeypatch.setattr(chain_store, "load", lambda s, d: docs[d])
    asked = []

    def measure(symbol, day, now, saved=None):
        asked.append((day, saved))
        return reading("c", 7.0, **{"from": "chain"})

    monkeypatch.setattr(gex_log, "_measure", measure)
    return docs, asked


def test_backfill_reads_finished_sessions_with_a_usable_chain(chains, machine):
    docs, asked = chains
    assert gex_log.backfill("MSFT", set(), DURING) == []                 # 12-22 is not over, 12-21 thin
    assert gex_log.backfill("MSFT", set(), AFTER) == [DAY]
    assert asked == [(DAY, DAY)]                                         # 12-25 is a holiday: never read
    assert gex_log.readings("MSFT", DAY)[0]["from"] == "chain"
    # the thin chain is read again only once a later one replaced it
    docs["2026-12-21"] = {"at": "2", "quotedShare": 0.8}
    assert gex_log.backfill("MSFT", {DAY}, AFTER) == ["2026-12-21"]


def test_record_only_files_the_session_under_way(monkeypatch, machine):
    import option_oi
    monkeypatch.setattr(gex_log, "_measure", lambda *a, **k: reading("c"))
    snap = {"sessionDate": "2026-12-21", "capturedAt": "c"}
    monkeypatch.setattr(option_oi, "load", lambda s: snap)
    assert not gex_log.record("MSFT", DURING)
    snap["sessionDate"] = DAY
    assert gex_log.record("MSFT", DURING) and not gex_log.record("MSFT", DURING)
    snap["sessionDate"] = "2026-12-25"                                  # a holiday shows the last session's OI
    assert not gex_log.record("MSFT", datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc))
