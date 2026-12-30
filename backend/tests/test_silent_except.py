"""An `except` that says nothing hides the problem from logs/errors.jsonl.

What was left silent on 2026-12-27 was read one by one: closing, parsing one cell, a
setting that need not be there. A new one logs, raises, or uses its exception; the
numbers here only go down. A missing table or file that is normal goes through
`absent.warn_unless_absent`, which still reports a locked database and a broken file.

Since 2026-12-28 `logger.debug` does not count (nothing writes that level anywhere: 12
handlers hid behind it), and a file or a request that failed is looked at too (`FAILS`).
The 81 of those were read one by one the next day: 16 now speak, the rest are a file that
may be gone, a folder being listed or cleaned, a date being parsed.
"""
import ast
import json
from pathlib import Path

import pytest

import absent

BACKEND = Path(__file__).resolve().parents[1]
BUDGET = Path(__file__).with_name("silent_except_budget.json")
SKIP = {"tests", "scripts", "native", "backups", ".venv", "cache", "evidence", "__pycache__"}
#: Broad, or an SQLite error a lock raises too.
HIDES = {None, "Exception", "BaseException", "OperationalError", "DatabaseError"}
#: A file or a request that failed.
FAILS = {"OSError", "IOError", "RequestException", "ConnectionError", "Timeout", "HTTPError", "URLError"}
SAYS = {"info", "warning", "error", "exception", "critical"}


def _names(node):
    if isinstance(node, ast.Tuple):
        return {n for e in node.elts for n in _names(e)}
    return {None if node is None else getattr(node, "attr", None) or getattr(node, "id", "?")}


def _parts(node):
    """`node` and what is in it, without the calls that only log at debug level."""
    if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "debug":
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _parts(child)


def _speaks(handler: ast.ExceptHandler) -> bool:
    for n in (n for s in handler.body for n in _parts(s)):
        if isinstance(n, ast.Raise) or (isinstance(n, ast.Name) and n.id == handler.name):
            return True
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in SAYS:
            return True
    return False


def silent(source: str) -> list[int]:
    return [h.lineno for h in ast.walk(ast.parse(source))
            if isinstance(h, ast.ExceptHandler) and _names(h.type) & (HIDES | FAILS) and not _speaks(h)]


def test_the_scan_sees_what_it_should():
    code = "try: a()\nexcept {}: {}\n"
    assert silent(code.format("Exception", "pass")) and silent(code.format("(KeyError, sqlite3.OperationalError)", "x = 1"))
    assert not silent(code.format("Exception as e", "log.warning('%s', e)"))
    assert silent(code.format("Exception as e", "log.debug('%s', e)")) and silent(code.format("OSError", "pass"))
    assert not silent(code.format("Exception as e", "log.debug('x'); note = str(e)"))
    assert not silent(code.format("Exception", "raise")) and not silent(code.format("ValueError", "pass"))


def test_no_new_silent_except():
    now = {}
    for path in BACKEND.rglob("*.py"):
        rel = path.relative_to(BACKEND)
        if not SKIP & set(rel.parts) and (lines := silent(path.read_text(encoding="utf-8"))):
            now[rel.as_posix()] = lines
    budget = json.loads(BUDGET.read_text(encoding="utf-8"))
    more = {f: lines for f, lines in now.items() if len(lines) > budget.get(f, 0)}
    assert not more, f"an except here says nothing (allowed: {[budget.get(f, 0) for f in more]}): {more}"
    less = {f: len(now.get(f, [])) for f, n in budget.items() if len(now.get(f, [])) < n}
    assert not less, f"fewer than allowed — lower {BUDGET.name} to: {less}"


@pytest.mark.parametrize("exc, said", [
    (Exception("no such table: loans"), False), (Exception("duplicate column name: x"), False),
    (FileNotFoundError(2, "x"), False), (Exception("database is locked"), True), (PermissionError(13, "x"), True)])
def test_only_what_is_normal_stays_quiet(exc, said, caplog):
    import logging
    absent.warn_unless_absent(logging.getLogger("t.absent"), exc, "rows of %s", "loans")
    assert ("rows of loans" in caplog.text) is said


def test_a_locked_database_is_reported_by_the_period_lock(caplog):
    import sqlite3

    import period_lock

    class Locked:
        def execute(self, *a):
            raise sqlite3.OperationalError("database is locked")

    assert period_lock.closed_through(Locked(), "acc") is None
    assert "database is locked" in caplog.text


def test_rows_a_merge_could_not_store_are_counted(caplog):
    import sqlite3

    from sync import restore
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE loans (id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT)")
    rows = [{"id": str(i), "name": None if i else "kept", "updated_at": "2026"} for i in range(3)]
    assert restore._upsert(conn, "loans", ["id"], rows) == 1
    assert "loans: 2 row(s) of the merge not stored: NOT NULL" in caplog.text
