"""
GET /api/health/upstream — the state of every data vendor the backend talks to.

Reads `upstream_health` only; never makes an outbound call itself, so the UI
can poll it cheaply even while the network is down.
"""

from fastapi import APIRouter

import upstream_health
import yahoo_gate

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("/upstream")
def get_upstream():
    snap = upstream_health.snapshot()
    snap["yahoo_gate"] = {"installed": yahoo_gate.INSTALLED, "max_concurrent": yahoo_gate.MAX_CONCURRENT}
    return snap


@router.get("/status")
def get_status():
    """What is wrong with the quote feed or the cloud sync right now, from memory
    (system_status.py scans behind it). `ceres.exe` polls this for its tray balloon."""
    import system_status
    return system_status.monitor.snapshot()


@router.get("/feeds")
def get_feeds():
    """Which engine fetches news feeds (Rust sidecar or Python), and per host: calls,
    how many at once, and when one that refuses us may be asked again."""
    import rss
    return rss.engine_status()


@router.get("/latency")
async def get_latency():
    """Where slow requests spent their time (thread queue / DB / handler).
    async on purpose: it must answer while every worker thread is busy."""
    import request_latency
    return request_latency.snapshot()


@router.get("/options")
def get_options_health():
    """Is the options code that is running proven? `liveCheck.state`: verified (passed
    both looks at Yahoo in US hours) · failed · pending_live (changed since, or not
    looked at yet). `store`: the saved sessions. No outbound call."""
    import chain_canary
    import chain_store
    return {"liveCheck": chain_canary.state(), "store": chain_store.status()}


@router.get("/native")
def get_native():
    """Which kernels run on Rust and which fell back to numpy in this process
    (native_ext.report()). `degraded` non-empty → the UI shows a red NATIVE
    light: a build is installed but refused, or its sources changed since."""
    import native_ext
    return native_ext.report()
