"""Write stdout / stderr as UTF-8, whatever the machine's code page.

On Windows a redirected stdout (ceres.exe sends ours to logs/backend.log) opens
in the ANSI code page, cp1252 here. A `print()` of Thai text then raises
UnicodeEncodeError, and a print inside an `except` takes the fallback after it
down too: `/api/stock/search` answered 500 to Thai queries that Yahoo had
refused, 15 times between 2026-12-17 and 2026-12-24.

Import this module FIRST in an entry point. A character that still cannot be
written is escaped, never raised: a log line must not break what it reports on.

Python, not Rust: it configures the interpreter's own streams.
"""
import sys


def install() -> None:
    for stream in (sys.stdout, sys.stderr):
        # None without a console (pythonw); a test's capture may lack reconfigure.
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="backslashreplace")


install()
