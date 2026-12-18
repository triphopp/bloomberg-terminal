"""News feeds: the Rust engine (ceres-stream, src/feeds.rs) held to its Python twin.

  * gate — `feed_gate.Rest` and `ceres-stream --feed-gate` give the same state after
    every answer of 300 random runs; the rules themselves are checked on the Python one.
  * feed — `rss.fetch_items` returns the same title and items through either engine,
    from a fake news site, errors included.
  * the Rust engine fetches nothing that is not listed, and no page can drive it.

The Rust half is skipped when the binary is not built, or was built without feeds.
CERES_STREAM_EXE points at a build elsewhere.
"""
from __future__ import annotations

import json
import os
import random
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

import feed_gate
import rss
from tests.test_rss_parse import ATOM, CATEGORIZED, RSS

EXE = Path(os.getenv("CERES_STREAM_EXE") or (
    Path(__file__).resolve().parents[1] / "native" / "ceres_stream" / "target" / "release"
    / ("ceres-stream.exe" if os.name == "nt" else "ceres-stream")))
P = feed_gate.POLICY


def _has_feeds() -> bool:
    if not EXE.exists():
        return False
    out = subprocess.run([str(EXE), "--version"], capture_output=True, text=True, timeout=10).stdout
    return tuple(int(x) for x in out.split()[-1].split(".")[:2]) >= (0, 2)


rust = pytest.mark.skipif(not _has_feeds(), reason="ceres-stream without feeds (cargo build --release)")


# ── The rule ─────────────────────────────────────────────────────────────────

def test_429_rests_at_once_and_doubles():
    r = feed_gate.Rest()
    r.answered(429, None, 1000.0)
    assert r.until == 1000.0 + P["rest_429_s"]
    r.answered(429, None, 1001.0)                  # in flight with the first: one strike
    r.answered(200, None, 1002.0)                  # so was this one: the rest stays
    assert (r.strikes, r.until) == (1, 1060.0)
    t = 1000.0
    for _ in range(8):
        t = r.until + 1
        r.answered(429, None, t)
    assert r.until == t + P["rest_429_max_s"]
    r.answered(200, None, r.until + 1)
    assert (r.refusals, r.strikes) == (0, 0)


def test_a_block_takes_a_run_of_refusals():
    r = feed_gate.Rest()
    for i in range(P["trip"] - 1):
        r.answered(403, None, float(i))
        r.answered(503, None, float(i))            # an outage neither counts nor resets
    assert r.until == 0
    r.answered(404, None, 5.0)                     # "no such symbol" is an answer
    assert r.refusals == 0
    for i in range(P["trip"]):
        r.answered(403, None, 10.0)
    assert r.until == 10.0 + P["rest_s"]


@rust
def test_gate_twin():
    rng = random.Random(7)
    runs = []
    for _ in range(300):
        t, steps = 1_000_000.0, []
        for _ in range(40):
            t += rng.choice([0, 0.5, 20, 70, 700, 2000])
            steps.append([rng.choice([200, 200, 304, 400, 403, 403, 404, 408, 429, 429, 500, 503]),
                          rng.choice([None, None, 5.0, 300.0, 99999.0, -3.0]), t])
        runs.append(steps)
    out = subprocess.run([str(EXE), "--feed-gate"], input="\n".join(map(json.dumps, runs)) + "\n",
                         capture_output=True, text=True, timeout=30).stdout.splitlines()
    assert len(out) == len(runs)
    for steps, line in zip(runs, out):
        r, want = feed_gate.Rest(), []
        for status, after, t in steps:
            r.answered(status, after, t)
            want.append([r.refusals, r.strikes, r.until])
        assert json.loads(line) == want


# ── Through either engine ────────────────────────────────────────────────────

XHTML = (b'<feed xmlns="http://www.w3.org/2005/Atom"><title>  X &amp;amp; Y </title><entry>'
         b'<title type="xhtml"><div>Two <b>parts</b></div></title><link href="https://e.example/1"/>'
         b'<content>Long<!-- c --> text</content><updated>2026-10-01T09:00:00</updated></entry></feed>')
PAGES = {
    "/rss": RSS, "/atom": ATOM, "/cats": CATEGORIZED, "/xhtml": XHTML,
    "/broken": RSS.replace(b"<title>Second</title>", b"<title>R&D spend</title>"),
    "/latin": '<?xml version="1.0" encoding="ISO-8859-1"?><rss><channel><title>É</title></channel></rss>'
              .encode("latin-1"),
    "/html": b"<html><body>Access denied</body></html>", "/empty": b"",
    "/doctype": b'<!DOCTYPE rss><rss><channel><title>D</title></channel></rss>',
}


class Site(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    hits: list[str] = []
    live = peak = 0
    lock = threading.Lock()

    def do_GET(self):
        path = self.path.split("?")[0]
        with Site.lock:
            Site.hits.append(self.path)
            Site.live += 1
            Site.peak = max(Site.peak, Site.live)
        try:
            status, body, extra = 200, PAGES.get(path, RSS), {}
            if path.startswith("/status/"):
                status, body = int(path.rsplit("/", 1)[1]), b"no"
            elif path == "/slow":
                time.sleep(0.15)
            elif path == "/away":
                status, body, extra = 302, b"", {"Location": "http://localhost:1/private"}
            # Counted out before the answer leaves: the client may ask again at once.
            with Site.lock:
                Site.live -= 1
            self.send_response(status)
            for k, v in {"Content-Length": str(len(body)), **extra}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *a):
        pass


