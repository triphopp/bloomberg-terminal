"""Loads the Rust kernels (backend/native/bt_native) — or says why numpy runs.

One crate holds every kernel as a submodule (`bt_native.iv`, …), each with its
own KERNEL_VERSION. A caller asks for one:

    from native_ext import load
    _native, NATIVE_STATUS = load("iv", 2)   # (submodule or None, "rust" | why not)

A kernel written since 2026-12-24 has no Python twin: its caller asks with
`require("name", 1)`, which raises NativeUnavailable (main.py answers 503 with
the build command). The older ones still run their numpy twin when they get
None, until it is removed (memory/plans/rust-migration.md). A build is refused
when it is:
  * not installed                  -> build it (scripts/setup.sh step 4; a
                                      pull and dev_server.py do it themselves)
  * of another KERNEL_VERSION      -> the call changed; rebuild
  * older than its sources         -> KERNEL_SOURCE_HASHES[kernel] (build.rs:
                                      src/<kernel>.rs, + the bt_core sources
                                      it uses, `_core_uses`)
                                      differs from the checkout's; rebuild.
                                      Per kernel: an edit to one kernel, or
                                      to lib.rs, leaves the others on Rust.
                                      (A build without per-kernel hashes is
                                      checked as a whole, SOURCE_HASH.)
The hash check is skipped when the sources are absent (an installed wheel run
outside the repo). Nothing here is imported by a kernel; it only reads files.

Every load_logged() is recorded (`report()`, GET /api/health/native), so a
kernel running on numpy shows in the UI instead of only in the log.
"""
from __future__ import annotations

import importlib
import logging
import threading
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


def _fnv_files(entries: list[tuple[bytes, Path]]) -> str:
    h = 0xCBF29CE484222325
    mask = 0xFFFFFFFFFFFFFFFF
    for prefix, path in entries:
        for b in prefix + path.name.encode("utf-8") + b"\x00" + path.read_bytes().replace(b"\r", b"") + b"\x00":
            h = ((h ^ b) * 0x100000001B3) & mask
    return f"{h:016x}"


def _core_uses(kernel: str, file_name: str) -> bool:
    """Which bt_core sources a kernel is built from — build.rs `core_uses`."""
    if kernel in ("acct", "book"):
        return True
    return kernel in ("iv", "riskline", "paths") and file_name == "option_model.rs"


def kernel_hash(kernel: str, src_dir: Optional[Path] = None, core_dir: Optional[Path] = None) -> Optional[str]:
    """The hash build.rs stamps for one kernel: src/<kernel>.rs, then the
    bt_core sources it uses as `bt_core/<name>`. None when the file is absent."""
    if src_dir is None:
        src_dir = SOURCES
    if core_dir is None and src_dir.resolve() == (CRATE / "src").resolve():
        core_dir = CORE_SOURCES
    own = src_dir / f"{kernel}.rs"
    if not own.is_file():
        return None
    entries = [(b"", own)]
    if core_dir is not None and core_dir.is_dir():
        entries += [(b"bt_core/", p) for p in sorted(core_dir.glob("*.rs")) if _core_uses(kernel, p.name)]
    return _fnv_files(entries)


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
    per_kernel = getattr(crate, "KERNEL_SOURCE_HASHES", None)
    if isinstance(per_kernel, dict):
        want = kernel_hash(kernel)
        if want is not None and per_kernel.get(kernel) != want:
            return None, f"built from older source than native/bt_native/src/{kernel}.rs ({REBUILD_HINT})"
        return module, "rust"
    want = source_hash()
    if want is not None and getattr(crate, "SOURCE_HASH", None) != want:
        return None, f"built from older source than native/bt_native/src ({REBUILD_HINT})"
    return module, "rust"


