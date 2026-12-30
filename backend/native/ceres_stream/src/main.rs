//! ceres-stream — live quotes over Server-Sent Events, out of the backend process.
//!
//! Same wire as `backend/routers/stream.py` (the Python hub stays as the twin
//! and the fallback):
//!
//!   GET  /api/stream/quotes?symbols=…[&focus=…][&mounted=…][&session=<id>]
//!        `retry: 3000`, `event: ready`, `event: coverage`, data frames of
//!        ticks (≤ 1 a second, only symbols that ticked), `event: overnight` with the
//!        ticks of the overnight session, `: ping` every 15 s idle
//!   POST /api/stream/interest {session, symbols, focus?, mounted?} → {ok, symbols}; 404 unknown
//!   GET  /api/stream/status
//!
//! and the news-feed fetcher (`feeds.rs`, twin `backend/feed_gate.py` + `rss.py`):
//!
//!   POST /api/feed · GET /api/feed/status
//!
//! Binds loopback only and answers only Host = 127.0.0.1 / localhost / [::1]
//! (the Next proxy calls it server-side; a browser page never should).
//!
//!   ceres-stream [--port 9319] [--max-symbols 900]   (env STREAM_PORT, QUOTE_STREAM_MAX_SYMBOLS)
//!                [--yahoo-url ws://…]                tests only: a local fake of Yahoo's socket
//!   ceres-stream --decode    stdin frames → stdout `[sym, price, change, change_pct, ts]` | null,
//!                            with `"overnight"` appended for a tick of that session
//!                            (the decode twin check, tests/test_stream_sidecar_contract.py)
//!   ceres-stream --feed-gate the same for the feed gate (tests/test_feed_engine.py)
//!                [--feed-test-host 127.0.0.1:<port>]  tests only: a local fake news site

mod decode;
mod feeds;
mod hub;
mod logline;
mod sessions;

use std::collections::HashMap;
use std::convert::Infallible;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};

