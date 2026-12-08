"""Measure the live-quote path: idle vs under load from heavy endpoints.

Three signals per phase (idle -> load -> idle2):
  loop   response time of GET /api/health/latency (async route, answered on
         uvicorn's event loop) polled every 0.2 s = event-loop stall + GIL wait
  jitter SSE frame gap minus the nearest whole second (route sleeps 1.0 s;
         a frame only goes out when something ticked, so raw gaps are k*1 s)
  age    arrival wall clock - tick ts (Yahoo ms): Yahoo delay + hub thread + <=1 s poll
The SSE reader reconnects; a reconnect is counted (a reload kills the stream).

    python stream_probe.py [phase_s=60] [workers=4]
    STREAM=http://127.0.0.1:9319 reads the SSE from ceres-stream instead of the
    backend; load and the loop probe always go to the backend (BASE).
Measured 2026-12-08 (Python hub, 4 workers): loop p99 116 ms, jitter p95 47 ms,
tick age unchanged (~3.3 s, Yahoo's own delay) — memory/plans/rust-stream-sidecar.md.
"""
import json
import os
import sys
import threading
import time

import requests

B = os.getenv("BASE", "http://127.0.0.1:9317")
S = os.getenv("STREAM", B)
SYMS = "BTC-USD,ETH-USD,SOL-USD,XRP-USD,DOGE-USD,ADA-USD,BNB-USD,LTC-USD,AVAX-USD,LINK-USD"
PHASE_S = float(sys.argv[1]) if len(sys.argv) > 1 else 60
WORKERS = int(sys.argv[2]) if len(sys.argv) > 2 else 4

phase = "warm"
frames = []      # (phase, jitter s, [ages ms])
loop = []        # (phase, ms)
reconnects = {}  # phase -> n
stop = threading.Event()


def reader():
    while not stop.is_set():
        last = None
        try:
            r = requests.get(f"{S}/api/stream/quotes", params={"symbols": SYMS}, stream=True, timeout=(5, 30))
            for line in r.iter_lines(decode_unicode=True):
                if stop.is_set():
                    break
                if not line or not line.startswith("data:"):
                    continue
                tm, tw = time.monotonic(), time.time()
                try:
                    d = json.loads(line[5:])
                except ValueError:
                    continue
                if not isinstance(d, dict) or "session" in d or "live" in d:
                    continue
                ages = [tw * 1000 - q["ts"] for q in d.values() if isinstance(q, dict) and q.get("ts")]
                jit = None
                if last is not None:
                    g = tm - last
                    jit = g - max(1, round(g))
                frames.append((phase, jit, ages))
                last = tm
        except requests.RequestException:
            pass
        if not stop.is_set():
            reconnects[phase] = reconnects.get(phase, 0) + 1
            time.sleep(1)


def loop_probe():
    s = requests.Session()
    while not stop.is_set():
        t0 = time.perf_counter()
        try:
            s.get(f"{B}/api/health/latency", timeout=30)
            loop.append((phase, (time.perf_counter() - t0) * 1000))
        except requests.RequestException:
            pass
        time.sleep(0.2)


load_on = threading.Event()
reqs = {"n": 0, "err": 0, "t": []}
lock = threading.Lock()


def worker(i):
    k = i * 100000
    s = requests.Session()
    while not stop.is_set():
        if not load_on.is_set():
            time.sleep(0.05)
            continue
        k += 1
        urls = [
            f"/api/v2/portfolio/risk/monte-carlo?n_paths=50000&horizon=252&fresh=true&drift_annual_pct={k % 90}",
            f"/api/market-state/SPY?history={60 + k % 1900}",
            f"/api/tape/INTC/hedge-power?days={1 + k % 249}",
            "/api/v2/portfolio/risk/bear-paths",
        ]
        u = urls[k % len(urls)]
        t0 = time.monotonic()
        try:
            ok = s.get(B + u, timeout=120).status_code < 500
        except requests.RequestException:
            ok = False
        with lock:
            reqs["n"] += 1
            reqs["err"] += 0 if ok else 1
            reqs["t"].append(time.monotonic() - t0)


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))] if xs else float("nan")


def report(name):
    js = [abs(f[1]) * 1000 for f in frames if f[0] == name and f[1] is not None]
    ages = [a for f in frames if f[0] == name for a in f[2]]
    lp = [m for p, m in loop if p == name]
    print(f"[{name}] reconnects={reconnects.get(name, 0)}")
    print(f"   loop  n={len(lp):4d} p50={pct(lp,50):6.1f} p95={pct(lp,95):6.1f} p99={pct(lp,99):6.1f} max={max(lp or [0]):7.1f} ms")
    print(f"   jitter n={len(js):3d} p50={pct(js,50):6.1f} p95={pct(js,95):6.1f} max={max(js or [0]):7.1f} ms")
    print(f"   age   n={len(ages):3d} p50={pct(ages,50):6.0f} p95={pct(ages,95):6.0f} max={max(ages or [0]):7.0f} ms")


threading.Thread(target=reader, daemon=True).start()
threading.Thread(target=loop_probe, daemon=True).start()
for i in range(WORKERS):
    threading.Thread(target=worker, args=(i,), daemon=True).start()
time.sleep(5)
phase = "idle"
time.sleep(PHASE_S)
phase = "load"
load_on.set()
time.sleep(PHASE_S)
load_on.clear()
phase = "idle2"
time.sleep(PHASE_S)
stop.set()

print(f"phase={PHASE_S:.0f}s workers={WORKERS} load reqs={reqs['n']} err={reqs['err']} "
      f"req p50={pct(reqs['t'],50):.2f}s max={max(reqs['t'] or [0]):.2f}s")
for p in ("idle", "load", "idle2"):
    report(p)
