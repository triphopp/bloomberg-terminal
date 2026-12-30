//! Live quote hub — Yahoo streaming sockets shared by every SSE client.
//! Twin of `backend/quote_stream.py`; read that file's header for the why.
//!
//! * Symbols are sharded, at most `SHARD_CAP` per socket (Yahoo serves the
//!   first 100 a connection subscribes and silently drops the rest). Each shard
//!   owns one socket and its reconnect loop, and resubscribes its whole set on
//!   every connect.
//! * Subscriptions are ref-counted per tier (FOCUS / VISIBLE / MOUNTED); a
//!   symbol's tier is the best any client gave it. Over the process budget,
//!   `allocate` keeps the best tier first and, within a tier, what already
//!   streams. acquire/release only touch the counts and wake the reconciler;
//!   the wake coalesces (one `Notify` permit), so a burst costs one pass.
//! * Ticks land in `latest` with a version counter; SSE clients read it on
//!   their own clock. No tick queue: a price is latest-wins. Overnight ticks
//!   (20:00–04:00 ET) have a map of their own and never touch `latest`.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Map, Value};
use tokio::sync::{mpsc, Notify};
use tokio::task::JoinHandle;
use tokio_tungstenite::tungstenite::Message;

use crate::decode::{decode, Session, Tick};

pub const URL: &str = "wss://streamer.finance.yahoo.com/?version=2";
/// Yahoo serves 100 per connection; the rest is headroom.
pub const SHARD_CAP: usize = 90;
const BACKOFF_MAX_S: u64 = 60;
const PING_S: u64 = 20;
const CONNECT_TIMEOUT_S: u64 = 15;

// A tier is the index of the list it came in (`main::parse` = focus, symbols, mounted).
#[allow(dead_code)]
pub const FOCUS: usize = 0;
#[allow(dead_code)]
pub const VISIBLE: usize = 1;
pub const MOUNTED: usize = 2;

/// The bookkeeping a session registry needs from the hub (tests inject a recorder).
pub trait Refs: Send + Sync {
    fn acquire(&self, symbols: &[String], tier: usize);
    fn release(&self, symbols: &[String], tier: usize);
}

pub fn tier_of(c: &[u32; 3]) -> usize {
    (0..3).find(|&t| c[t] > 0).unwrap_or(MOUNTED)
}

/// Symbols that get a slot. demand = symbol -> (tier, seq).
/// Best tier first; within a tier a symbol already streaming beats a new one,
/// then the older ask.
pub fn allocate(
    demand: &HashMap<String, (usize, u64)>,
    held: &HashSet<String>,
    budget: usize,
) -> HashSet<String> {
    if demand.len() <= budget {
        return demand.keys().cloned().collect();
    }
    let mut order: Vec<&String> = demand.keys().collect();
    order.sort_by_key(|s| {
        let (t, q) = demand[*s];
        (t, !held.contains(*s), q)
    });
    order.into_iter().take(budget).cloned().collect()
}

/// Pure placement: (remove per shard, add per shard, overflow for new shards).
/// Symbols stay where they are; new ones fill free slots in order, then spill.
pub fn plan(
    shards: &[BTreeSet<String>],
    wanted: &HashSet<String>,
    cap: usize,
) -> (Vec<BTreeSet<String>>, Vec<BTreeSet<String>>, Vec<String>) {
    let remove: Vec<BTreeSet<String>> = shards
        .iter()
        .map(|s| s.iter().filter(|x| !wanted.contains(*x)).cloned().collect())
        .collect();
    let placed: HashSet<&String> = shards.iter().flatten().filter(|x| wanted.contains(*x)).collect();
    let mut new: Vec<String> = wanted.iter().filter(|x| !placed.contains(x)).cloned().collect();
    new.sort();
    let mut add = Vec::with_capacity(shards.len());
    let mut rest = new.into_iter();
    for (s, r) in shards.iter().zip(&remove) {
        let free = cap.saturating_sub(s.len() - r.len());
        add.push(rest.by_ref().take(free).collect::<BTreeSet<String>>());
    }
    (remove, add, rest.collect())
}

