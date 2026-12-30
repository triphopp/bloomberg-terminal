"""A throttle every process on this machine honours.

`yahoo_gate` caps concurrency inside ONE process. The scheduled capture
(scripts/capture_nav.py) is a second process on the same IP, and Yahoo limits
by IP: if the backend was just answered 429, a capture starting a minute later
must not add to it, and the other way round. The state lives in SQLite
(`upstream_cooldown`), the one thing both processes already share.

Background fetchers call `active()` before going out and `trip()` when they
are throttled. Interactive requests in the backend do not wait on it — a
cooldown only defers work nobody is looking at.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import absent

logger = logging.getLogger(__name__)

YAHOO = "yahoo"
DEFAULT_MINUTES = 15


def _now() -> datetime:
    return datetime.now(timezone.utc)


def active(source: str = YAHOO, conn=None) -> Optional[str]:
    """The ISO time the cooldown ends, or None when the source may be called."""
    def q(c):
        row = c.execute("SELECT until FROM upstream_cooldown WHERE source = ?", (source,)).fetchone()
        if not row:
            return None
        until = row[0]
        try:
            return until if datetime.fromisoformat(until) > _now() else None
        except ValueError:
            return None

    try:
        if conn is not None:
            return q(conn)
        from db import get_db
        with get_db() as c:
            return q(c)
    except Exception as e:  # noqa: BLE001 — a missing table must not stop a caller
        absent.warn_unless_absent(logger, e, "cooldown of %s (called as if there were none)", source)
        return None


def trip(source: str = YAHOO, minutes: int = DEFAULT_MINUTES, reason: str = "",
         set_by: str = "", conn=None) -> str:
    """Start (or extend) a cooldown. Never shortens one already running."""
    until = (_now() + timedelta(minutes=minutes)).isoformat()

    def w(c):
        c.execute(
            """INSERT INTO upstream_cooldown (source, until, reason, set_by) VALUES (?, ?, ?, ?)
               ON CONFLICT(source) DO UPDATE SET
                   until  = MAX(upstream_cooldown.until, excluded.until),
                   reason = excluded.reason, set_by = excluded.set_by""",
            (source, until, reason[:200], set_by[:60]),
        )

    try:
        if conn is not None:
            w(conn)
        else:
            from db import get_db
            with get_db() as c:
                w(c)
        logger.warning("upstream cooldown %s until %s (%s, by %s)", source, until, reason, set_by)
    except Exception as e:  # noqa: BLE001
        absent.warn_unless_absent(logger, e, "write of the %s cooldown", source)
    return until
