"""Python hub vs ceres-stream on real Yahoo, side by side.

Opens the same symbols on both SSE endpoints at once and records every tick
each one delivers. Reports, per side: ticks, distinct (symbol, ts) prints,
age (arrival - tick ts), and how many prints one side delivered that the other
did not. Both read the same Yahoo feed, so a healthy pair differs only by
prints that fell between two 1 s frames (latest-wins coalescing).

    python compare_live.py [seconds=90] [symbols=BTC-USD,ETH-USD,...]
    PY_BASE / RS_BASE override http://127.0.0.1:9317 / http://127.0.0.1:9319
"""
import json
import os
import sys
import threading
import time

import requests

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 90
SYMS = sys.argv[2] if len(sys.argv) > 2 else (
    "BTC-USD,ETH-USD,SOL-USD,XRP-USD,DOGE-USD,ADA-USD,BNB-USD,LTC-USD,AVAX-USD,LINK-USD")
SIDES = {"python": os.getenv("PY_BASE", "http://127.0.0.1:9317"),
         "rust": os.getenv("RS_BASE", "http://127.0.0.1:9319")}

seen = {k: {} for k in SIDES}      # side -> {(sym, ts): (price, arrival)}
stop = threading.Event()


def read(side, base):
    r = requests.get(f"{base}/api/stream/quotes", params={"symbols": SYMS}, stream=True, timeout=(5, 30))
    for line in r.iter_lines(decode_unicode=True):
        if stop.is_set():
            break
        if not line or not line.startswith("data:"):
            continue
        now = time.time()
        d = json.loads(line[5:])
        if not isinstance(d, dict) or "session" in d or "live" in d:
            continue
        for sym, q in d.items():
            if isinstance(q, dict) and q.get("ts"):
                seen[side].setdefault((sym, q["ts"]), (q["price"], now))
    r.close()


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))] if xs else float("nan")


for side, base in SIDES.items():
    threading.Thread(target=read, args=(side, base), daemon=True).start()
time.sleep(SECONDS)
stop.set()

a, b = seen["python"], seen["rust"]
both = set(a) & set(b)
price_diff = [k for k in both if a[k][0] != b[k][0]]
lead = [(b[k][1] - a[k][1]) * 1000 for k in both]   # + = rust later
print(f"{SECONDS:.0f}s, {len(SYMS.split(','))} symbols")
for side, s in seen.items():
    ages = [(t - ts / 1000) * 1000 for (_, ts), (_, t) in s.items()]
    print(f"  {side:6s} prints={len(s):4d}  age p50={pct(ages, 50):6.0f} p95={pct(ages, 95):6.0f} ms")
print(f"  common={len(both)}  python-only={len(set(a) - set(b))}  rust-only={len(set(b) - set(a))}  "
      f"same (sym, ts) with a different price={len(price_diff)}")
print(f"  arrival rust - python on common prints: p50={pct(lead, 50):.0f} p5={pct(lead, 5):.0f} "
      f"p95={pct(lead, 95):.0f} ms")
