"""
One log format for the whole backend: every line has its time, level and logger.

Measured 2026-12-27 on `logs/backend.log`: 5.8% of 162,099 lines had a time —
uvicorn writes its own lines without one, and `print()` has none — so a request
could be dated to about ten minutes. 84% of the lines were access lines, 99.7%
of those a 200, and 96% of the ERROR lines were yfinance saying that a symbol
has no earnings dates. `install()`:

  * sends uvicorn, warnings and uncaught thread exceptions through the root logger;
  * keeps access lines that failed (status >= 400), drops the rest
    (ACCESS_LOG=all keeps them; slow ones are in logs/latency.jsonl anyway);
  * calls yfinance's own errors INFO: the failed call is already in
    logs/upstream.jsonl, and the caller of it says whether it mattered;
  * files WARNING and above in logs/errors.jsonl (error_log.py → bt_native.errlog).

Import it before the routers. `errors=False` for a process that only starts
another one (dev_server.py's parent), so that one process writes that file.

Python, not Rust: it configures Python's own `logging`.
"""
from __future__ import annotations

import logging
import os
import sys
import threading

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

#: Set on an exception our own handler has logged, so uvicorn's second copy of
#: the same traceback is dropped (starlette always raises it again).
LOGGED_MARK = "_ceres_logged"


class AccessFilter(logging.Filter):
    """uvicorn.access: args = (client, method, path, http version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if os.getenv("ACCESS_LOG", "").strip().lower() == "all":
            return True
        try:
            return int(record.args[4]) >= 400
        except (TypeError, IndexError, ValueError, KeyError):
            return True


class SecondCopyFilter(logging.Filter):
    """uvicorn.error: "Exception in ASGI application" for what we already logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if isinstance(record.exc_info, tuple) else None
        return not getattr(exc, LOGGED_MARK, False)


class QuietVendorFilter(logging.Filter):
    """yfinance: an ERROR of theirs is a missing figure, not an error of the app."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno > logging.INFO:
            record.levelno, record.levelname = logging.INFO, "INFO"
        return True


def _add_filter(name: str, new: logging.Filter) -> None:
    log = logging.getLogger(name)
    if not any(type(f) is type(new) for f in log.filters):
        log.addFilter(new)


def _thread_hook(args: threading.ExceptHookArgs) -> None:
    if issubclass(args.exc_type, SystemExit):
        return
    name = args.thread.name if args.thread else "?"
    logging.getLogger("thread").error(
        "thread %s ended by an exception", name,
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def _main_hook(kind, exc, tb) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, exc, tb)
        return
    logging.getLogger("api").critical("process ended by an exception", exc_info=(kind, exc, tb))


def install(errors: bool = True) -> None:
    logging.basicConfig(level=logging.INFO, format=FORMAT)
    # uvicorn gave its loggers handlers of their own, with a format without a time.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        log = logging.getLogger(name)
        log.handlers.clear()
        log.propagate = True
    _add_filter("uvicorn.access", AccessFilter())
    _add_filter("uvicorn.error", SecondCopyFilter())
    _add_filter("yfinance", QuietVendorFilter())
    logging.captureWarnings(True)
    threading.excepthook = _thread_hook
    sys.excepthook = _main_hook
    if errors:
        import error_log
        error_log.install()
