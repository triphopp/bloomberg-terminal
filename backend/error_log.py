"""
Hands every WARNING and above to the Rust kernel that keeps `logs/errors.jsonl`.

What the file holds, what makes two records the same problem, redaction, repeats,
rotation and the report are all in `native/bt_native/src/errlog.rs`. Here is only
what Rust cannot reach: a handler of Python's own `logging` that takes the
exception apart into text. The exception is found even when the caller did not
pass `exc_info`: a `logger.warning("x failed: %s", exc)` inside its `except` is
most of our code, and it used to lose the traceback.

A caller may say more through `extra=`: `group` (its own idea of the same
problem) and `trace` (a stack that is not Python's, from the browser).

No twin: without a current build of the kernel nothing is filed, one line says so,
and `logs/backend.log` still has every record. ERROR_LOG=<path> moves the file,
`off` turns it off. Read it with `python backend/scripts/error_report.py`.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import sys
import time
import traceback
from pathlib import Path

import native_ext

ERRLOG_KERNEL_VERSION = 2
BACKEND = Path(__file__).resolve().parent
LOG_PATH = Path(os.getenv("ERROR_LOG") or (BACKEND.parent / "logs" / "errors.jsonl"))


def kernel():
    """bt_native.errlog, or NativeUnavailable (main.py answers 503 with the command)."""
    return native_ext.require("errlog", ERRLOG_KERNEL_VERSION)


def problems(hours: float = 24, warnings_from: int = 10) -> list[dict]:
    """Our own problems a person should be told of, the newest one first: ERRORs, and
    WARNINGs that came `warnings_from` times (`errlog.problems`). What the status
    monitor itself logged is about the feed and the sync, which it says already."""
    got = json.loads(kernel().problems(str(LOG_PATH), time.time(), hours, warnings_from))
    return [p for p in got if not p["group"].startswith("system_status ")]


def _clock() -> tuple[float, int]:
    now = time.time()
    return now, time.localtime(now).tm_gmtoff


def _chain(exc: BaseException | None) -> list[tuple[str, str]]:
    """(module, type) of the exception and of what it was raised from."""
    out: list[tuple[str, str]] = []
    while exc is not None and len(out) < 10:
        out.append((type(exc).__module__, type(exc).__name__))
        exc = exc.__cause__ or exc.__context__
    return out


class ErrorLogHandler(logging.Handler):
    """`Handler.handle` holds this handler's lock around emit: the kernel needs none."""

    def __init__(self, path: Path = LOG_PATH, **options) -> None:
        super().__init__(logging.WARNING)
        self.log = kernel().ErrorLog(str(path), str(BACKEND), **options)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            info = record.exc_info
            if not isinstance(info, tuple) or info[1] is None:
                info = sys.exc_info()
            exc = info[1]
            trace = getattr(record, "trace", None) or \
                ("".join(traceback.format_exception(*info)) if exc is not None else "")
            self.log.take(*_clock(), record.levelname, record.name, record.funcName or "",
                          record.getMessage(), _chain(exc), trace, getattr(record, "group", None))
        except Exception:  # noqa: BLE001 — reporting a problem must not cause one
            self.handleError(record)

    def close(self) -> None:
        with self.lock:
            try:
                self.log.flush(*_clock())
            except Exception:  # noqa: BLE001 — the process is ending
                pass
        super().close()


def install() -> ErrorLogHandler | None:
    """One handler on the root logger; a second call returns the first."""
    root = logging.getLogger()
    have = next((h for h in root.handlers if isinstance(h, ErrorLogHandler)), None)
    if have or os.getenv("ERROR_LOG", "").strip().lower() == "off":
        return have
    try:
        handler = ErrorLogHandler()
    except native_ext.NativeUnavailable as exc:
        logging.getLogger("error_log").warning("logs/errors.jsonl is not written: %s", exc)
        return None
    root.addHandler(handler)
    atexit.register(handler.close)
    return handler
