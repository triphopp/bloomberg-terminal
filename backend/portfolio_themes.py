"""Which theme each holding belongs to — the user's own list, kept outside the code (2026-12-24).

PORT → ANALYTICS → ROTATION used to read the themes and their symbols from a table in
`portfolio_rotation.py`. A stock bought after the last edit of that table fell into OTHER (a Thai
one into TH LEGACY) without a word, and a public repository listed what the user holds. Now the
code knows two names only — BASE_THEME and UNPLACED — and everything else is in one file the user
edits from the chart:

    {"v": 1, "updated": "...",
     "themes": [{"name": "MEMORY", "view": "why it is held"}, ...],   # chart order
     "symbols": {"MU": "MEMORY", ...},                                # symbol → theme
     "sectors": {"SOXX": "Information Technology", ...}}               # ETF / future → what it holds

**Never put a symbol or a theme back into code, and never guess a theme from a sector:** a theme is
the view the user is betting on. A symbol nobody has placed is `UNPLACED`, whatever its market, and
the chart names it.

A file, never a table: `<SYNC_DIR>/rotation-themes/themes.json`, so every machine draws the same
chart, with a twin in `backend/cache/rotation-themes/` for when the Drive is away. The newer of the
two is read and both are written. A copy that exists but cannot be read stops a write: writing over
it would lose the list.

Python, not Rust: a small file store behind FastAPI, no arithmetic.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

SUBDIR = "rotation-themes"
FILE = "themes.json"
REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_ROOT = Path(__file__).resolve().parent / "cache" / SUBDIR

BASE_THEME = "TH LEGACY"     # the static base, drawn apart from the mix
UNPLACED = "OTHER"           # nobody has said yet
BASE_VIEW = "Thai stocks carried over, barely traded — the base, not a view"
UNPLACED_VIEW = "not placed in a theme yet"

NAME_MAX = 13                # what the chart's label column holds
VIEW_MAX = 160
SECTOR_MAX = 40
_SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.=^&_-]{0,19}$")

_lock = threading.RLock()


class Unreadable(RuntimeError):
    """A copy of the list exists and cannot be read."""


def clean_symbol(value: object) -> str:
    return str(value or "").strip().upper().removesuffix(".BK")


def empty_doc() -> dict:
    return {"v": 1, "updated": "", "themes": [], "symbols": {}, "sectors": {}}


# ── where ─────────────────────────────────────────────────────────────────────

def drive_root() -> Optional[Path]:
    """`<SYNC_DIR>/rotation-themes` when this machine has the shared folder, else None."""
    try:
        from sync import config as sync_config
        base = sync_config.sync_dir()
    except Exception:  # noqa: BLE001
        return None
    if not base or not base.is_dir():
        return None
    folder = base / SUBDIR
    try:
        folder.resolve().relative_to(REPO_ROOT)
        return None                     # never inside the repository
    except (ValueError, OSError):
        return folder


def _paths() -> list[Path]:
    shared = drive_root()
    return [r / FILE for r in ([shared] if shared else []) + [LOCAL_ROOT]]


def _read(path: Path) -> Optional[dict]:
    """The list in `path`; None when there is no file."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise Unreadable(f"{path.name} in {path.parent}: {exc}") from exc
    if not (isinstance(doc, dict) and isinstance(doc.get("themes"), list)
            and isinstance(doc.get("symbols"), dict) and isinstance(doc.get("sectors"), dict)):
        raise Unreadable(f"{path.name} in {path.parent}: not a theme list")
    return {**empty_doc(), **doc}


def _newest(strict: bool) -> dict:
    found = []
    for path in _paths():
        try:
            doc = _read(path)
        except Unreadable as exc:
            if strict:
                raise
            logger.warning("rotation themes: %s", exc)
            continue
        if doc is not None:
            found.append(doc)
    return max(found, key=lambda d: str(d["updated"]), default=empty_doc())


def load() -> dict:
    with _lock:
        return _newest(strict=False)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _change(edit: Callable[[dict], None]) -> dict:
    """Read the newest list, change it, write every copy."""
    with _lock:
        doc = _newest(strict=True)
        edit(doc)
        doc["updated"] = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        text = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True)
        for path in _paths():
            _write(path, text)
        return doc


# ── changes (ValueError = refused, the message is for the user) ───────────────

def _symbol(value: object) -> str:
    sym = clean_symbol(value)
    if not _SYMBOL.match(sym):
        raise ValueError("ชื่อหุ้นไม่ถูกต้อง")
    return sym


def theme_names(doc: dict) -> list[str]:
    """What a symbol can be placed in, in chart order."""
    return [BASE_THEME, *(t["name"] for t in doc["themes"])]


def place(symbol: str, theme: Optional[str]) -> dict:
    """Put a symbol in a theme; None takes it out again."""
    sym = _symbol(symbol)

    def edit(doc: dict) -> None:
        if not theme:
            doc["symbols"].pop(sym, None)
        elif theme not in theme_names(doc):
            raise ValueError(f"ไม่มีธีมชื่อ {theme}")
        else:
            doc["symbols"][sym] = theme
    return _change(edit)


def place_sector(symbol: str, sector: Optional[str]) -> dict:
    """Say what an ETF or a future holds; None goes back to its stored sector."""
    sym = _symbol(symbol)
    label = " ".join(str(sector or "").split())
    if len(label) > SECTOR_MAX:
        raise ValueError(f"ชื่อ sector ยาวได้ไม่เกิน {SECTOR_MAX} ตัวอักษร")

    def edit(doc: dict) -> None:
        if label:
            doc["sectors"][sym] = label
        else:
            doc["sectors"].pop(sym, None)
    return _change(edit)


def save_theme(name: str, view: str) -> dict:
    """Add a theme at the end, or change the view of one that exists."""
    clean = " ".join(str(name or "").split()).upper()
    line = " ".join(str(view or "").split())
    if not clean or len(clean) > NAME_MAX:
        raise ValueError(f"ชื่อธีมต้องมี 1–{NAME_MAX} ตัวอักษร")
    if clean in (BASE_THEME, UNPLACED):
        raise ValueError(f"{clean} เป็นชื่อที่ระบบใช้อยู่")
    if len(line) > VIEW_MAX:
        raise ValueError(f"มุมมองยาวได้ไม่เกิน {VIEW_MAX} ตัวอักษร")

    def edit(doc: dict) -> None:
        for t in doc["themes"]:
            if t["name"] == clean:
                t["view"] = line
                return
        doc["themes"].append({"name": clean, "view": line})
    return _change(edit)


def drop_theme(name: str) -> dict:
    """Remove a theme no symbol is in."""
    def edit(doc: dict) -> None:
        if name not in [t["name"] for t in doc["themes"]]:
            raise ValueError(f"ไม่มีธีมชื่อ {name}")
        held = sorted(s for s, t in doc["symbols"].items() if t == name)
        if held:
            raise ValueError(f"{name} ยังมีหุ้นอยู่ ({', '.join(held)}) ย้ายออกก่อน")
        doc["themes"] = [t for t in doc["themes"] if t["name"] != name]
    return _change(edit)
