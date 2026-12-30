"""
Writing backend/.env (Python: a small file edit, nothing to compute).

One writer for whoever changes a setting from the screen: ASK's provider keys and
storage (routers/news_ai.py, ask_sessions.py) and SETTINGS (app_settings.py). Every
line it was not asked about stays as it is.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from threading import Lock

ENV_FILE = Path(__file__).resolve().parent / ".env"

_lock = Lock()


def read(path: Path | None = None) -> dict[str, str]:
    """NAME → value as the file has it now; a missing file has none."""
    from dotenv import dotenv_values

    return {k: v or "" for k, v in dotenv_values(path or ENV_FILE).items()}


def write(updates: dict[str, str], path: Path | None = None, live: bool = True) -> None:
    """Set NAME=value lines. `live` also sets them in this process, whose environment
    outranks the file; without it the value waits for the next start."""
    path = path or ENV_FILE
    with _lock:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            lines = []
        for name, value in updates.items():
            pattern = re.compile(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=")
            hits = [i for i, line in enumerate(lines) if pattern.match(line)]
            if hits:
                lines[hits[0]] = f"{name}={value}"
                for extra in reversed(hits[1:]):
                    del lines[extra]
            else:
                lines.append(f"{name}={value}")
        tmp = path.with_name(path.name + ".tmp")
        # Keys are in it: readable by this user only, as setup.sh leaves the file itself.
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
        if live:
            os.environ.update(updates)