#[derive(Default)]
struct State {
    refs: HashMap<String, [u32; 3]>,
    seq: HashMap<String, u64>,
    seq_next: u64,
    live: HashSet<String>,
    considered: HashSet<String>,
    latest: HashMap<String, (u64, Tick)>,
    overnight: HashMap<String, (u64, Tick)>,
    version: u64,
    last_msg_at: Option<Instant>,
}

enum Cmd {
    Subscribe(Vec<String>),
    Unsubscribe(Vec<String>),
}

pub struct Shard {
    pub id: u64,
    symbols: Mutex<BTreeSet<String>>,
    connected: AtomicBool,
    closed: AtomicBool,
    tx: mpsc::UnboundedSender<Cmd>,
    task: Mutex<Option<JoinHandle<()>>>,
    connects: AtomicU64,
    drops: AtomicU64,
    last_error: Mutex<Option<String>>,
}

impl Shard {
    fn send(&self, verb: fn(Vec<String>) -> Cmd, symbols: &BTreeSet<String>) {
        if !symbols.is_empty() {
            // Not connected: dropped by the shard; its connect path subscribes the whole set.
            let _ = self.tx.send(verb(symbols.iter().cloned().collect()));
        }
    }
}

pub struct Hub {
    state: Mutex<State>,
    wake: Notify,
    shards: Mutex<Vec<Arc<Shard>>>,
    next_id: AtomicU64,
    pub max_symbols: usize,
    url: String,
}

impl Hub {
    pub fn new(max_symbols: usize, url: Option<String>) -> Arc<Hub> {
        Arc::new(Hub {
            state: Mutex::new(State::default()),
            wake: Notify::new(),
            shards: Mutex::new(Vec::new()),
            next_id: AtomicU64::new(0),
            max_symbols: max_symbols.max(1),
            url: url.unwrap_or_else(|| URL.to_string()),
        })
    }

    /// The reconciler: one pass per (coalesced) wake. Spawn once at start-up.
    pub fn spawn(self: &Arc<Self>) {
        let hub = Arc::clone(self);
        tokio::spawn(async move {
            loop {
                hub.wake.notified().await;
                hub.reconcile();
            }
        });
    }

    fn poke(&self) {
        self.wake.notify_one();
    }

    pub fn on_frame(&self, raw: &[u8]) {
        let now = Instant::now();
        let t = decode(raw);
        let mut st = self.state.lock().unwrap();
        st.last_msg_at = Some(now);
        if let Some((sym, tick, session)) = t {
            st.version += 1;
            let v = st.version;
            match session {
                Session::Regular => st.latest.insert(sym, (v, tick)),
                Session::Overnight => st.overnight.insert(sym, (v, tick)),
            };
        }
    }

    fn reconcile(self: &Arc<Self>) {
        let shards: Vec<Arc<Shard>> = self.shards.lock().unwrap().clone();
        let sets: Vec<BTreeSet<String>> =
            shards.iter().map(|sh| sh.symbols.lock().unwrap().clone()).collect();
        let held: HashSet<String> = sets.iter().flatten().cloned().collect();
        let demand: HashMap<String, (usize, u64)> = {
            let st = self.state.lock().unwrap();
            st.refs.iter().map(|(s, c)| (s.clone(), (tier_of(c), st.seq[s]))).collect()
        };
        let wanted = allocate(&demand, &held, self.max_symbols);
        {
            let mut st = self.state.lock().unwrap();
            st.live = wanted.clone();
            st.considered = demand.keys().cloned().collect();
        }
        let (remove, add, overflow) = plan(&sets, &wanted, SHARD_CAP);
        for ((sh, r), a) in shards.iter().zip(&remove).zip(&add) {
            if !r.is_empty() {
                sh.symbols.lock().unwrap().retain(|x| !r.contains(x));
                sh.send(Cmd::Unsubscribe, r);
            }
            if !a.is_empty() {
                sh.symbols.lock().unwrap().extend(a.iter().cloned());
                sh.send(Cmd::Subscribe, a);
            }
        }
        let mut list = self.shards.lock().unwrap();
        for chunk in overflow.chunks(SHARD_CAP) {
            let (tx, rx) = mpsc::unbounded_channel();
            let sh = Arc::new(Shard {
                id: self.next_id.fetch_add(1, Ordering::Relaxed),
                symbols: Mutex::new(chunk.iter().cloned().collect()),
                connected: AtomicBool::new(false),
                closed: AtomicBool::new(false),
                tx,
                task: Mutex::new(None),
                connects: AtomicU64::new(0),
                drops: AtomicU64::new(0),
                last_error: Mutex::new(None),
            });
            let handle = tokio::spawn(run_shard(Arc::clone(self), Arc::clone(&sh), rx));
            *sh.task.lock().unwrap() = Some(handle);
            list.push(sh);
        }
        list.retain(|sh| {
            if sh.symbols.lock().unwrap().is_empty() {
                sh.closed.store(true, Ordering::SeqCst);
                if let Some(h) = sh.task.lock().unwrap().take() {
                    h.abort();
                }
                false
            } else {
                true
            }
        });
    }

