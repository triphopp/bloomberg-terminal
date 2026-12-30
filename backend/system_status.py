"""
SYSTEM STATUS - the quote feed, the cloud sync, Google Calendar and our own errors,
watched without a screen.

Until 2026-12-19 these two were lights in the app header: a problem was seen
only by someone looking at the page. Now this module looks, and says so twice:

  * the backend log, always - one WARNING when a problem starts and one when it
    ends. This is the notice where no launcher runs (macOS, a server started by
    hand);
  * `GET /api/health/status`, answered from memory - `ceres.exe` reads it every
    30 s and shows a tray balloon.

  id              stands while
  feed_down       the active quote provider fails its probe
  sync_offline    sync is on and the cloud folder is missing / a round failed
  sync_diverged   a peer has the same edits and different rows
  sync_conflicts  rows edited on two machines wait for a choice
  sync_pages      research pages both machines hold back from the sync
  gcal_off        Google took the calendar permission back: CAL is not sent
  errors_<id>     logs/errors.jsonl has problems of ours in the last 24 h (since
                  2026-12-28: it held 20 while this said all clear). <id> is the
                  newest one, so another problem is another balloon and the same
                  one again is not. It ends when 24 h passed without any.
  errors_off      that file is not being written (no build of the Rust kernel)

A problem counts after CONFIRM scans in a row and ends on the first clean one:
one slow probe is not an outage. An error that was filed did happen, so it counts
at once - and is not logged again here. `ready` is False until the first CONFIRM scans
are done, so a restarted backend is not read as "all clear".

The feed probe is a call to the vendor. It shares the registry's 30 s cache, and
with no page open it runs every FEED_EVERY_S only (every scan while it fails).

Python, not Rust: it reads the registry and the SQLite sync state, no compute (the
errors are read and counted by the kernel, `bt_native.errlog`).
`SYSTEM_STATUS_INTERVAL` (s, default 60, 0 = off).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone

logger = logging.getLogger("system_status")

DEFAULT_INTERVAL = 60
STARTUP_DELAY = 20
FEED_EVERY_S = 300
CONFIRM = 2


def _plain(text: str, limit: int) -> str:
    """ASCII without quotes or backslashes, for the launcher."""
    text = "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else " " for c in text)
    return " ".join(text.split())[:limit].rstrip()


def problems(providers: list[dict], sync: dict | None, errors: list[dict] | None = (),
             calendar_off: bool = False) -> dict[str, str]:
    """id -> one line. Pure. The lines are ASCII without quotes or backslashes:
    the launcher reads them out of the JSON with a plain string search."""
    out: dict[str, str] = {}
    active = next((p for p in providers if p.get("active")), None)
    if active and not active.get("healthy"):
        spare = any(p.get("healthy") for p in providers) and active.get("auto_failover")
        out["feed_down"] = (
            f"Quote feed {str(active['name']).upper()} is not answering"
            + (" - another feed is serving." if spare else " - prices may be old.")
        )
    if sync and sync.get("enabled"):
        if not sync.get("reachable"):
            out["sync_offline"] = "Cloud sync is offline - edits stay on this machine."
        if sync.get("diverged"):
            out["sync_diverged"] = "Cloud sync: another machine holds different data."
        n = int(sync.get("last_conflicts") or 0)
        if n:
            out["sync_conflicts"] = f"Cloud sync: {n} conflict{'' if n == 1 else 's'} to review."
        held = len(((sync.get("last_result") or {}).get("pages") or {}).get("skipped") or [])
        if held:
            out["sync_pages"] = f"Cloud sync: {held} research page{'' if held == 1 else 's'} not synced."
    if calendar_off:
        out["gcal_off"] = "Google Calendar is disconnected - connect it again in CAL."
    if errors is None:
        out["errors_off"] = "App errors are not being filed - the Rust kernels need a build."
    elif errors:
        n = len(errors)
        out[f"errors_{errors[0]['id']}"] = (
            f"{n} app error{'' if n == 1 else 's'} in 24 h, newest: {_plain(errors[0]['group'], 70)}.")
    return out


def _filed(key: str) -> bool:
    """An error out of logs/errors.jsonl: it happened, and the log has it."""
    return key.startswith("errors_") and key != "errors_off"


class Monitor:
    """Turns scans into problems that start and end. No I/O but the log."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[str, int] = {}         # id -> scans in a row
        self._open: dict[str, dict] = {}        # id -> {id, text, since}
        self._scans = 0
        self._conflicts = 0
        self._checked_at: str | None = None

    def update(self, found: dict[str, str], conflicts: int = 0) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._scans += 1
            self._checked_at = now
            self._seen = {k: self._seen.get(k, 0) + 1 for k in found}
            for key, text in found.items():
                if key in self._open:
                    if key == "sync_conflicts" and conflicts > self._conflicts:
                        logger.warning("STATUS PROBLEM %s: %s", key, text)
                    self._open[key]["text"] = text
                elif self._seen[key] >= (1 if _filed(key) else CONFIRM):
                    self._open[key] = {"id": key, "text": text, "since": now}
                    if not _filed(key):
                        logger.warning("STATUS PROBLEM %s: %s", key, text)
            for key in [k for k in self._open if k not in found]:
                gone = self._open.pop(key)
                if not _filed(key):
                    logger.warning("STATUS OK %s: over (since %s)", key, gone["since"])
            self._conflicts = conflicts

    def snapshot(self) -> dict:
        with self._lock:
            rows = [dict(r) for r in self._open.values()]
            return {
                "ready": self._scans >= CONFIRM,
                "ids": ",".join(r["id"] for r in rows),
                # The newest first: a balloon holds 256 characters.
                "message": " ".join(r["text"] for r in reversed(rows)),
                "conflicts": self._conflicts if "sync_conflicts" in self._open else 0,
                "problems": rows,
                "checked_at": self._checked_at,
            }