@pytest.fixture
def site():
    Site.hits, Site.live, Site.peak = [], 0, 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def sidecar(site, monkeypatch):
    """ceres-stream on a free port, allowed to reach the fake site, and rss using it."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([str(EXE), "--port", str(port), "--feed-test-host", site],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            requests.get(f"{base}/api/feed/status", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.05)
    monkeypatch.setitem(P["hosts"], "127.0.0.1", P["default_inflight"])
    monkeypatch.setattr(rss, "_engine", {"down_until": 0.0, "reason": None, "rust": 0, "python": 0})
    monkeypatch.setenv("FEED_ENGINE", "auto")
    monkeypatch.setenv("STREAM_API_URL", base)
    yield base
    proc.kill()
    proc.wait(5)


@pytest.fixture(autouse=True)
def _fresh_gate():
    feed_gate.reset()
    yield
    feed_gate.reset()


def _outcome(url, limit=None):
    try:
        return rss.fetch_items(url, limit=limit)
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", None)


@rust
def test_same_items_from_both_engines(site, sidecar, monkeypatch):
    urls = [f"http://{site}{p}" for p in (*PAGES, "/status/404", "/status/403", "/status/503")]
    for limit in (None, 1, 2):
        through_rust = [_outcome(u, limit) for u in urls]
        assert rss._engine["python"] == 0
        monkeypatch.setenv("FEED_ENGINE", "python")
        here = [_outcome(u, limit) for u in urls]
        monkeypatch.setenv("FEED_ENGINE", "auto")
        rss._engine["python"] = 0
        for url, a, b in zip(urls, through_rust, here):
            assert a == b, url
    assert rss.fetch_bytes(f"http://{site}/latin") == PAGES["/latin"]


@rust
def test_the_host_rests_for_every_caller(site, sidecar):
    with pytest.raises(requests.HTTPError):
        rss.fetch_items(f"http://{site}/status/429")
    for path in ("/rss", "/atom"):
        with pytest.raises(feed_gate.HostResting) as e:
            rss.fetch_items(f"http://{site}{path}")
        assert 0 < e.value.until - time.time() <= P["rest_429_s"]
    assert Site.hits == ["/status/429"]
    row = rss.engine_status()["hosts"]["127.0.0.1"]
    assert (row["calls"], row["refused"], row["skipped_resting"]) == (1, 1, 2)


@pytest.mark.parametrize("engine", [pytest.param("auto", marks=rust), "python"])
def test_one_host_sees_a_few_at_once(site, request, monkeypatch, engine):
    if engine == "auto":
        request.getfixturevalue("sidecar")
    with ThreadPoolExecutor(20) as pool:
        got = list(pool.map(lambda i: rss.fetch_items(f"http://{site}/slow?{i}", limit=1), range(20)))
    assert len(got) == len(Site.hits) == 20
    assert Site.peak <= P["default_inflight"]


@rust
def test_it_is_not_an_open_proxy(site, sidecar):
    def ask(url, **kw):
        return requests.post(f"{sidecar}/api/feed", timeout=5, **{"json": {"url": url}, **kw})

    other = int(site.rsplit(":", 1)[1]) + 1
    for url in (f"http://127.0.0.1:{other}/x", "http://localhost:9317/api/v2/portfolio/trades",
                "https://example.com/", "http://news.google.com/rss", "file:///etc/passwd", "nonsense"):
        assert ask(url).status_code == 403, url
    # A listed host cannot send it somewhere else either.
    assert ask(f"http://{site}/away").json()["error"] == "connection"
    # What a page could send without a preflight, or after rebinding its name, is refused.
    body = json.dumps({"url": f"http://{site}/rss"})
    assert ask("", json=None, data=body, headers={"Content-Type": "text/plain"}).status_code == 422
    assert ask(f"http://{site}/rss", headers={"Host": "evil.example"}).status_code == 421
    assert Site.hits == ["/away"]


def test_without_the_sidecar_python_fetches(site, monkeypatch):
    monkeypatch.setitem(P["hosts"], "127.0.0.1", 4)
    monkeypatch.setattr(rss, "_engine", {"down_until": 0.0, "reason": None, "rust": 0, "python": 0})
    monkeypatch.setenv("FEED_ENGINE", "auto")
    for base in ("off", "http://127.0.0.1:1"):     # not running · nothing listens there
        monkeypatch.setenv("STREAM_API_URL", base)
        title, items = rss.fetch_items(f"http://{site}/rss", limit=2)
        assert (title, len(items)) == ("Wire & Co", 2)
    assert rss._engine["rust"] == 0 and rss._engine["down_until"] > time.time()
    assert rss.engine_status()["engine"] == "python"