use axum::body::{Body, Bytes};
use axum::extract::{Query, Request, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde_json::{json, Value};

use decode::Session;
use hub::{Hub, Refs};
use logline::logln;
use sessions::Registry;

const TICK_S: f64 = 1.0;
const PING_S: f64 = 15.0;
const MAX_SYMBOL_LEN: usize = 24;

#[derive(Clone)]
struct App {
    hub: Arc<Hub>,
    sessions: Arc<Registry>,
}

fn sse(event: Option<&str>, payload: &Value) -> Bytes {
    let head = event.map(|e| format!("event: {e}\n")).unwrap_or_default();
    Bytes::from(format!("{head}data: {payload}\n\n"))
}

/// One list per tier, best first. A symbol keeps the best tier it is given;
/// the total is capped at the process budget, in the order the client sent.
fn parse(lists: &[&str], budget: usize) -> Vec<Vec<String>> {
    let mut seen = std::collections::HashSet::new();
    let mut room = budget;
    lists
        .iter()
        .map(|raw| {
            let mut tier = Vec::new();
            for s in raw.split(',') {
                let s = s.trim().to_uppercase();
                if !s.is_empty() && s.chars().count() <= MAX_SYMBOL_LEN && room > 0 && seen.insert(s.clone()) {
                    tier.push(s);
                    room -= 1;
                }
            }
            tier
        })
        .collect()
}

/// Releases what a stream held when its body is dropped (client gone, proxy
/// aborted, server shutting down) — the `finally:` of the Python generator.
struct Hold {
    app: App,
    sid: String,
    named: bool,
}

impl Drop for Hold {
    fn drop(&mut self) {
        if self.named {
            self.app.sessions.detach(&self.sid);
            let reg = Arc::clone(&self.app.sessions);
            let wait = Duration::from_secs_f64(reg.grace_s + 1.0);
            if let Ok(rt) = tokio::runtime::Handle::try_current() {
                rt.spawn(async move {
                    tokio::time::sleep(wait).await;
                    reg.reap();
                });
            }
        } else {
            self.app.sessions.drop_session(&self.sid);
        }
    }
}

async fn quotes(State(app): State<App>, Query(q): Query<HashMap<String, String>>) -> Response {
    let get = |k: &str| q.get(k).map(String::as_str).unwrap_or("");
    let by_tier = parse(&[get("focus"), get("symbols"), get("mounted")], app.hub.max_symbols);
    let session = get("session").to_string();
    let named = sessions::valid_id(&session);
    let sid = if named { session } else { uuid::Uuid::new_v4().simple().to_string() };

    let headers = [
        (header::CONTENT_TYPE, "text/event-stream; charset=utf-8"),
        (header::CACHE_CONTROL, "no-cache"),
        (header::HeaderName::from_static("x-accel-buffering"), "no"),
    ];
    if !named && by_tier.iter().all(Vec::is_empty) {
        return (headers, ": no symbols\n\n").into_response();
    }

    let body = async_stream::stream! {
        // Attach inside the stream: a response never polled never holds refs.
        let Some(attached) = app.sessions.attach(&sid, &by_tier) else {
            yield Ok::<Bytes, Infallible>(sse(Some("error"), &json!({"detail": "Too many stream sessions"})));
            return;
        };
        let _hold = Hold { app: app.clone(), sid: sid.clone(), named };
        let mut since = 0u64;
        let mut idle = 0.0f64;
        let mut sent_cov: Option<(usize, Vec<String>, bool, usize)> = None;
        yield Ok(Bytes::from_static(b"retry: 3000\n\n"));
        yield Ok(sse(Some("ready"), &json!({
            "session": if named { Value::from(sid.clone()) } else { Value::Null },
            "resumed": attached.resumed,
        })));
        let mut next = Instant::now();
        loop {
            let syms = app.sessions.symbols(&sid);
            let (live, denied) = app.hub.coverage(&syms);
            let up = app.hub.connected();
            // Only once the allocator has seen every symbol of this client —
            // before that, "not live" means "not placed yet", not "denied".
            if live.len() + denied.len() == syms.len() {
                let cov = (live.len(), denied.clone(), up, syms.len());
                if sent_cov.as_ref() != Some(&cov) {
                    sent_cov = Some(cov);
                    yield Ok(sse(Some("coverage"), &json!({"live": live.len(), "denied": denied, "connected": up})));
                }
            }
            let (since_new, mut ticks) = app.hub.snapshot(&syms, since, Session::Regular);
            // Read after `since_new`: a tick landing in between is sent twice, never skipped.
            let (_, mut night) = app.hub.snapshot(&syms, since, Session::Overnight);
            // Yahoo sends nothing on subscribe: the hub's last tick is the only
            // price a newly watched symbol (or a reconnect) can show.
            let fresh = app.sessions.take_snapshot_symbols(&sid);
            if !fresh.is_empty() {
                for (session, out) in [(Session::Regular, &mut ticks), (Session::Overnight, &mut night)] {
                    let (_, snap) = app.hub.snapshot(&fresh, 0, session);
                    for (k, v) in snap {
                        out.entry(k).or_insert(v);
                    }
                }
            }
            since = since_new;
            let quiet = ticks.is_empty() && night.is_empty();
            if !ticks.is_empty() {
                yield Ok(sse(None, &Value::Object(ticks)));
            }
            if !night.is_empty() {
                yield Ok(sse(Some("overnight"), &Value::Object(night)));
            }
            if !quiet {
                idle = 0.0;
            } else {
                idle += TICK_S;
                if idle >= PING_S {
                    idle = 0.0;
                    yield Ok(Bytes::from_static(b": ping\n\n"));
                }
            }
            // A fixed 1 s clock, not sleep(1) after the work: no drift.
            next += Duration::from_secs_f64(TICK_S);
            tokio::time::sleep_until(next.into()).await;
        }
    };
    (headers, Body::from_stream(body)).into_response()
}

fn detail(code: StatusCode, msg: &str) -> Response {
    (code, Json(json!({"detail": msg}))).into_response()
}

async fn interest(State(app): State<App>, headers: HeaderMap, body: Bytes) -> Response {
    let json_ct = headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.split(';').next().unwrap_or("").trim().eq_ignore_ascii_case("application/json"));
    if !json_ct {
        return detail(StatusCode::UNPROCESSABLE_ENTITY, "Body must be application/json");
    }
    #[derive(serde::Deserialize)]
    struct In {
        session: String,
        #[serde(default)]
        symbols: Vec<String>,
        #[serde(default)]
        focus: Vec<String>,
        #[serde(default)]
        mounted: Vec<String>,
    }
    let Ok(b) = serde_json::from_slice::<In>(&body) else {
        return detail(StatusCode::UNPROCESSABLE_ENTITY, "Invalid body");
    };
    if !sessions::valid_id(&b.session) {
        return detail(StatusCode::UNPROCESSABLE_ENTITY, "Invalid session id");
    }
    let by_tier = parse(
        &[&b.focus.join(","), &b.symbols.join(","), &b.mounted.join(",")],
        app.hub.max_symbols,
    );
    match app.sessions.update(&b.session, &by_tier) {
        Some(n) => Json(json!({"ok": true, "symbols": n})).into_response(),
        None => detail(StatusCode::NOT_FOUND, "Unknown stream session"),
    }
}

