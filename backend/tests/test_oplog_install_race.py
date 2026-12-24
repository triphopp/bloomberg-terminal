"""sync/oplog.py install() while another process uses the same database.

It runs at every backend start, and a second process may start at the same
moment (2026-12-19: a reload of the app beside two pytest runs that do
`import main`). It dropped and re-created its triggers one statement at a time,
so the two met between a DROP and a CREATE and one died with "trigger … already
exists"; a write landing in that gap was never captured for sync.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import db

BACKEND = Path(__file__).resolve().parent.parent

# What main.py does, on the database PORTFOLIO_DB names. The path is checked
# first: these children must never reach the real one.
CHILD = """
import os, sys, time
import db
assert os.path.samefile(db.DB_PATH, sys.argv[1]), db.DB_PATH
print("ready", flush=True)
sys.stdin.readline()
for _ in range(int(sys.argv[2])):
    db.init_oplog_layer()
    time.sleep(float(sys.argv[3]))
"""


@pytest.fixture()
def path(tmp_path, monkeypatch):
    p = tmp_path / "race.db"
    monkeypatch.setattr(db, "DB_PATH", p)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()
    db.init_oplog_layer()
    yield p
    db.close_pool()


@pytest.fixture()
def spawn(path):
    children = []

    def start(rounds: int, pause: float = 0) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", CHILD, str(path), str(rounds), str(pause)], cwd=BACKEND,
                             env={**os.environ, "PORTFOLIO_DB": str(path)}, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        children.append(p)
        return p

    yield start
    for p in children:
        if p.poll() is None:
            p.kill()
        p.communicate()


def _release(*children: subprocess.Popen) -> None:
    """Start them together, once every one has finished importing."""
    for p in children:
        line = p.stdout.readline().strip()
        assert line == "ready", p.communicate()[1]
    for p in children:
        p.stdin.write("go\n")
        p.stdin.flush()


def _triggers(path) -> dict[str, str]:
    c = db.connect(path)
    try:
        return {r[0]: r[1] for r in c.execute(
            r"SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name LIKE '%\_oplog\_%' ESCAPE '\'")}
    finally:
        c.close()


def test_two_processes_install_at_once(path, spawn):
    before = _triggers(path)
    assert before
    a, b = spawn(10), spawn(10)
    _release(a, b)
    for p in (a, b):
        _, err = p.communicate(timeout=120)
        assert p.returncode == 0, err[-1500:]
    assert _triggers(path) == before


def test_a_write_during_install_is_still_captured(path, spawn):
    child = spawn(30, 0.03)     # the pause lets the writer in between two installs
    _release(child)
    c = db.connect(path)
    written = set()
    try:
        while child.poll() is None:
            key = f"acct-{len(written)}"
            c.execute("INSERT INTO portfolio_accounts(id,name,currency) VALUES(?,?,?)", (key, key, "THB"))
            c.commit()
            written.add(key)
            time.sleep(0.002)       # a writer, not a hog: the child needs the lock too
        assert child.returncode == 0, child.communicate()[1][-1500:]
        captured = {r[0] for r in c.execute(
            "SELECT row_key FROM sync_pending WHERE table_name='portfolio_accounts'")}
    finally:
        c.close()
    assert len(written) >= 10       # it did write while the child installed
    assert written - captured == set()
