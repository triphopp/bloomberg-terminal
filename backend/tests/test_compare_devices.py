"""scripts/compare_devices.py: which rows differ between two synced machines, and
whether syncing would settle them. Uses the two-device fixture of the op-log tests."""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

import db
from sync import oplog
from tests.test_oplog_sync import _round, _set, _trade, _w, pair  # noqa: F401

_spec = importlib.util.spec_from_file_location(
    "compare_devices", Path(__file__).resolve().parents[1] / "scripts" / "compare_devices.py")
cd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cd)


def _behind_the_log(c, sql, *args):
    """A write the capture triggers do not see — how a row drifts."""
    with _w(c):
        c.execute("UPDATE _sync_guard SET active=1")
        c.execute(sql, args)
        c.execute("UPDATE _sync_guard SET active=0")


def _diff(a, b, names="AB"):
    here = cd.snapshot(a, names[0])
    there = json.loads(json.dumps(cd.snapshot(b, names[1]), default=str))  # as it arrives through the file
    return here, there, cd.compare(a, here, there)


def test_synced_machines_have_nothing_to_report(pair):
    a, b, root, aid = pair
    _trade(a, aid); _trade(b, aid, symbol="AOT.BK")
    _round(a, b, root)
    here, there, res = _diff(a, b)
    assert not any(res.values())
    assert here["fingerprint"] == there["fingerprint"]


def test_drifted_row_names_the_field_and_the_side_off_the_log(pair):
    a, b, root, aid = pair
    tid = _trade(a, aid)
    _round(a, b, root)
    _behind_the_log(b, "UPDATE trades SET price_entry = 11 WHERE id = ?", tid)
    [d] = _diff(a, b)[2]["trades"]
    assert (d["kind"], d["key"], d["fields"]) == ("DRIFTED", tid, ["price_entry"])
    assert (d["mine_ok"], d["theirs_ok"]) == (True, False)
    [d] = _diff(b, a, "BA")[2]["trades"]          # seen from the other machine: same culprit
    assert (d["mine_ok"], d["theirs_ok"]) == (False, True)


def test_row_missing_on_one_side_is_drift(pair):
    a, b, root, aid = pair
    tid = _trade(a, aid)
    _round(a, b, root)
    _behind_the_log(b, "DELETE FROM trades WHERE id = ?", tid)
    [d] = _diff(a, b)[2]["trades"]
    assert d["kind"] == "DRIFTED" and d["theirs"] is None and d["theirs_ok"] is False


def test_an_edit_still_travelling_is_waiting_not_drift(pair):
    a, b, root, aid = pair
    tid = _trade(a, aid)
    _round(a, b, root)
    new = _trade(a, aid, symbol="CPALL.BK")
    _set(a, tid, price_entry=12.0)
    oplog.sync_once(a, "A", root)           # B has not read these two yet
    for x, y, names in ((a, b, "AB"), (b, a, "BA")):
        assert {d["key"]: d["kind"] for d in _diff(x, y, names)[2]["trades"]} == {tid: "WAITING", new: "WAITING"}


def test_drift_under_a_travelling_edit_is_still_found(pair):
    """The case the sync status cannot show: it compares only at equal vectors."""
    a, b, root, aid = pair
    tid = _trade(a, aid)
    _round(a, b, root)
    _behind_the_log(b, "UPDATE trades SET volume = 1 WHERE id = ?", tid)
    _set(a, tid, price_entry=12.0)
    oplog.sync_once(a, "A", root)
    [d] = _diff(a, b)[2]["trades"]
    assert d["kind"] == "DRIFTED" and d["theirs_ok"] is False


def test_stamp_and_type_differences_are_not_called_drift(pair):
    a, b, root, aid = pair
    t1, t2 = _trade(a, aid), _trade(a, aid, symbol="AOT.BK")
    _set(a, t2, note="5")
    _round(a, b, root)
    _behind_the_log(b, "UPDATE trades SET updated_at = '2020-01-01' WHERE id = ?", t1)
    here, there, _ = _diff(a, b)
    there["tables"]["trades"]["rows"][t2]["note"] = 5
    res = cd.compare(a, here, there)["trades"]
    assert {d["key"]: d["kind"] for d in res} == {t1: "STAMP ONLY", t2: "TYPE ONLY"}


def test_snapshot_works_on_a_read_only_connection_and_changes_nothing(pair, tmp_path):
    a, b, root, aid = pair
    _trade(a, aid)
    ro = db.connect(tmp_path / "a.db", readonly=True)
    try:
        before = a.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0]
        snap = cd.snapshot(ro, "A")
        assert snap["pending"] == before and len(snap["tables"]["trades"]["rows"]) == 1
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("DELETE FROM trades")
    finally:
        ro.close()


def test_reads_the_backend_database_whatever_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "portfolio.db").write_bytes(b"")
    monkeypatch.setattr(cd, "DB_PATH", Path("portfolio.db"))
    assert cd.db_file() == (cd.BACKEND / "portfolio.db").resolve()


def test_a_database_without_op_log_is_refused_in_words(tmp_path):
    db.connect(tmp_path / "other.db").close()
    with pytest.raises(SystemExit, match="never synced"):
        cd.take(tmp_path / "other.db")


def test_export_refuses_the_repository(pair, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cd, "DB_PATH", tmp_path / "a.db")
    target = cd.REPO / "device.json"
    assert cd.cmd_export(type("A", (), {"out": str(target)})) == 1
    assert "refused" in capsys.readouterr().out and not target.exists()


def test_export_then_diff_through_files(pair, tmp_path, monkeypatch, capsys):
    a, b, root, aid = pair
    tid = _trade(a, aid)
    _round(a, b, root)
    _behind_the_log(b, "UPDATE trades SET price_entry = 11 WHERE id = ?", tid)
    out = tmp_path / "out" / "B.json"
    monkeypatch.setattr(cd, "DB_PATH", tmp_path / "b.db")
    monkeypatch.setenv("OPLOG_DEVICE_ID", "B")
    assert cd.cmd_export(type("A", (), {"out": str(out)})) == 0
    monkeypatch.setattr(cd, "DB_PATH", tmp_path / "a.db")
    monkeypatch.setenv("OPLOG_DEVICE_ID", "A")
    assert cd.cmd_diff(type("A", (), {"file": str(out), "full": False})) == 2
    text = capsys.readouterr().out
    assert "price_entry: here 10.0 | there 11.0" in text and "B no longer matches the log" in text
