"""db._pool_key: the DB path is resolved once per DB_PATH (Path.resolve costs
125-160 µs on Windows, every get_db()), while a replaced file still gets a new
key — the stat that notices it runs every time.

Does not use pytest's `tmp_path`: this box denies access to the system temp root.
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import db  # noqa: E402


def test_resolved_once_and_a_replaced_file_gets_a_new_key(monkeypatch):
    root = Path(__file__).parent / "_tmp"
    root.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(dir=root))
    try:
        target = scratch / "k.db"
        target.write_bytes(b"one")
        monkeypatch.setattr(db, "DB_PATH", target)
        monkeypatch.setattr(db, "_resolved_paths", {})
        calls = []
        real = Path.resolve
        monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: calls.append(self) or real(self, *a, **k))

        first = db._pool_key()
        assert db._pool_key() == first and len(calls) == 1
        assert first[0] == str(real(target))

        target.unlink()
        assert db._pool_key()[1] is None                  # missing file: not poolable
        target.write_bytes(b"two, a restored copy")
        assert db._pool_key() != first and len(calls) == 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
