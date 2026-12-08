"""The scheduled NAV job: back up the DB, then run the daily NAV pipeline.

Runs from Windows Task Scheduler whether or not the terminal is open
(scripts/register_capture_task.ps1). Steps:

  1. Back up portfolio.db once a day (SQLite online backup — safe while the
     backend writes) to backend/backups/daily/, keeping the newest 14.
  2. If the backend is running, ask IT to run the pipeline
     (POST /api/v2/portfolio/nav/capture): Yahoo is then reached through the
     backend's own gate and the two processes never fetch at the same time.
  3. Otherwise run the pipeline here (nav_pipeline.daily): FX and closes only
     where missing, today's observed snapshot, option greeks, restatement.

Every step is a no-op once done for the day, so running it again — at logon,
after a missed start, on a retry — costs no requests.

Run from backend/:  python -m scripts.capture_nav
Exit code 1 when today has no observed snapshot (Task Scheduler shows it).
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

KEEP_BACKUPS = int(os.getenv("NAV_BACKUP_KEEP", "14"))
# 127.0.0.1, not localhost: Python tries ::1 first and the backend listens on
# IPv4 only, which costs ~2 s per request on Windows.
API = os.getenv("NAV_CAPTURE_API_URL", "http://127.0.0.1:9317").rstrip("/")


def log(msg: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def backup(db_path: Path, today: str) -> Path | None:
    """One copy per day; older than the newest KEEP_BACKUPS removed."""
    folder = BACKEND / "backups" / "daily"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"portfolio-{today}.db"
    if target.exists():
        return None
    tmp = target.with_suffix(".db.part")
    src = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)  # db-ok: read-only source of the backup
    dst = sqlite3.connect(str(tmp))  # db-ok: backup file
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    tmp.replace(target)
    for old in sorted(folder.glob("portfolio-*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return target


def backend_up() -> bool:
    try:
        with urllib.request.urlopen(f"{API}/health", timeout=3) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def via_backend() -> dict:
    req = urllib.request.Request(f"{API}/api/v2/portfolio/nav/capture", method="POST", data=b"")
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    from config import DB_PATH

    today = datetime.now().strftime("%Y-%m-%d")
    db_path = Path(DB_PATH)
    if not db_path.is_absolute():
        db_path = BACKEND / db_path
    try:
        b = backup(db_path, today)
        log(f"backup: {b}" if b else "backup: today's copy exists")
    except Exception as exc:  # noqa: BLE001 — a failed backup must not stop the capture
        log(f"backup FAILED: {type(exc).__name__}: {exc}")

    if backend_up():
        log(f"backend is up at {API}: running the pipeline there")
        try:
            report = via_backend()
        except Exception as exc:  # noqa: BLE001
            log(f"backend call failed ({type(exc).__name__}); running here instead")
            report = None
    else:
        report = None
    if report is None:
        import yahoo_gate  # noqa: F401 — the same concurrency cap + health log as the backend
        import upstream_health
        upstream_health.install()
        import db
        db.init_portfolio_v2()  # idempotent: the NAV tables exist even before the backend's first start
        import nav_pipeline
        report = nav_pipeline.daily(who="scheduled")
    log("report: " + json.dumps(report, default=str))

    from db import get_db
    with get_db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM nav_observed WHERE snapshot_date = ?", (today,)).fetchone()[0]
    log(f"observed rows for {today}: {n}")
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(main())