    /// (live, denied) among these symbols. One not yet placed is in neither.
    pub fn coverage(&self, symbols: &[String]) -> (Vec<String>, Vec<String>) {
        let st = self.state.lock().unwrap();
        let live = symbols.iter().filter(|s| st.live.contains(*s)).cloned().collect();
        let denied = symbols
            .iter()
            .filter(|s| st.considered.contains(*s) && !st.live.contains(*s))
            .cloned()
            .collect();
        (live, denied)
    }

    /// Every open shard holds a live socket. False with no shards.
    pub fn connected(&self) -> bool {
        let list = self.shards.lock().unwrap();
        !list.is_empty() && list.iter().all(|sh| sh.connected.load(Ordering::SeqCst))
    }

    /// Ticks for `symbols` newer than version `since`, and the current version.
    /// Both sessions share the version counter.
    pub fn snapshot(&self, symbols: &[String], since: u64, session: Session) -> (u64, Map<String, Value>) {
        let st = self.state.lock().unwrap();
        let src = match session {
            Session::Regular => &st.latest,
            Session::Overnight => &st.overnight,
        };
        let mut out = Map::new();
        for s in symbols {
            if let Some((v, t)) = src.get(s) {
                if *v > since {
                    out.insert(s.clone(), serde_json::to_value(t).unwrap_or(Value::Null));
                }
            }
        }
        (st.version, out)
    }

    pub fn status(&self) -> Value {
        let shards: Vec<Value> = self
            .shards
            .lock()
            .unwrap()
            .iter()
            .map(|sh| {
                json!({
                    "id": sh.id,
                    "symbols": sh.symbols.lock().unwrap().len(),
                    "connected": sh.connected.load(Ordering::SeqCst),
                    "connects": sh.connects.load(Ordering::Relaxed),
                    "drops": sh.drops.load(Ordering::Relaxed),
                    "last_error": sh.last_error.lock().unwrap().clone(),
                })
            })
            .collect();
        let st = self.state.lock().unwrap();
        let mut wanted: Vec<&String> = st.refs.keys().collect();
        wanted.sort();
        let mut denied: Vec<&String> = st
            .considered
            .iter()
            .filter(|s| !st.live.contains(*s) && st.refs.contains_key(*s))
            .collect();
        denied.sort();
        let age = st.last_msg_at.map(|t| (t.elapsed().as_secs_f64() * 10.0).round() / 10.0);
        json!({
            "connected": !shards.is_empty() && shards.iter().all(|s| s["connected"] == true),
            "symbols": wanted,
            "live": st.live.len(),
            "denied": denied,
            "max_symbols": self.max_symbols,
            "shards": shards,
            "shard_cap": SHARD_CAP,
            "last_message_age_s": age,
            "cached": st.latest.len(),
            "engine": "rust",
        })
    }

    #[cfg(test)]
    pub fn shard_sets(&self) -> Vec<BTreeSet<String>> {
        self.shards.lock().unwrap().iter().map(|s| s.symbols.lock().unwrap().clone()).collect()
    }

    #[cfg(test)]
    pub fn reconcile_now(self: &Arc<Self>) {
        self.reconcile();
    }

