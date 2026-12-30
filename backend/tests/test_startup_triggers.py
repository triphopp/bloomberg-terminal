"""Start-up drops its triggers and makes them again; nobody else may see the gap.

Statement by statement, a second process starting beside this one fails on "already
exists" and stays down, and a write between the DROP and the CREATE is neither audited
nor carried to the ledger. The op-log's were fixed on 2026-12-19; 138 others were not."""
import importlib
import re
from contextlib import contextmanager
from pathlib import Path

import pytest


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "start.db"))
    import config
    import db
    importlib.reload(config)
    yield importlib.reload(db)
    monkeypatch.undo()
    importlib.reload(config)
    importlib.reload(db)


def test_a_trigger_made_again_is_never_missing_for_others(fresh_db, monkeypatch):
    main = (Path(fresh_db.__file__).parent / "main.py").read_text(encoding="utf-8")
    steps = [getattr(fresh_db, n) for n in re.findall(r"^(init_\w+)\(\)", main, re.M) if hasattr(fresh_db, n)]
    assert len(steps) > 10
    for step in steps:
        step()

    dropped, made, real = set(), set(), fresh_db.get_db

    @contextmanager
    def watched():
        with real() as conn:
            def note(sql):
                if (m := re.match(r"\s*(DROP|CREATE) TRIGGER (?:IF EXISTS )?(\w+)", sql)) and m[2] != "IF":
                    if m[1] == "CREATE":
                        made.add(m[2])
                    elif not conn.in_transaction:
                        dropped.add(m[2])
            conn.set_trace_callback(note)
            try:
                yield conn
            finally:
                conn.set_trace_callback(None)

    monkeypatch.setattr(fresh_db, "get_db", watched)
    for step in steps:                       # the second start: every trigger is there already
        step()
    assert len(made) > 100
    assert not dropped & made, "begin with _in_one_go(conn), db.py"