def build_status() -> str:
    """"rust" when the installed build holds every kernel of this checkout, built
    from its current source — or what is wrong, naming the kernels. For
    scripts/setup.sh: asking one caller (it was `iv`) calls a build current that
    lacks the kernels added since. The kernels are the files in src/, so a new one
    is covered without a list here; needs no backend package. No KERNEL_VERSION
    check: a build of this very source has this source's versions."""
    try:
        crate = _import_crate()
    except ImportError:
        return f"not installed ({REBUILD_HINT})"
    names = sorted(p.stem for p in SOURCES.glob("*.rs") if p.stem != "lib") if SOURCES.is_dir() else []
    missing = [n for n in names if getattr(crate, n, None) is None]
    per_kernel = getattr(crate, "KERNEL_SOURCE_HASHES", None)
    problems = []
    if missing:
        problems.append(f"build has no {', '.join(missing)}")
    if isinstance(per_kernel, dict):
        stale = [n for n in names if n not in missing and per_kernel.get(n) != kernel_hash(n)]
        if stale:
            problems.append(f"older source: {', '.join(stale)}")
    elif names and getattr(crate, "SOURCE_HASH", None) != source_hash():
        problems.append("older source")
    return f"{'; '.join(problems)} ({REBUILD_HINT})" if problems else "rust"


# kernel -> {"version", "status"} for every load_logged() in this process.
_loaded: dict[str, dict] = {}
_loaded_lock = threading.Lock()


def load_logged(kernel: str, version: int) -> tuple[Optional[ModuleType], str]:
    """load(), warning in the log when there is no usable build, and recorded
    for report()."""
    module, status = load(kernel, version)
    if module is None:
        log.warning("bt_native %s; using numpy.", status)
    with _loaded_lock:
        _loaded[kernel] = {"version": version, "status": status}
    return module, status


class NativeUnavailable(RuntimeError):
    """A kernel with no Python twin was asked for and this machine has no
    current build of it. main.py turns it into a 503 that says what to run."""

    def __init__(self, kernel: str, status: str) -> None:
        self.kernel, self.status = kernel, status
        super().__init__(f"Rust kernel '{kernel}' is not available: {status}. "
                         f"Run {REBUILD_HINT}, then restart the backend.")


_required: dict[tuple[str, int], ModuleType] = {}


def require(kernel: str, version: int) -> ModuleType:
    """The kernel, or NativeUnavailable: for callers that have no Python twin.
    Call it where the kernel is used, not at import: a missing build then costs
    that one answer and not the backend's start."""
    module = _required.get((kernel, version))
    if module is None:
        module, status = load_logged(kernel, version)
        if module is None:
            raise NativeUnavailable(kernel, status)
        _required[(kernel, version)] = module
    return module


def report() -> dict:
    """What this process runs, kernel by kernel, for GET /api/health/native.

    `engine` is fixed when the kernel's module is imported (a loaded .pyd
    cannot be swapped): "rust" or "numpy". `rebuild_needed` is checked now —
    the sources changed after the build in use, so the numbers come from the
    previous code until a rebuild + restart. `degraded` lists kernels that
    are on numpy — no build at all included — or whose build is stale."""
    try:
        crate = _import_crate()
    except ImportError:
        crate = None
    per_kernel = getattr(crate, "KERNEL_SOURCE_HASHES", None) if crate is not None else None
    with _loaded_lock:
        loaded = {k: dict(v) for k, v in _loaded.items()}
    kernels = []
    for name, info in sorted(loaded.items()):
        engine = "rust" if info["status"] == "rust" else "numpy"
        want = kernel_hash(name)
        stale = bool(isinstance(per_kernel, dict) and want is not None and per_kernel.get(name) != want)
        kernels.append({"kernel": name, "version": info["version"], "engine": engine,
                        "status": info["status"], "rebuild_needed": stale})
    installed = crate is not None
    degraded = [k["kernel"] for k in kernels
                if k["engine"] == "numpy" or k["rebuild_needed"]]
    return {"installed": installed, "rebuild_hint": REBUILD_HINT, "kernels": kernels,
            "degraded": degraded}
