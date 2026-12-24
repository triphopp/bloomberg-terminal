# ceres-stream — live quotes and news feeds out of the backend process

A small Rust server that does what `backend/quote_stream.py` + `stream_sessions.py` + `routers/stream.py`
do — Yahoo's streaming sockets in, Server-Sent Events out — on its own port (**9319**, loopback only).
Plan and status: `memory/plans/rust-stream-sidecar.md`.

**Why a separate process, not speed.** Measured 2026-12-08 (`tools/stream_probe.py`): under heavy backend
load the Python hub's event loop stalls p99 ~116 ms and SSE frames move p95 ~47 ms on a 1 s cadence; tick age
(~3 s) is Yahoo's own delay and does not change under load. What the Python hub cannot survive is a backend
reload or restart — every SSE stream is cut. This one is not in that process.

Wired into the app since 2026-12-08; the Python hub stays as the twin and the fallback — nothing may depend on
this binary existing.

## Wire (same as `routers/stream.py`)

```
GET  /api/stream/quotes?symbols=…[&focus=…][&mounted=…][&session=<id>]
     retry: 3000 · event: ready {session, resumed} · event: coverage {live, denied, connected}
     data: {SYM: {price, change, change_pct, ts[, bid, ask]}}  ≤ 1 a second, only what ticked
     event: overnight {SYM: {price, change, change_pct, ts}}  overnight-session trades (20:00–04:00 ET), never in data:
     : ping every 15 s idle · sessionless with no symbols → ": no symbols" and close
POST /api/stream/interest {session, symbols, focus?, mounted?} → {ok, symbols} · 404 unknown · 422 bad id / not JSON
GET  /api/stream/status   Python's keys + per-shard connects / drops / last_error, "engine": "rust"
```

Any other Host than `127.0.0.1` / `localhost` / `[::1]` gets 421 (a page that rebinds its name to loopback
must not read which symbols this machine watches).

## News feeds (`src/feeds.rs`, 2026-12-17)

```
POST /api/feed {url, limit?, parse?, headers?: {user-agent, accept}}      called by backend/rss.py only
     {status, elapsed, title, items}      · {status, elapsed, until}  the site refused
     {resting: true, until}  not asked    · {error: timeout | dns | connection | busy | too_large}
     octet-stream + x-upstream-status     the bytes (parse:false, or XML this parser will not read)
GET  /api/feed/status   per host: calls, refused, skipped_resting, inflight, rest_until
```

One budget per host for every caller and every process: `backend/feed_hosts.json` (compiled in). Only https on the
hosts listed there, redirects included; `application/json` required, so a web page cannot drive it. Items carry the raw
text — HTML entities and dates are finished in `rss._finish` with the functions the Python parser uses. Anything but a
plain well-formed feed goes back as bytes and Python's lenient parser decides.

**Why here.** Measured 2026-12-17: the time of a cold NEWS opening is ~94 % waiting on the sites, so the wall time is
the same from Python (60 feeds at 300 ms: 4.5 s both); backend CPU falls by about a third. What it adds is one limit
shared by WATCHLIST, ROTATION, MACRO, RESEARCH and any second backend process, kept through a backend reload.

## Layout

| File | Twin of | What |
|------|---------|------|
| `src/decode.rs` | `quote_stream._decode` / `_on_frame` | protobuf `PricingData` (prost, no protoc), float32 → shortest decimal (ryu = `ToShortestFloat`) |
| `src/hub.rs` | `quote_stream.py` | ref counts per tier, `allocate`, `plan`, shards ≤ 90 symbols, reconnect + resubscribe, ping 20 s |
| `src/sessions.rs` | `stream_sessions.py` | sessions, interest by diff (acquire before release, client order kept), 30 s grace, snapshot of new symbols |
| `src/feeds.rs` | `backend/feed_gate.py` + `rss.py` | the news-feed gate (rest, queue per host), the request (reqwest), the XML reader (roxmltree, no DTD) |
| `src/main.rs` | `routers/stream.py` | axum routes, the 1 s frame loop, Host guard, `--decode` |

A change to either side changes both: `tests/test_stream_sidecar_contract.py` and `tests/test_feed_engine.py` hold them together.

## Build · run · test

```bash
cd backend/native/ceres_stream
cargo build --release                 # target/release/ceres-stream(.exe), ~4 MB
cargo test                            # unit tests (decode, allocate, plan, sessions, parse)
./target/release/ceres-stream --port 9319 [--max-symbols 900]   # env STREAM_PORT, QUOTE_STREAM_MAX_SYMBOLS

cd ../../ && python -m pytest tests/test_stream_sidecar_contract.py   # skipped when not built
python native/ceres_stream/tools/compare_live.py 120                   # both hubs on real Yahoo, side by side
STREAM=http://127.0.0.1:9319 python native/ceres_stream/tools/stream_probe.py 60 4
```

The contract test runs the binary against a local fake of Yahoo's socket (`--yahoo-url`, tests only) and
feeds 3000 random frames through `--decode` against `quote_stream._decode`.

## Rules

- Its own binary crate, not a PyO3 kernel: the "one crate `bt_native`" rule is about kernels Python loads.
- `target/` is gitignored — never commit build output (the repo is public).
- Logs never carry a URL or a key (`hub::kind_of` keeps only the error kind) — the upstream-log rule.
- `SHARD_CAP` stays 90: Yahoo serves a connection's first 100 symbols and silently drops the rest.
- **Rebuilding on Windows while it runs:** rename the running `ceres-stream.exe` first, build, then `ceres.exe --restart`.
- Upstream health is not written from here (one writer for `logs/upstream.jsonl`): the backend will read
  `/api/stream/status` and record it (Step 4).
