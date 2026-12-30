"""
"Not there yet" is normal; anything else is not.

A reader that answers "nothing" when its table or file does not exist used to answer
the same when the database was locked or the file was broken: a closed period read as
open, a peer's rows as none. It calls this in its `except`, which logs all but the
normal case. The answer of the caller does not change.

Python, not Rust: it sorts Python's own exceptions.
"""
from __future__ import annotations

import logging

_NORMAL = ("no such table", "duplicate column name")


def warn_unless_absent(logger: logging.Logger, exc: BaseException, what: str, *args) -> None:
    if isinstance(exc, FileNotFoundError) or any(n in str(exc) for n in _NORMAL):
        return
    logger.warning(what + ": %s", *args, exc)
