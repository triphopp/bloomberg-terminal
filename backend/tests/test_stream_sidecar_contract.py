"""ceres-stream (Rust, backend/native/ceres_stream) held to its Python twin.

The sidecar serves the same wire as routers/stream.py + quote_stream.py +
stream_sessions.py, so the frontend (lib/quote-stream-client.ts) can point at
either. Two checks:

  * decode twin — 3000 random Yahoo frames through `ceres-stream --decode` must
    give exactly what `quote_stream._decode` gives (float32 shortest repr,
    zero change = null, overnight marked, other off-session dropped).
  * wire — the binary against a local fake of Yahoo's socket: retry / ready /
    coverage / ticks, snapshot for newly watched symbols, interest by diff
    (the fake sees subscribe / unsubscribe), budget + FOCUS eviction, resume.

Skipped when the binary is not built: `cargo build --release` in
backend/native/ceres_stream.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import queue
import random
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

import pytest
import requests
from yfinance.pricing_pb2 import PricingData

import quote_stream as qs

CRATE = Path(__file__).resolve().parents[1] / "native" / "ceres_stream"
EXE = CRATE / "target" / "release" / ("ceres-stream.exe" if os.name == "nt" else "ceres-stream")

pytestmark = pytest.mark.skipif(
    not EXE.exists(), reason="ceres-stream not built (cargo build --release in backend/native/ceres_stream)"
)


def _frame(**fields) -> str:
    p = PricingData(**fields)
    return json.dumps({"type": "pricing", "message": base64.b64encode(p.SerializeToString()).decode()})


def _f32(x: float) -> float:
    return struct.unpack("f", struct.pack("f", x))[0]


# ── decode twin ──────────────────────────────────────────────────────────────


def test_decode_twin_on_random_frames():
    rng = random.Random(11)
    frames = []
    for _ in range(3000):
        frames.append(_frame(
            id=rng.choice(["AAPL", "BTC-USD", "PTT.BK", "^GSPC", "EURUSD=X", "SPY261231C00600000"]),
            price=_f32(rng.choice([rng.uniform(1e-6, 1e-3), rng.uniform(1e-4, 1), rng.uniform(1, 1e5),
                                   rng.uniform(1e5, 1e8)])),
            change=rng.choice([0.0, _f32(rng.uniform(-50, 50)), _f32(rng.uniform(-1e-3, 1e-3))]),
            change_percent=rng.choice([0.0, _f32(rng.uniform(-9, 9))]),
            time=rng.randint(1_700_000_000_000, 1_800_000_000_000),
            market_hours=rng.choice([0, 1, 1, 1, 2, 4]),
        ))
    frames += [
        _frame(id="AAPL", market_hours=1),  # no price
        _frame(price=1.0, market_hours=1),  # no symbol
        "not json", json.dumps({"type": "pricing"}), json.dumps({"message": "@@@"}),
        json.dumps({"message": base64.b64encode(b"\xff\xff\xff").decode()}),
    ]
    out = subprocess.run([str(EXE), "--decode"], input="\n".join(frames) + "\n",
                         capture_output=True, text=True, timeout=60, check=True).stdout.splitlines()
    assert len(out) == len(frames)
    for raw, line in zip(frames, out):
        want = qs._decode(raw)
        if want is None and (night := qs._decode(raw, qs.OVERNIGHT)) is not None:
            want = (*night, "overnight")
        got = json.loads(line)
        assert (tuple(got) if got is not None else None) == want, raw


# ── wire, against a fake Yahoo ───────────────────────────────────────────────


class FakeYahoo:
    """A websocket server that records what the hub sends and pushes frames to
    every connection (as Yahoo would to a subscriber)."""

    def __init__(self) -> None:
        self.received: list[dict] = []
        self.conns: set = set()
        ready = threading.Event()

        async def main():
            from websockets.asyncio.server import serve

            async def handler(ws):
                self.conns.add(ws)
                try:
                    async for m in ws:
                        self.received.append(json.loads(m))
                finally:
                    self.conns.discard(ws)

            async with serve(handler, "127.0.0.1", 0) as srv:
                self.port = list(srv.sockets)[0].getsockname()[1]
                self.loop = asyncio.get_running_loop()
                self.stop = asyncio.Event()
                ready.set()
                await self.stop.wait()

        threading.Thread(target=lambda: asyncio.run(main()), daemon=True).start()
        assert ready.wait(10)

    def push(self, **fields) -> None:
        raw = _frame(**fields)

        async def send():
            for c in list(self.conns):
                await c.send(raw)

        asyncio.run_coroutine_threadsafe(send(), self.loop).result(5)

    def saw(self, msg: dict, timeout: float = 5) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if msg in self.received:
                return True
            time.sleep(0.05)
        return False

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.stop.set)


class Sse:
    def __init__(self, url: str) -> None:
        self.q: queue.Queue = queue.Queue()
        self.r = requests.get(url, stream=True, timeout=(5, 30))
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        ev, data = None, []
        try:
            for line in self.r.iter_lines(decode_unicode=True):
                if line is None:
                    continue
                if line == "":
                    if data:
                        self.q.put((ev or "message", json.loads("\n".join(data))))
                    ev, data = None, []
                elif line.startswith(":"):
                    self.q.put(("comment", line))
                elif line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line.startswith("retry:"):
                    self.q.put(("retry", line[6:].strip()))
        except Exception:  # noqa: BLE001 — closed by the test
            pass

    def next(self, kind: str, timeout: float = 6, where=lambda d: True):
        end = time.time() + timeout
        while time.time() < end:
            try:
                k, d = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if k == kind and where(d):
                return d
        raise AssertionError(f"no {kind} event within {timeout}s")

    def close(self) -> None:
        self.r.close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def side():
    fake = FakeYahoo()
    port = _free_port()
    proc = subprocess.Popen([str(EXE), "--port", str(port), "--max-symbols", "4",
                             "--yahoo-url", f"ws://127.0.0.1:{fake.port}/"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            requests.get(f"{base}/api/stream/status", timeout=1)
            break
        except requests.RequestException:
            time.sleep(0.05)
    try:
        yield base, fake
    finally:
        proc.kill()
        proc.wait(5)
        fake.close()


def _interest(base, **body):
    return requests.post(f"{base}/api/stream/interest", json=body, timeout=5)


def test_wire_session_ticks_interest_budget_resume(side):
    base, fake = side
    a = Sse(f"{base}/api/stream/quotes?session=sess-test-0001&symbols=aaa,BBB")
    assert a.next("retry") == "3000"
    assert a.next("ready") == {"session": "sess-test-0001", "resumed": False}
    assert a.next("coverage", where=lambda d: d["connected"]) == {"live": 2, "denied": [], "connected": True}
    assert fake.saw({"subscribe": ["AAA", "BBB"]})

    # a tick, shaped as quote_stream builds it; an off-session one is dropped
    fake.push(id="AAA", price=12.5, change=0.5, change_percent=4.0, time=42, market_hours=1)
    fake.push(id="BBB", price=9.0, time=43, market_hours=2)
    assert a.next("message") == {"AAA": {"price": 12.5, "change": 0.5, "change_pct": 4.0, "ts": 42}}

    # an overnight trade comes as its own event, never as a regular tick
    fake.push(id="AAA", price=12.0, change=-0.5, change_percent=-4.0, time=45, market_hours=4)
    assert a.next("overnight") == {"AAA": {"price": 12.0, "change": -0.5, "change_pct": -4.0, "ts": 45}}

    # a symbol nobody watches still lands in the cache (as in Python) and comes
    # out as a snapshot the moment a session starts watching it
    fake.push(id="CCC", price=7.25, time=44, market_hours=1)
    time.sleep(0.3)
    assert _interest(base, session="sess-test-0001", symbols=["AAA", "ccc"]).json() == {"ok": True, "symbols": 2}
    assert a.next("message", where=lambda d: "CCC" in d)["CCC"]["price"] == 7.25
    assert fake.saw({"unsubscribe": ["BBB"]}) and fake.saw({"subscribe": ["CCC"]})

    # refusals
    assert _interest(base, session="no-such-session").status_code == 404
    assert _interest(base, session="bad id!").status_code == 422
    r = requests.post(f"{base}/api/stream/interest", data="{}", headers={"Content-Type": "text/plain"}, timeout=5)
    assert r.status_code == 422
    assert requests.get(f"{base}/api/stream/status", headers={"Host": "evil.example"}, timeout=5).status_code == 421

    # budget 4: AAA, CCC held + V1, V2 fit; V3, V4 denied
    b = Sse(f"{base}/api/stream/quotes?symbols=V1,V2,V3,V4")
    assert b.next("coverage", where=lambda d: d["connected"]) == {"live": 2, "denied": ["V3", "V4"], "connected": True}
    # FOCUS from another client takes the newest held VISIBLE slot (V2)
    c = Sse(f"{base}/api/stream/quotes?focus=V4")
    assert b.next("coverage", where=lambda d: d["denied"] == ["V2", "V3"]) == \
        {"live": 2, "denied": ["V2", "V3"], "connected": True}

    # resume within grace keeps the session's own interest, whatever the URL says
    a.close()
    time.sleep(1.5)
    a2 = Sse(f"{base}/api/stream/quotes?session=sess-test-0001&symbols=ZZZ")
    assert a2.next("ready") == {"session": "sess-test-0001", "resumed": True}
    first = a2.next("message")
    assert set(first) == {"AAA", "CCC"}  # snapshot of everything it watches
    assert first["AAA"]["price"] == 12.5  # the overnight trade did not move it
    assert a2.next("overnight")["AAA"]["price"] == 12.0

    st = requests.get(f"{base}/api/stream/status", timeout=5).json()
    python_keys = set(qs.status())
    assert python_keys <= set(st), python_keys - set(st)
    assert st["engine"] == "rust" and st["sessions"]["sessions"] >= 1
    for s in (a2, b, c):
        s.close()


def test_sessionless_without_symbols_ends_at_once(side):
    base, _ = side
    r = requests.get(f"{base}/api/stream/quotes?symbols=", timeout=5)
    assert r.text == ": no symbols\n\n"
    assert r.headers["content-type"].startswith("text/event-stream")