    #[cfg(test)]
    pub fn refs_len(&self) -> usize {
        self.state.lock().unwrap().refs.len()
    }
}

impl Refs for Hub {
    fn acquire(&self, symbols: &[String], tier: usize) {
        let mut changed = false;
        {
            let mut st = self.state.lock().unwrap();
            for s in symbols {
                if !st.refs.contains_key(s) {
                    st.refs.insert(s.clone(), [0; 3]);
                    let q = st.seq_next;
                    st.seq.insert(s.clone(), q);
                    st.seq_next += 1;
                    changed = true;
                } else if tier < tier_of(&st.refs[s]) {
                    changed = true; // promoted: may now win a slot
                }
                st.refs.get_mut(s).unwrap()[tier] += 1;
            }
        }
        if changed {
            self.poke();
        }
    }

    fn release(&self, symbols: &[String], tier: usize) {
        let mut changed = false;
        {
            let mut st = self.state.lock().unwrap();
            for s in symbols {
                let Some(c) = st.refs.get_mut(s) else { continue };
                if c[tier] == 0 {
                    continue;
                }
                let before = tier_of(c);
                c[tier] -= 1;
                if c.iter().all(|&n| n == 0) {
                    st.refs.remove(s);
                    st.seq.remove(s);
                    changed = true;
                } else if tier_of(c) != before {
                    changed = true; // demoted: may lose its slot
                }
            }
        }
        if changed {
            self.poke();
        }
    }
}

fn record(sh: &Shard, what: &str) {
    sh.drops.fetch_add(1, Ordering::Relaxed);
    *sh.last_error.lock().unwrap() = Some(what.to_string());
    crate::logline::logln!("ceres-stream: shard {} dropped: {}", sh.id, what);
}

/// Error text without anything that could carry a URL (the upstream-log rule).
fn kind_of(e: &tokio_tungstenite::tungstenite::Error) -> String {
    use tokio_tungstenite::tungstenite::Error as E;
    match e {
        E::Io(io) => format!("io: {:?}", io.kind()),
        E::Tls(_) => "tls".into(),
        E::Http(r) => format!("http {}", r.status().as_u16()),
        E::ConnectionClosed | E::AlreadyClosed => "closed".into(),
        E::Protocol(_) => "protocol".into(),
        E::Capacity(_) => "capacity".into(),
        _ => "other".into(),
    }
}

async fn run_shard(hub: Arc<Hub>, sh: Arc<Shard>, mut rx: mpsc::UnboundedReceiver<Cmd>) {
    let mut backoff = 2u64;
    while !sh.closed.load(Ordering::SeqCst) {
        let conn = tokio::time::timeout(
            Duration::from_secs(CONNECT_TIMEOUT_S),
            tokio_tungstenite::connect_async(hub.url.as_str()),
        )
        .await;
        match conn {
            Err(_) => record(&sh, "connect timeout"),
            Ok(Err(e)) => record(&sh, &kind_of(&e)),
            Ok(Ok((ws, _))) => {
                let (mut write, mut read) = ws.split();
                // Commands queued while down are stale: the whole set goes now.
                while rx.try_recv().is_ok() {}
                let syms: Vec<String> = sh.symbols.lock().unwrap().iter().cloned().collect();
                let first = if syms.is_empty() {
                    Ok(())
                } else {
                    write.send(Message::Text(json!({ "subscribe": syms }).to_string().into())).await
                };
                if let Err(e) = first {
                    record(&sh, &kind_of(&e));
                } else {
                    sh.connected.store(true, Ordering::SeqCst);
                    sh.connects.fetch_add(1, Ordering::Relaxed);
                    backoff = 2;
                    let why = pump(&hub, &mut write, &mut read, &mut rx).await;
                    sh.connected.store(false, Ordering::SeqCst);
                    if !sh.closed.load(Ordering::SeqCst) {
                        record(&sh, &why);
                    }
                }
            }
        }
        if sh.closed.load(Ordering::SeqCst) {
            break;
        }
        tokio::time::sleep(Duration::from_secs(backoff)).await;
        backoff = (backoff * 2).min(BACKOFF_MAX_S);
    }
}

