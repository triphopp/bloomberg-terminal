"""Monthly fact sheet — built by itself once a month has closed.

Every `FACT_SHEET_CHECK_INTERVAL` seconds (default 6 h) it looks for last
month-end's sheet of each scope in `FACT_SHEET_SCOPES` (default `all`, the
personal book; comma-separated, `fund:<id>` allowed) and builds the ones that
are missing, from the 2nd of the month (the month-end close and the restated
NAV are in by then). A build that fails is not retried for a day; nothing is
retried when xelatex is missing. `FACT_SHEET_AUTO=0` turns it off.

It only writes PDFs into the fact-sheet folder (outside the repository) — no
table, no alert.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = 6 * 3600
STARTUP_DELAY = 600
RETRY_AFTER_S = 24 * 3600
_started = False
_failed_at: dict[str, float] = {}


def enabled() -> bool:
    return os.getenv("FACT_SHEET_AUTO", "1").strip().lower() not in ("0", "false", "off", "no")


def scopes() -> list[str]:
    raw = os.getenv("FACT_SHEET_SCOPES", "all")
    return [s.strip() for s in raw.split(",") if s.strip()] or ["all"]


def interval_seconds() -> int:
    try:
        return max(600, int(os.getenv("FACT_SHEET_CHECK_INTERVAL", "") or DEFAULT_INTERVAL))
    except ValueError:
        return DEFAULT_INTERVAL


def due(today: date, existing: set[str], scope: str) -> date | None:
    """Last month-end, when its sheet for `scope` is not built yet and the month has settled."""
    from fact_sheet.builder import scope_slug
    from fact_sheet.metrics import last_month_end

    if today.day < 2:
        return None
    target = last_month_end(today)
    # the file is named by the last NAV day on or before month-end, which may be a weekday before it
    prefix = f"fact-sheet_{scope_slug(scope)}_{target.strftime('%Y-%m')}-"
    return None if any(f.startswith(prefix) for f in existing) else target


def run_once(today: date | None = None) -> list[str]:
    import fact_sheet

    today = today or date.today()
    from fact_sheet.builder import xelatex
    if not xelatex():
        return []
    root = fact_sheet.output_root()
    existing = {p.name for p in root.glob("fact-sheet_*.pdf")}
    built = []
    for scope in scopes():
        target = due(today, existing, scope)
        if target is None:
            continue
        key = f"{scope}:{target}"
        if time.time() - _failed_at.get(key, 0) < RETRY_AFTER_S:
            continue
        try:
            res = fact_sheet.build(as_of=target, account_id=scope)
            built.append(res["pdf"])
        except Exception as e:  # noqa: BLE001 — a failed month must not stop the loop
            _failed_at[key] = time.time()
            logger.warning("fact sheet %s %s not built: %s", scope, target, e)
    return built


def _loop(interval: int) -> None:
    time.sleep(STARTUP_DELAY)
    from fact_sheet.builder import xelatex
    if not xelatex():
        logger.info("fact sheet: xelatex not found — monthly build off on this machine")
        return
    while True:
        try:
            run_once()
        except Exception:
            logger.exception("fact sheet: monthly check failed")
        time.sleep(interval)


def start_background() -> None:
    global _started
    if _started:
        return
    if not enabled():
        logger.info("fact sheet: monthly build disabled (FACT_SHEET_AUTO=0)")
        return
    _started = True
    threading.Thread(target=_loop, args=(interval_seconds(),), daemon=True, name="fact-sheet").start()