async fn status(State(app): State<App>) -> Json<Value> {
    let mut s = app.hub.status();
    s["sessions"] = app.sessions.stats();
    Json(s)
}

/// Loopback names only: a page on another site that rebinds its name to
/// 127.0.0.1 must not be able to read which symbols this machine watches.
async fn local_host_only(req: Request, next: Next) -> Response {
    let host = req
        .headers()
        .get(header::HOST)
        .and_then(|h| h.to_str().ok())
        .unwrap_or("");
    let name = if host.starts_with('[') {
        host.split(']').next().map(|h| format!("{h}]")).unwrap_or_default()
    } else {
        host.split(':').next().unwrap_or("").to_string()
    };
    if matches!(name.to_ascii_lowercase().as_str(), "127.0.0.1" | "localhost" | "[::1]") {
        next.run(req).await
    } else {
        detail(StatusCode::MISDIRECTED_REQUEST, "Host not allowed")
    }
}

fn arg(args: &[String], flag: &str) -> Option<String> {
    args.iter().position(|a| a == flag).and_then(|i| args.get(i + 1).cloned())
}

async fn map_stdin(convert: fn(&str) -> Value) {
    use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
    let mut lines = BufReader::new(tokio::io::stdin()).lines();
    let mut out = tokio::io::stdout();
    while let Ok(Some(line)) = lines.next_line().await {
        let _ = out.write_all(format!("{}\n", convert(&line)).as_bytes()).await;
    }
    let _ = out.flush().await;
}

fn decode_line(line: &str) -> Value {
    match decode::decode(line.as_bytes()) {
        Some((s, t, Session::Regular)) => json!([s, t.price, t.change, t.change_pct, t.ts]),
        Some((s, t, Session::Overnight)) => json!([s, t.price, t.change, t.change_pct, t.ts, "overnight"]),
        None => Value::Null,
    }
}

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--decode") {
        map_stdin(decode_line).await;
        return;
    }
    if args.iter().any(|a| a == "--feed-gate") {
        map_stdin(feeds::gate_line).await;
        return;
    }
    if args.iter().any(|a| a == "--version") {
        println!("ceres-stream {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    let port: u16 = arg(&args, "--port")
        .or_else(|| std::env::var("STREAM_PORT").ok())
        .and_then(|p| p.parse().ok())
        .unwrap_or(9319);
    let max_symbols: usize = arg(&args, "--max-symbols")
        .or_else(|| std::env::var("QUOTE_STREAM_MAX_SYMBOLS").ok())
        .and_then(|p| p.parse().ok())
        .unwrap_or(900);

    // Tests point the hub at a local fake Yahoo; production never passes it.
    let hub = Hub::new(max_symbols, arg(&args, "--yahoo-url"));
    hub.spawn();
    let start = Instant::now();
    let refs: Arc<dyn Refs> = hub.clone();
    let sessions = Arc::new(Registry::new(refs, 30.0, 1000, Arc::new(move || start.elapsed().as_secs_f64())));
    let app = App { hub, sessions };

    let news = Router::new()
        .route("/api/feed", post(feeds::feed))
        .route("/api/feed/status", get(feeds::status))
        .with_state(feeds::Feeds::new(arg(&args, "--feed-test-host")));

    let router = Router::new()
        .route("/api/stream/quotes", get(quotes))
        .route("/api/stream/interest", post(interest))
        .route("/api/stream/status", get(status))
        .with_state(app)
        .merge(news)
        .layer(middleware::from_fn(local_host_only));

    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let listener = match tokio::net::TcpListener::bind(addr).await {
        Ok(l) => l,
        Err(e) => {
            logln!("ceres-stream: cannot bind {addr}: {e}");
            std::process::exit(2);
        }
    };
    logln!("ceres-stream {} listening on {addr} (max {max_symbols} symbols)", env!("CARGO_PKG_VERSION"));
    // No graceful drain: SSE streams never end on their own, so a drain would
    // hang. Clients reconnect (EventSource does) and sessions resume.
    tokio::select! {
        r = axum::serve(listener, router) => {
            if let Err(e) = r {
                logln!("ceres-stream: server error: {e}");
                std::process::exit(1);
            }
        }
        _ = tokio::signal::ctrl_c() => logln!("ceres-stream: stopping"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_tiers_dedupe_and_budget() {
        assert_eq!(
            parse(&["aapl,msft", "MSFT,nvda,tsla", "x,y"], 4),
            vec![vec!["AAPL".to_string(), "MSFT".into()], vec!["NVDA".into(), "TSLA".into()], vec![]]
        );
        assert_eq!(parse(&[&"A".repeat(25), " ,b"], 10), vec![Vec::<String>::new(), vec!["B".into()]]);
    }
}
