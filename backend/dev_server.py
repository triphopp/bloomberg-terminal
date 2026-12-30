"""The backend with auto-reload — `uvicorn --reload`, minus its Windows stall.

    python dev_server.py [--port 9317]

`uvicorn --reload` swaps its worker on Windows by sending it CTRL_C_EVENT and
waiting for it to leave. Started the way the launcher starts it — no console
window, output to a log file — that event reaches the worker late. Measured
2026-10-06 on this backend: the change is seen at 0.3 s, the worker logs
"Shutting down" at 10.6 s and 16.2 s, and until then the OLD code keeps
answering. (Without --timeout-graceful-shutdown it then waited for the quote
stream to close, which never happens, and the backend hung for good.)

This runs the same reloader and the same server with one difference: on
Windows the old worker is terminated, not asked. Nothing is lost by that here —
the lifespan has no shutdown step, SQLite commits are atomic, and a backend
without reload is already restarted with `os._exit` (dev_status.request_restart)
and ended by the launcher's job object. The listening socket belongs to this
process, so a request that arrives during the swap waits for the new worker
instead of being refused.

It also keeps the Rust kernels current (2026-12-24): on start it builds
`bt_native` in the background when the installed build is missing or older than
the checkout (`native/bt_native/build.py --if-needed`), and it reloads the
worker when a new build lands, whoever built it (this, a pull's hook, an agent).

Elsewhere uvicorn's own restart (SIGTERM) is already prompt and is left alone.
"""
from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import log_setup

BUILD_KERNELS = Path(__file__).resolve().parent / "native" / "bt_native" / "build.py"


def _children(pid: int | None) -> list:
    """Every live descendant of `pid` (psutil.Process objects); empty without
    psutil — then only cpu_pool.exit_with_parent cleans up after a reload."""
    if pid is None:
        return []
    try:
        import psutil
        return psutil.Process(pid).children(recursive=True)
    except Exception:
        return []


def installed_kernels() -> tuple:
    """What tells one installed bt_native from the next: its library files with
    their time and size. () when it is not installed, or is being replaced."""
    importlib.invalidate_caches()
    try:
        spec = importlib.util.find_spec("bt_native")
        if spec is None or not spec.origin:
            return ()
        files = [p for p in Path(spec.origin).parent.iterdir() if p.suffix in (".pyd", ".so")]
        return tuple(sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files))
    except (OSError, ImportError, ValueError):
        return ()


class KernelWatch:
    """changed() is the new library files, once, when another build of the
    kernels is in place: seen twice the same, so never one half written."""

    def __init__(self, read=installed_kernels) -> None:
        self._read = read
        self._running = self._last = read()

    def changed(self) -> list[Path]:
        now, before = self._read(), self._last
        self._last = now
        if not now or now != before or now == self._running:
            return []
        self._running = now
        return [Path(name) for name, *_ in now]


def build_kernels_if_needed() -> None:
    """Runs beside the server, which answers meanwhile. Its output goes where
    ours does (logs/backend.log); a failure is said there and stops nothing."""
    try:
        subprocess.run([sys.executable, str(BUILD_KERNELS), "--if-needed"],
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        logging.getLogger("dev_server").warning("bt_native build did not start: %s", exc)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=9317)
    parser.add_argument("--host", default="127.0.0.1")
    # The app to serve, as uvicorn takes it. Only tests point it elsewhere.
    parser.add_argument("--app", default="main:app", help=argparse.SUPPRESS)
    args = parser.parse_args()

    log_setup.install(errors=False)   # the worker alone writes logs/errors.jsonl
    import uvicorn
    from uvicorn._subprocess import get_subprocess
    from uvicorn.supervisors import ChangeReload

    kernels = KernelWatch()

    class Reload(ChangeReload):  # WatchFiles when installed, else mtime polling
        def should_restart(self):
            # Comes round at least every ~5 s when nothing is saved (yield_on_timeout).
            return super().should_restart() or kernels.changed() or None

        def restart(self) -> None:
            if sys.platform != "win32":
                return super().restart()
            # Windows kills the worker alone: whatever it started (cpu_pool and
            # slip_ocr pool workers, ~180 MB to ~1 GB each) is left running.
            # Those pools also exit with their parent (cpu_pool.exit_with_parent);
            # this takes any other child of the old worker down with it.
            children = _children(self.process.pid)
            self.process.terminate()
            self.process.join()
            for child in children:
                try:
                    child.kill()
                except Exception:
                    pass
            self.process = get_subprocess(config=self.config, target=self.target, sockets=self.sockets)
            self.process.start()

    here = Path.cwd().resolve()   # the long form: the watcher reports paths that way
    sys.path.insert(0, str(here))
    # /api/dev/status: a save is "about to be reloaded", not stale code.
    os.environ["BT_BACKEND_RELOAD"] = "1"
    config = uvicorn.Config(
        args.app,
        host=args.host,
        port=args.port,
        reload=True,
        reload_dirs=[str(here)],
        # Not part of the running server: saving a test must not bounce the backend.
        # Absolute — uvicorn tests an exclude against absolute paths — and only
        # folders that exist: it tries a missing one as a glob, which an absolute
        # path is not allowed to be.
        reload_excludes=[str(here / d) for d in ("tests", "scripts") if (here / d).is_dir()],
        # For the stop that IS asked (Ctrl+C in a console): do not wait on open streams.
        timeout_graceful_shutdown=3,
        # log_setup gives both processes one format (the worker through main.py).
        log_config=None,
    )
    server = uvicorn.Server(config)
    sock = config.bind_socket()
    if args.app == "main:app":
        threading.Thread(target=build_kernels_if_needed, daemon=True).start()
    Reload(config, target=server.run, sockets=[sock]).run()


# The reload worker is spawned by multiprocessing, which imports this file again.
if __name__ == "__main__":
    main()