/// Read ticks, forward (un)subscribes, ping every 20 s; returns why it stopped.
async fn pump<W, R>(
    hub: &Hub,
    write: &mut W,
    read: &mut R,
    rx: &mut mpsc::UnboundedReceiver<Cmd>,
) -> String
where
    W: futures_util::Sink<Message, Error = tokio_tungstenite::tungstenite::Error> + Unpin,
    R: futures_util::Stream<Item = Result<Message, tokio_tungstenite::tungstenite::Error>> + Unpin,
{
    let mut ping = tokio::time::interval(Duration::from_secs(PING_S));
    ping.tick().await;
    let mut last_seen = Instant::now();
    loop {
        tokio::select! {
            m = read.next() => match m {
                Some(Ok(msg)) => {
                    last_seen = Instant::now();
                    match msg {
                        Message::Text(t) => hub.on_frame(t.as_bytes()),
                        Message::Binary(b) => hub.on_frame(&b),
                        Message::Close(_) => return "closed by server".into(),
                        _ => {}
                    }
                }
                Some(Err(e)) => return kind_of(&e),
                None => return "eof".into(),
            },
            c = rx.recv() => {
                let body = match c {
                    Some(Cmd::Subscribe(v)) => json!({ "subscribe": v }),
                    Some(Cmd::Unsubscribe(v)) => json!({ "unsubscribe": v }),
                    None => return "shard closed".into(),
                };
                if let Err(e) = write.send(Message::Text(body.to_string().into())).await {
                    return kind_of(&e);
                }
            },
            _ = ping.tick() => {
                if last_seen.elapsed() > Duration::from_secs(2 * PING_S) {
                    return "ping timeout".into();
                }
                if let Err(e) = write.send(Message::Ping(Vec::new().into())).await {
                    return kind_of(&e);
                }
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn syms(a: usize, b: usize) -> BTreeSet<String> {
        (a..b).map(|i| format!("S{i:04}")).collect()
    }

    #[test]
    fn plan_spills_into_new_shards_at_cap() {
        let wanted: HashSet<String> = syms(0, 250).into_iter().collect();
        let (r, a, o) = plan(&[], &wanted, 90);
        assert!(r.is_empty() && a.is_empty());
        assert_eq!(o.len(), 250);
    }

    #[test]
    fn plan_fills_free_slots_and_never_moves() {
        let shards = vec![syms(0, 90), syms(100, 160)];
        let mut wanted: HashSet<String> = syms(10, 90).into_iter().collect();
        wanted.extend(syms(100, 160));
        wanted.extend(syms(500, 545));
        let (r, a, o) = plan(&shards, &wanted, 90);
        assert_eq!(r, vec![syms(0, 10), BTreeSet::new()]);
        assert_eq!((a[0].len(), a[1].len(), o.len()), (10, 30, 5));
        let all: BTreeSet<String> = shards.iter().flatten().cloned().collect();
        for ((s, r), a) in shards.iter().zip(&r).zip(&a) {
            assert!(s.len() - r.len() + a.len() <= 90);
            assert!(a.is_disjoint(&all));
        }
    }

    #[test]
    fn allocate_tier_first_then_held_then_age() {
        let d: HashMap<String, (usize, u64)> = [
            ("F", (FOCUS, 9)),
            ("V_OLD", (VISIBLE, 1)),
            ("V_HELD", (VISIBLE, 5)),
            ("V_NEW", (VISIBLE, 7)),
            ("M_HELD", (MOUNTED, 0)),
        ]
        .into_iter()
        .map(|(k, v)| (k.to_string(), v))
        .collect();
        let held = |xs: &[&str]| xs.iter().map(|s| s.to_string()).collect::<HashSet<_>>();
        let want = |xs: &[&str]| xs.iter().map(|s| s.to_string()).collect::<HashSet<_>>();
        assert_eq!(allocate(&d, &HashSet::new(), 50).len(), 5);
        assert_eq!(allocate(&d, &held(&["V_HELD", "M_HELD"]), 3), want(&["F", "V_HELD", "V_OLD"]));
        assert_eq!(
            allocate(&d, &held(&["V_HELD", "V_NEW", "M_HELD"]), 3),
            want(&["F", "V_HELD", "V_NEW"])
        );
    }

    fn names(r: std::ops::Range<usize>) -> Vec<String> {
        r.map(|i| format!("S{i:04}")).collect()
    }

    #[tokio::test]
    async fn reconcile_shards_acquire_release_and_budget() {
        // An unreachable URL: shards try, fail, back off — placement is what is tested.
        let hub = Hub::new(100, Some("ws://127.0.0.1:9/".into()));
        hub.acquire(&names(0..200), VISIBLE);
        // budget 100: only 100 placed, the rest denied
        hub.reconcile_now();
        let lens: Vec<usize> = hub.shard_sets().iter().map(|s| s.len()).collect();
        assert_eq!(lens, vec![90, 10]);
        let (live, denied) = hub.coverage(&names(99..101));
        assert_eq!((live, denied), (names(99..100), names(100..101)));
        // FOCUS takes a slot from a VISIBLE one on an existing socket
        hub.acquire(&names(500..501), FOCUS);
        hub.reconcile_now();
        assert_eq!(hub.shard_sets().len(), 2);
        assert_eq!(hub.coverage(&names(500..501)).0, names(500..501));
        assert_eq!(hub.status()["live"], 100);
        // release all: shards close, refs empty
        hub.release(&names(0..200), VISIBLE);
        hub.release(&names(500..501), FOCUS);
        hub.reconcile_now();
        assert!(hub.shard_sets().is_empty());
        assert_eq!(hub.refs_len(), 0);
        assert!(!hub.connected());
    }

    #[test]
    fn tier_is_best_of_all_clients() {
        let hub = Hub::new(10, None);
        hub.acquire(&["X".into()], MOUNTED);
        hub.acquire(&["X".into()], FOCUS);
        assert_eq!(tier_of(&hub.state.lock().unwrap().refs["X"]), FOCUS);
        hub.release(&["X".into()], FOCUS);
        assert_eq!(tier_of(&hub.state.lock().unwrap().refs["X"]), MOUNTED);
        hub.release(&["X".into()], MOUNTED);
        assert_eq!(hub.refs_len(), 0);
    }

    #[test]
    fn coverage_silent_until_allocated_and_snapshot_versions() {
        let hub = Hub::new(10, None);
        hub.acquire(&["NEW".into()], VISIBLE);
        assert_eq!(hub.coverage(&["NEW".into()]), (vec![], vec![]));
        use crate::decode::PricingData;
        use base64::Engine;
        use prost::Message as _;
        let pb = PricingData { id: "ZZ".into(), price: 12.5, change: 0.5, change_percent: 4.0,
                               time: 42, market_hours: 1, ..Default::default() };
        let b64 = base64::engine::general_purpose::STANDARD.encode(pb.encode_to_vec());
        hub.on_frame(json!({"message": b64}).to_string().as_bytes());
        let (v, out) = hub.snapshot(&["ZZ".into()], 0, Session::Regular);
        assert_eq!(out["ZZ"], json!({"price": 12.5, "change": 0.5, "change_pct": 4.0, "ts": 42}));
        assert!(hub.snapshot(&["ZZ".into()], v, Session::Regular).1.is_empty());

        // an overnight tick: its own map, the regular price stays
        let pb = PricingData { id: "ZZ".into(), price: 12.0, time: 43, market_hours: 4, ..Default::default() };
        let b64 = base64::engine::general_purpose::STANDARD.encode(pb.encode_to_vec());
        hub.on_frame(json!({"message": b64}).to_string().as_bytes());
        assert!(hub.snapshot(&["ZZ".into()], v, Session::Regular).1.is_empty());
        let (v2, night) = hub.snapshot(&["ZZ".into()], v, Session::Overnight);
        assert_eq!(night["ZZ"], json!({"price": 12.0, "change": null, "change_pct": null, "ts": 43}));
        assert!(hub.snapshot(&["ZZ".into()], v2, Session::Overnight).1.is_empty());
    }
}
