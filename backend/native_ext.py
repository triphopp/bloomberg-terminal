"""Loads the Rust kernels (backend/native/bt_native) — or says why numpy runs.

One crate holds every kernel as a submodule (`bt_native.iv`, …), each with its
own KERNEL_VERSION. A caller asks for one:

    from native_ext import load
    _native, NATIVE_STATUS = load("iv", 2)   # (submodule or None, "rust" | why not)

and keeps a numpy twin for when it gets None. A build is refused, and numpy
runs, when it is:
  * not installed                  -> build it (scripts/setup.sh step 4)
  * of another KERNEL_VERSION      -> the call changed; rebuild
  * older than the sources         -> SOURCE_HASH (stamped by build.rs over
                                      src/*.rs) differs from the checkout's;
                                      a pull changed a kernel, rebuild
The hash check is skipped when the sources are absent (an installed wheel run
outside the repo). Nothing here is imported by a kernel; it only reads files.
"""
from __future__ import annotations

import importlib
import logging
from pathlib import Path
from types import ModuleType
from typing import Optional

log = logging.getLogger(__name__)

CRATE = Path(__file__).resolve().parent / "native" / "bt_native"
SOURCES = CRATE / "src"
CORE_SOURCES = CRATE.parent / "bt_core" / "src"
REBUILD_HINT = "python backend/native/bt_native/build.py"


def source_hash(src_dir: Optional[Path] = None, core_dir: Optional[Path] = None) -> Optional[str]:
    """FNV-1a 64, the same as build.rs: per .rs file sorted by name,
    `<name> 0x00 <bytes without CR> 0x00`, then bt_core's sources (compiled
    into the same build) as `bt_core/<name> …`. None when there are no sources.
    Any other `src_dir` without `core_dir` hashes that directory alone."""
    if src_dir is None:
        src_dir = SOURCES
    if core_dir is None and src_dir.resolve() == (CRATE / "src").resolve():
        core_dir = CORE_SOURCES
    files = sorted(p for p in src_dir.glob("*.rs")) if src_dir.is_dir() else []
    if not files:
        return None
    core_files = sorted(p for p in core_dir.glob("*.rs")) if core_dir and core_dir.is_dir() else []
    h = 0xCBF29CE484222325
    mask = 0xFFFFFFFFFFFFFFFF

    def feed(data: bytes) -> None:
        nonlocal h
        for b in data:
            h = ((h ^ b) * 0x100000001B3) & mask

    for path in files:
        feed(path.name.encode("utf-8") + b"\x00")
        feed(path.read_bytes().replace(b"\r", b"") + b"\x00")
    for path in core_files:
        feed(b"bt_core/" + path.name.encode("utf-8") + b"\x00")
        feed(path.read_bytes().replace(b"\r", b"") + b"\x00")
    return f"{h:016x}"


def _import_crate() -> ModuleType:
    return importlib.import_module("bt_native")


def load(kernel: str, version: int) -> tuple[Optional[ModuleType], str]:
    """(bt_native.<kernel> or None, status). Status is "rust" or the reason."""
    try:
        crate = _import_crate()
    except ImportError:
        return None, f"not installed ({REBUILD_HINT})"
    module = getattr(crate, kernel, None)
    if module is None:
        return None, f"build has no '{kernel}' kernel ({REBUILD_HINT})"
    got = getattr(module, "KERNEL_VERSION", None)
    if got != version:
        return None, f"{kernel} kernel version {got} != {version} ({REBUILD_HINT})"
    want = source_hash()
    if want is not None and getattr(crate, "SOURCE_HASH", None) != want:
        return None, f"built from older source than native/bt_native/src ({REBUILD_HINT})"
    return module, "rust"


def load_logged(kernel: str, version: int) -> tuple[Optional[ModuleType], str]:
    """load(), warning in the log when a build exists but is refused."""
    module, status = load(kernel, version)
    if module is None and not status.startswith("not installed"):
        log.warning("bt_native %s; using numpy.", status)
    return module, status
