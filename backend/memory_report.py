"""What this backend process holds in memory — GET /api/dev/memory.

Built 2026-11-26 to answer "should the caches get a byte limit?" with a
measurement instead of a guess. Every `TTLCache` registers itself
(`cache._REGISTRY`); this sizes each one's entries and lists them biggest
first, next to the process's own resident / committed memory, so the gap
between "held by TTLCaches" and "the process" shows how much lives elsewhere
(module-level dicts, imported libraries, thread stacks).

Sizes are estimates: containers are walked once each (shared objects counted
at first sight), pandas objects use `memory_usage(deep=True)`, numpy arrays
`nbytes`. Close enough to rank caches; not an allocator trace. On demand only
— nothing here runs unless the endpoint is called.
"""
from __future__ import annotations

import gc
import os
import sys
import time
from typing import Any

import cache as cache_mod

_MB = 1024 * 1024


def process_memory() -> dict[str, float | None]:
    """Resident and committed (private) memory of this process, in MB."""
    rss = private = None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS_EX
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE  # 64-bit pseudo-handle; int would truncate
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
        if k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            rss, private = pmc.WorkingSetSize / _MB, pmc.PrivateUsage / _MB
    else:
        try:
            with open("/proc/self/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) / 1024
                    elif line.startswith("VmData:"):
                        private = int(line.split()[1]) / 1024
        except OSError:
            import resource  # macOS: peak only, in bytes

            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / _MB
    return {
        "rss_mb": round(rss, 1) if rss is not None else None,
        "private_mb": round(private, 1) if private is not None else None,
    }


def _deep_size(obj: Any, seen: set[int]) -> int:
    """Approximate bytes reachable from obj, each object counted once."""
    pd = sys.modules.get("pandas")
    np = sys.modules.get("numpy")
    total = 0
    stack = [obj]
    while stack:
        o = stack.pop()
        oid = id(o)
        if oid in seen:
            continue
        seen.add(oid)
        if pd is not None and isinstance(o, (pd.DataFrame, pd.Series, pd.Index)):
            try:
                mu = o.memory_usage(deep=True)
                total += int(mu.sum()) if hasattr(mu, "sum") else int(mu)
            except Exception:
                total += sys.getsizeof(o)
            continue
        if np is not None and isinstance(o, np.ndarray):
            total += int(o.nbytes) if o.base is None else sys.getsizeof(o)
            if o.dtype == object:
                stack.extend(o.ravel().tolist())
            continue
        try:
            total += sys.getsizeof(o)
        except TypeError:
            continue
        if isinstance(o, dict):
            stack.extend(o.keys())
            stack.extend(o.values())
        elif isinstance(o, (list, tuple, set, frozenset)):
            stack.extend(o)
        elif hasattr(o, "__dict__") and not isinstance(o, type):
            stack.append(o.__dict__)
        elif hasattr(o, "__slots__"):
            for name in getattr(o, "__slots__", ()):
                if hasattr(o, name):
                    stack.append(getattr(o, name))
    return total


def cache_sizes(top: int = 25) -> dict[str, Any]:
    """Every live TTLCache, sized and ranked, plus the totals."""
    t0 = time.perf_counter()
    rows = []
    seen: set[int] = set()  # shared across caches: an object held twice counts once
    for c in cache_mod.all_caches():
        entries = c.snapshot()
        size = 0
        biggest_key, biggest = None, 0
        for key, data, _ts in entries:
            n = _deep_size(data, seen)
            size += n
            if n > biggest:
                biggest_key, biggest = key, n
        rows.append({
            "origin": getattr(c, "origin", "?"),
            "entries": len(entries),
            "maxsize": c.maxsize,
            "ttl_s": c.ttl,
            "mb": round(size / _MB, 2),
            "largest_entry_mb": round(biggest / _MB, 2),
            "largest_key": str(biggest_key)[:80] if biggest_key is not None else None,
        })
    rows.sort(key=lambda r: r["mb"], reverse=True)
    total = sum(r["mb"] for r in rows)
    return {
        "caches": len(rows),
        "caches_nonempty": sum(1 for r in rows if r["entries"]),
        "total_mb": round(total, 1),
        "top": rows[:top],
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def dataframes_alive() -> dict[str, Any]:
    """Every pandas DataFrame the garbage collector can see, cached or not —
    the gap between this and the TTLCache total is data held somewhere else."""
    pd = sys.modules.get("pandas")
    if pd is None:
        return {"count": 0, "mb": 0.0}
    count = size = 0
    for o in gc.get_objects():
        if isinstance(o, pd.DataFrame):
            count += 1
            try:
                size += int(o.memory_usage(deep=True).sum())
            except Exception:
                pass
    return {"count": count, "mb": round(size / _MB, 1)}


def report(top: int = 25) -> dict[str, Any]:
    return {
        "pid": os.getpid(),
        "process": process_memory(),
        "blas_threads": {
            v: os.environ.get(v) for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")
        },
        "modules_loaded": len(sys.modules),
        "threads": __import__("threading").active_count(),
        "ttl_caches": cache_sizes(top),
        "dataframes_alive": dataframes_alive(),
    }
