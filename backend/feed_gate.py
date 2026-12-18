"""When a news host may be asked — the Python twin of ceres-stream's `src/feeds.rs`.

Until 2026-12-17 each caller kept its own limit: WATCHLIST 6 at once on Google
News, ROTATION another 6, RESEARCH its own, and only WATCHLIST rested a source that
refused it. Google answered 429 to 121 pulls in one day. The rule now belongs to the
host, whoever asks:

* at most `hosts[host]` requests at once (the others wait their turn);
* 429 rests the host at once — 60 s, doubling to 10 min, or what Retry-After says;
* any other refusal (4xx but 404 / 408) rests it 30 min after 5 in a row;
* timeouts and 5xx are outages, not refusals: they change nothing.

Numbers: `feed_hosts.json`, compiled into the Rust engine too. `tests/test_feed_engine.py`
holds the two equal. This twin works inside one process; the Rust one serves every
process on the machine.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

POLICY: dict = json.loads((Path(__file__).resolve().parent / "feed_hosts.json").read_text(encoding="utf-8"))


class HostResting(Exception):
    """No request was made: the host refuses us and rests until `until` (epoch s)."""

    def __init__(self, host: str, until: float):
        super().__init__(f"{host} rests {max(0, round(until - time.time()))} s")
        self.until = until


class HostBusy(Exception):
    """No request was made: the wait for a turn was too long."""


@dataclass
class Rest:
    refusals: int = 0
    strikes: int = 0
    until: float = 0.0

    def answered(self, status: int, retry_after: float | None, now: float) -> None:
        p = POLICY
        if status < 400 or status == 404:
            # An answer sent before the host began to refuse does not lift the rest.
            if now >= self.until:
                self.refusals = self.strikes = 0
            return
        if status >= 500 or status == 408:
            return
        self.refusals += 1
        if status == 429:
            if now < self.until:
                return  # sent together with the one that started this rest
            self.strikes += 1
            step = min(p["rest_429_s"] * 2.0 ** (min(self.strikes, 16) - 1), p["rest_429_max_s"])
            asked = min(max(retry_after or 0.0, 0.0), p["retry_after_max_s"])
            self.until = now + max(step, asked)
        elif self.refusals >= p["trip"]:
            self.until = max(self.until, now + p["rest_s"])


class _Host:
    def __init__(self, name: str):
        self.name = name
        self.max_inflight = int(POLICY["hosts"].get(name, POLICY["default_inflight"]))
        self.slots = threading.BoundedSemaphore(self.max_inflight)
        self.rest = Rest()
        self.lock = threading.Lock()
        self.calls = self.skipped_resting = 0

    def check(self) -> None:
        with self.lock:
            if time.time() < self.rest.until:
                self.skipped_resting += 1
                raise HostResting(self.name, self.rest.until)


_hosts: dict[str, _Host] = {}
_lock = threading.Lock()


def _host(url: str) -> _Host:
    name = (urlsplit(url).hostname or "").lower()
    with _lock:
        host = _hosts.get(name)
        if host is None:
            host = _hosts[name] = _Host(name)
        return host


def _seconds(value: str | None) -> float | None:
    try:
        return float(value)  # an HTTP date is not read: the doubling rest covers it
    except (TypeError, ValueError):
        return None


def get(session, url: str, **kwargs):
    """`session.get(url)` when the host may be asked. Raises HostResting / HostBusy
    without a request; returns the response whatever its status."""
    host = _host(url)
    host.check()
    if not host.slots.acquire(timeout=POLICY["queue_s"]):
        raise HostBusy(f"{host.name}: no turn in {POLICY['queue_s']} s")
    try:
        host.check()  # it may have refused someone else while this one waited
        with host.lock:
            host.calls += 1
        res = session.get(url, **kwargs)
    finally:
        host.slots.release()
    with host.lock:
        host.rest.answered(res.status_code, _seconds(res.headers.get("Retry-After")), time.time())
    return res


def status() -> dict:
    now = time.time()
    with _lock:
        hosts = list(_hosts.values())
    return {h.name: {"calls": h.calls, "skipped_resting": h.skipped_resting,
                     "max_inflight": h.max_inflight, "refusals": h.rest.refusals,
                     "rest_until": h.rest.until if now < h.rest.until else None}
            for h in sorted(hosts, key=lambda h: h.name)}


def reset() -> None:
    """Forget every host (tests)."""
    with _lock:
        _hosts.clear()
