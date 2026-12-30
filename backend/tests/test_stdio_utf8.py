"""stdio_utf8: a log line in Thai must be written, not raise, on a cp1252 machine."""
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _run(code: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, timeout=60)


def test_print_of_thai_raises_without_it():
    out = _run("print('\\u0e17\\u0e33')")
    assert out.returncode != 0 and b"UnicodeEncodeError" in out.stderr


def test_print_and_logging_write_utf8_with_it():
    out = _run("import stdio_utf8, logging; logging.basicConfig(); "
               "print('\\u0e17\\u0e33'); logging.warning('\\u0e17\\u0e33'); print('\\ud800')")
    assert out.returncode == 0, out.stderr
    assert "ทำ" in out.stdout.decode("utf-8") and "ทำ" in out.stderr.decode("utf-8")
    assert b"\\ud800" in out.stdout


def test_main_imports_it_first():
    body = (BACKEND / "main.py").read_text(encoding="utf-8")
    first = next(l for l in body.splitlines() if l.startswith(("import ", "from ")))
    assert first.startswith("import stdio_utf8")