monitor = Monitor()
_feed: tuple[float, list[dict]] | None = None
_started = False


def interval_seconds() -> int:
    raw = os.getenv("SYSTEM_STATUS_INTERVAL", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_INTERVAL
    except ValueError:
        logger.warning("SYSTEM_STATUS_INTERVAL=%r is not an integer - using default", raw)
        return DEFAULT_INTERVAL


def _providers() -> list[dict]:
    global _feed
    from sources import registry
    now = time.monotonic()
    if _feed and now - _feed[0] < FEED_EVERY_S:
        active = next((p for p in _feed[1] if p["active"]), None)
        if active and active["healthy"] and active["name"] == registry.active:
            return _feed[1]
    _feed = (now, registry.status())
    return _feed[1]


def _sync() -> dict:
    from routers.sync_router import sync_status
    from sync import oplog
    st = sync_status()
    # Switched on with no cloud folder: the route calls that "not enabled".
    if oplog.enabled() and oplog.root_dir() is None:
        st = {**st, "enabled": True, "reachable": False}
    return st


def _errors() -> list[dict] | None:
    """Our problems of the last day; None = nothing is filing them."""
    import error_log
    import native_ext
    if os.getenv("ERROR_LOG", "").strip().lower() == "off":
        return []
    try:
        return error_log.problems()
    except native_ext.NativeUnavailable:
        return None


def _calendar_off() -> bool:
    """Connected once, and Google refuses the token since. Never connected is no problem."""
    import gcal_sync
    return bool(gcal_sync.status()["revoked"])


def _look(name: str, fn, otherwise):
    """One look that fails must not blind the others."""
    try:
        return fn()
    except Exception as e:
        logger.warning("status: %s could not be read: %s", name, e)
        return otherwise


def scan() -> None:
    sync = _look("cloud sync", _sync, {})
    monitor.update(
        problems(_look("quote feed", _providers, []), sync, _look("errors.jsonl", _errors, []),
                 _look("Google Calendar", _calendar_off, False)),
        int(sync.get("last_conflicts") or 0),
    )


def _loop(interval: int) -> None:
    time.sleep(STARTUP_DELAY)
    while True:
        try:
            scan()
        except Exception as e:      # a failed look is not a problem found; keep looking
            logger.warning("status scan failed: %s", e)
        time.sleep(interval)


def start_background_scan() -> bool:
    global _started
    interval = interval_seconds()
    if _started or not interval:
        return False
    _started = True
    threading.Thread(target=_loop, args=(interval,), name="system-status", daemon=True).start()
    return True
