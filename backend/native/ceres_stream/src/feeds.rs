//! News feeds: one place that decides when a host may be asked, for every
//! process on this machine. Twin of `backend/feed_gate.py` (the gate) and of the
//! ElementTree half of `backend/rss.py` (the parser).
//!
//!   POST /api/feed {url, limit?, parse?, headers?: {user-agent, accept}}
//!     → {"status":200,"elapsed":s,"title":…,"items":[…]}   the feed, raw text
//!     → {"status":403,"elapsed":s,"until":epoch|null}      the host refused
//!     → {"resting":true,"until":epoch}                     not asked: it rests
//!     → {"error":"timeout|dns|connection|busy|too_large"}
//!     → 200 application/octet-stream + x-upstream-status   the bytes: parse:false,
//!       or a feed this parser does not read (the caller has a lenient one)
//!   GET  /api/feed/status
//!
//! Only https URLs on the hosts of `backend/feed_hosts.json` are fetched, and a
//! redirect may only lead to one of them: this is not an open proxy.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use axum::body::Bytes;
use axum::extract::State;
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::sync::Semaphore;

const POLICY: &str = include_str!("../../../feed_hosts.json");
const USER_AGENT: &str = "Mozilla/5.0 (compatible; ceres/1.0; +news)";
const CONNECT_S: u64 = 4;
const READ_S: u64 = 8;
const TOTAL_S: u64 = 20;
const MAX_BODY: usize = 8 * 1024 * 1024;
const MAX_REDIRECTS: usize = 5;

#[derive(Deserialize, Clone)]
pub struct Policy {
    pub default_inflight: usize,
    pub queue_s: f64,
    pub trip: u32,
    pub rest_s: f64,
    pub rest_429_s: f64,
    pub rest_429_max_s: f64,
    pub retry_after_max_s: f64,
    pub hosts: HashMap<String, usize>,
}

pub fn policy() -> Policy {
    serde_json::from_str(POLICY).expect("feed_hosts.json")
}

// ── The gate ─────────────────────────────────────────────────────────────────

/// What one host has answered lately, and whether it may be asked.
#[derive(Default, Clone, Debug, PartialEq)]
pub struct Rest {
    /// Refusals in a row (4xx that is not 404 / 408).
    pub refusals: u32,
    /// Rate limits in a row, each after the rest of the one before.
    pub strikes: u32,
    pub until: f64,
}

impl Rest {
    /// When the host may be asked again, or None: it may be asked now.
    pub fn resting(&self, now: f64) -> Option<f64> {
        (now < self.until).then_some(self.until)
    }

    /// Count one HTTP answer. 429 rests the host at once, longer each time;
    /// any other refusal only after `trip` in a row. Timeouts and 5xx are
    /// outages, not refusals: they change nothing.
    pub fn answered(&mut self, p: &Policy, status: u16, retry_after: Option<f64>, now: f64) {
        if status < 400 || status == 404 {
            // An answer sent before the host began to refuse does not lift the rest.
            if now >= self.until {
                self.refusals = 0;
                self.strikes = 0;
            }
            return;
        }
        if status >= 500 || status == 408 {
            return;
        }
        self.refusals += 1;
        if status == 429 {
            if now < self.until {
                return; // sent together with the one that started this rest
            }
            self.strikes += 1;
            let step = p.rest_429_s * 2f64.powi(self.strikes.min(16) as i32 - 1);
            let asked = retry_after.unwrap_or(0.0).clamp(0.0, p.retry_after_max_s);
            self.until = now + step.min(p.rest_429_max_s).max(asked);
        } else if self.refusals >= p.trip {
            self.until = self.until.max(now + p.rest_s);
        }
    }
}

struct Host {
    slots: Arc<Semaphore>,
    inflight: usize,
    rest: Mutex<Rest>,
    stats: Mutex<Stats>,
}

#[derive(Default, Clone, Serialize)]
struct Stats {
    calls: u64,
    refused: u64,
    failed: u64,
    skipped_resting: u64,
    busy: u64,
    last_status: Option<u16>,
}

pub struct Feeds {
    policy: Policy,
    client: reqwest::Client,
    hosts: Mutex<HashMap<String, Arc<Host>>>,
    /// Tests only: `127.0.0.1:<port>`, reached over plain http.
    test_host: Option<String>,
}

fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

/// The gate key of a URL that may be fetched, None when it may not.
fn allowed(url: &reqwest::Url, policy: &Policy, test_host: Option<&str>) -> Option<String> {
    let host = url.host_str()?.to_ascii_lowercase();
    if let Some(t) = test_host {
        if url.scheme() == "http" && format!("{host}:{}", url.port().unwrap_or(80)) == t {
            return Some(host);
        }
    }
    let plain = url.port().is_none() && url.username().is_empty() && url.password().is_none();
    (url.scheme() == "https" && plain && policy.hosts.contains_key(&host)).then_some(host)
}

impl Feeds {
    pub fn new(test_host: Option<String>) -> Arc<Self> {
        let policy = policy();
        let (p, t) = (policy.clone(), test_host.clone());
        let redirect = reqwest::redirect::Policy::custom(move |a| {
            if a.previous().len() > MAX_REDIRECTS || allowed(a.url(), &p, t.as_deref()).is_none() {
                a.error("redirect not allowed")
            } else {
                a.follow()
            }
        });
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(CONNECT_S))
            .read_timeout(Duration::from_secs(READ_S))
            .timeout(Duration::from_secs(TOTAL_S))
            .pool_idle_timeout(Duration::from_secs(90))
            .redirect(redirect)
            .build()
            .expect("http client");
        Arc::new(Self { policy, client, hosts: Mutex::new(HashMap::new()), test_host })
    }

    fn host(&self, name: &str) -> Arc<Host> {
        let mut hosts = self.hosts.lock().unwrap();
        Arc::clone(hosts.entry(name.to_string()).or_insert_with(|| {
            let n = self.policy.hosts.get(name).copied().unwrap_or(self.policy.default_inflight).max(1);
            Arc::new(Host {
                slots: Arc::new(Semaphore::new(n)),
                inflight: n,
                rest: Mutex::default(),
                stats: Mutex::default(),
            })
        }))
    }

    fn status(&self) -> Value {
        let t = now();
        let hosts = self.hosts.lock().unwrap();
        let mut rows: Vec<(&String, &Arc<Host>)> = hosts.iter().collect();
        rows.sort_by_key(|(k, _)| k.as_str());
        let map: serde_json::Map<String, Value> = rows
            .into_iter()
            .map(|(name, h)| {
                let mut v = serde_json::to_value(h.stats.lock().unwrap().clone()).unwrap_or_default();
                let rest = h.rest.lock().unwrap().clone();
                v["max_inflight"] = h.inflight.into();
                v["inflight"] = (h.inflight - h.slots.available_permits()).into();
                v["refusals"] = rest.refusals.into();
                v["rest_until"] = json!(rest.resting(t));
                (name.clone(), v)
            })
            .collect();
        json!({"engine": "rust", "hosts": map})
    }
}

// ── The request ──────────────────────────────────────────────────────────────

#[derive(Deserialize)]
pub struct FeedIn {
    url: String,
    #[serde(default)]
    limit: Option<usize>,
    #[serde(default = "yes")]
    parse: bool,
    #[serde(default)]
    headers: HashMap<String, String>,
}

fn yes() -> bool {
    true
}

fn refuse(code: StatusCode, msg: &str) -> Response {
    (code, Json(json!({"detail": msg}))).into_response()
}

/// Kind of a failed request in `upstream_health`'s words. Never the message:
/// it quotes the URL.
fn kind_of(e: &reqwest::Error) -> &'static str {
    if e.is_timeout() {
        return "timeout";
    }
    let mut src: Option<&dyn std::error::Error> = std::error::Error::source(e);
    while let Some(s) = src {
        let m = s.to_string().to_ascii_lowercase();
        if m.contains("dns error") || m.contains("failed to lookup") || m.contains("getaddrinfo") {
            return "dns";
        }
        if m.contains("timed out") {
            return "timeout";
        }
        src = s.source();
    }
    "connection"
}

async fn read_body(res: reqwest::Response) -> Result<Vec<u8>, &'static str> {
    let mut body = Vec::new();
    let mut chunks = res.bytes_stream();
    while let Some(chunk) = chunks.next().await {
        let chunk = chunk.map_err(|e| kind_of(&e))?;
        if body.len() + chunk.len() > MAX_BODY {
            return Err("too_large");
        }
        body.extend_from_slice(&chunk);
    }
    Ok(body)
}

pub async fn feed(State(feeds): State<Arc<Feeds>>, headers: HeaderMap, body: Bytes) -> Response {
    // A page cannot send this content type across origins without a preflight,
    // which nothing here answers.
    let is_json = headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.split(';').next().unwrap_or("").trim().eq_ignore_ascii_case("application/json"));
    if !is_json {
        return refuse(StatusCode::UNPROCESSABLE_ENTITY, "Body must be application/json");
    }
    let Ok(req) = serde_json::from_slice::<FeedIn>(&body) else {
        return refuse(StatusCode::UNPROCESSABLE_ENTITY, "Invalid body");
    };
    let Some((url, name)) = reqwest::Url::parse(&req.url)
        .ok()
        .and_then(|u| allowed(&u, &feeds.policy, feeds.test_host.as_deref()).map(|h| (u, h)))
    else {
        return refuse(StatusCode::FORBIDDEN, "Host not in feed_hosts.json");
    };

    let host = feeds.host(&name);
    let resting = |h: &Host| {
        let until = h.rest.lock().unwrap().resting(now());
        until.map(|u| {
            h.stats.lock().unwrap().skipped_resting += 1;
            Json(json!({"resting": true, "until": u})).into_response()
        })
    };
    if let Some(r) = resting(&host) {
        return r;
    }
    let queue = Duration::from_secs_f64(feeds.policy.queue_s);
    let Ok(Ok(_slot)) = tokio::time::timeout(queue, Arc::clone(&host.slots).acquire_owned()).await else {
        host.stats.lock().unwrap().busy += 1;
        return Json(json!({"error": "busy"})).into_response();
    };
    // The host may have refused someone else while this one waited its turn.
    if let Some(r) = resting(&host) {
        return r;
    }

    let mut out = feeds.client.get(url);
    let pick = |k: &str| req.headers.iter().find(|(n, _)| n.eq_ignore_ascii_case(k)).map(|(_, v)| v.as_str());
    out = out.header(reqwest::header::USER_AGENT, pick("user-agent").unwrap_or(USER_AGENT));
    if let Some(a) = pick("accept") {
        out = out.header(reqwest::header::ACCEPT, a);
    }
    let started = Instant::now();
    host.stats.lock().unwrap().calls += 1;
    let failed = |kind: &str| {
        host.stats.lock().unwrap().failed += 1;
        Json(json!({"error": kind, "elapsed": started.elapsed().as_secs_f64()})).into_response()
    };
    let res = match out.send().await {
        Ok(r) => r,
        Err(e) => return failed(kind_of(&e)),
    };
    let status = res.status().as_u16();
    let retry_after = res
        .headers()
        .get(reqwest::header::RETRY_AFTER)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.trim().parse::<f64>().ok())
        .filter(|v| v.is_finite());
    let until = {
        let mut rest = host.rest.lock().unwrap();
        let t = now();
        rest.answered(&feeds.policy, status, retry_after, t);
        rest.resting(t)
    };
    {
        let mut s = host.stats.lock().unwrap();
        s.last_status = Some(status);
        s.refused += u64::from((400..500).contains(&status) && status != 404 && status != 408);
    }
    if !(200..300).contains(&status) {
        let elapsed = started.elapsed().as_secs_f64();
        return Json(json!({"status": status, "elapsed": elapsed, "until": until})).into_response();
    }
    let bytes = match read_body(res).await {
        Ok(b) => b,
        Err(kind) => return failed(kind),
    };
    let elapsed = started.elapsed().as_secs_f64();
    drop(_slot);
    if req.parse {
        if let Some((title, items)) = parse(&bytes, req.limit) {
            return Json(json!({"status": status, "elapsed": elapsed, "title": title, "items": items}))
                .into_response();
        }
    }
    let heads = [
        (header::CONTENT_TYPE, "application/octet-stream".to_string()),
        (header::HeaderName::from_static("x-upstream-status"), status.to_string()),
        (header::HeaderName::from_static("x-upstream-elapsed"), format!("{elapsed:.3}")),
    ];
    (heads, bytes).into_response()
}

pub async fn status(State(feeds): State<Arc<Feeds>>) -> Json<Value> {
    Json(feeds.status())
}

// ── The parser ───────────────────────────────────────────────────────────────

/// One headline as the XML has it: entities the XML escaped are resolved, the
/// HTML inside is not touched. `rss._finish` (Python) resolves HTML entities and
/// dates, with the same functions its own parser uses.
#[derive(Serialize, Debug, Default, PartialEq)]
pub struct Item {
    pub title: String,
    pub link: String,
    pub summary: String,
    pub content: String,
    pub published: String,
    pub updated: String,
    pub thumbnail: String,
    pub video_id: String,
    /// (true = Atom `term` attribute, false = element text, which is HTML-escaped)
    pub categories: Vec<(bool, String)>,
}

type Node<'a, 'i> = roxmltree::Node<'a, 'i>;

fn local(n: &Node) -> String {
    n.tag_name().name().to_lowercase()
}

/// ElementTree's `el.text`: what comes before the first child element.
fn lead(n: &Node) -> String {
    n.children().take_while(|c| !c.is_element()).filter_map(|c| c.is_text().then(|| c.text()).flatten()).collect()
}

/// All the text of an element, child elements included.
fn text(n: &Node) -> String {
    n.descendants().filter_map(|c| c.is_text().then(|| c.text()).flatten()).collect()
}

fn fill(slot: &mut String, value: impl FnOnce() -> String) {
    if slot.trim().is_empty() {
        *slot = value();
    }
}

fn item(el: &Node) -> Item {
    let mut it = Item::default();
    for c in el.children().filter(Node::is_element) {
        match local(&c).as_str() {
            "category" => {
                let term = c.attribute("term").unwrap_or("");
                it.categories.push(if term.is_empty() { (false, text(&c)) } else { (true, term.to_string()) });
            }
            "title" => fill(&mut it.title, || text(&c)),
            "link" => match c.attribute("href") {
                None => fill(&mut it.link, || lead(&c).trim().to_string()),
                Some(href) if c.attribute("rel").unwrap_or("alternate") == "alternate" => {
                    it.link = href.trim().to_string();
                }
                Some(href) => fill(&mut it.link, || href.trim().to_string()),
            },
            "description" | "summary" => fill(&mut it.summary, || text(&c)),
            "content" => fill(&mut it.content, || text(&c)),
            "pubdate" | "published" => fill(&mut it.published, || lead(&c)),
            "updated" | "date" => fill(&mut it.updated, || lead(&c)),
            "thumbnail" => fill(&mut it.thumbnail, || c.attribute("url").unwrap_or("").to_string()),
            "videoid" => it.video_id = lead(&c).trim().to_string(),
            "group" => {
                for s in c.children().filter(|s| s.is_element() && local(s) == "thumbnail") {
                    fill(&mut it.thumbnail, || s.attribute("url").unwrap_or("").to_string());
                }
            }
            _ => {}
        }
    }
    it
}

/// The bytes as text when that is certain: UTF-8, or pure ASCII under any
/// declared encoding (EDGAR declares ISO-8859-1).
fn decoded(body: &[u8]) -> Option<&str> {
    let s = std::str::from_utf8(body).ok()?;
    let s = s.trim_start_matches('\u{feff}').trim_start();
    if s.is_ascii() {
        return Some(s);
    }
    let decl = s.strip_prefix("<?xml").and_then(|r| r.split_once("?>")).map(|(d, _)| d.to_ascii_lowercase());
    match decl {
        Some(d) if d.contains("encoding") => (d.contains("\"utf-8\"") || d.contains("'utf-8'")).then_some(s),
        _ => Some(s),
    }
}

/// (feed title, items), or None for anything that is not a well-formed feed —
/// the caller then gets the bytes and its own, lenient parser decides.
pub fn parse(body: &[u8], limit: Option<usize>) -> Option<(String, Vec<Item>)> {
    // roxmltree refuses any DTD, so no entity can be defined or expanded here.
    let doc = roxmltree::Document::parse(decoded(body)?).ok()?;
    let root = doc.root_element();
    let child = |n: &Node<'_, '_>, name: &str| n.children().find(|c| c.is_element() && local(c) == name).map(|c| c.id());
    let get = |id| doc.get_node(id);
    let (channel, holder, tag) = match local(&root).as_str() {
        "rss" => {
            let ch = get(child(&root, "channel")?)?;
            (Some(ch), ch, "item")
        }
        "rdf" => (child(&root, "channel").and_then(get), root, "item"),
        "feed" => (Some(root), root, "entry"),
        _ => return None,
    };
    let title = channel
        .and_then(|c| child(&c, "title"))
        .and_then(get)
        .map(|t| text(&t))
        .unwrap_or_default();
    let items = holder
        .children()
        .filter(|c| c.is_element() && local(c) == tag)
        .take(limit.unwrap_or(usize::MAX).max(1))
        .map(|c| item(&c))
        .collect();
    Some((title, items))
}

// ── Twin checks (tests/test_feed_engine.py) ──────────────────────────────────

/// `--feed-gate`: one JSON array of [status, retry_after|null, t] per stdin line →
/// the state after each answer, as [refusals, strikes, until].
pub fn gate_line(line: &str) -> Value {
    let p = policy();
    let mut rest = Rest::default();
    let steps: Vec<(u16, Option<f64>, f64)> = serde_json::from_str(line).unwrap_or_default();
    steps
        .into_iter()
        .map(|(status, after, t)| {
            rest.answered(&p, status, after, t);
            json!([rest.refusals, rest.strikes, rest.until])
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_listed_https_hosts() {
        let p = policy();
        let ok = |u: &str| allowed(&reqwest::Url::parse(u).unwrap(), &p, None).is_some();
        assert!(ok("https://news.google.com/rss/search?q=x"));
        assert!(!ok("http://news.google.com/rss"));
        assert!(!ok("https://news.google.com:8443/rss"));
        assert!(!ok("https://user:pw@news.google.com/rss"));
        assert!(!ok("https://news.google.com.evil.example/rss"));
        assert!(!ok("http://127.0.0.1:9317/api/v2/portfolio"));
        assert!(!ok("https://localhost/"));
    }

    #[test]
    fn one_429_rests_and_the_next_rests_longer() {
        let (p, mut r) = (policy(), Rest::default());
        r.answered(&p, 429, None, 1000.0);
        assert_eq!(r.resting(1000.0), Some(1060.0));
        r.answered(&p, 429, None, 1001.0); // was in flight already
        r.answered(&p, 200, None, 1002.0); // so was this one: the rest stays
        assert_eq!(r.resting(1002.0), Some(1060.0));
        r.answered(&p, 429, None, 1061.0);
        assert_eq!(r.until, 1061.0 + 120.0);
        r.answered(&p, 429, Some(900.0), 1200.0);
        assert_eq!(r.until, 1200.0 + 900.0);
        r.answered(&p, 200, None, 3000.0);
        assert_eq!((r.refusals, r.strikes), (0, 0));
    }

    #[test]
    fn a_block_needs_a_run_and_outages_do_not_count() {
        let (p, mut r) = (policy(), Rest::default());
        for i in 0..p.trip - 1 {
            r.answered(&p, 403, None, f64::from(i));
            r.answered(&p, 503, None, f64::from(i));
        }
        assert_eq!(r.resting(10.0), None);
        r.answered(&p, 403, None, 10.0);
        assert_eq!(r.resting(10.0), Some(10.0 + p.rest_s));
    }

    #[test]
    fn reads_rss_and_leaves_the_rest_to_the_caller() {
        let rss = b"\n<?xml version=\"1.0\" encoding=\"ISO-8859-1\"?><rss><channel><title>T</title>\
            <item><title>A &amp;amp; B</title><link> https://e/a </link><category>X</category></item>\
            <item><title><![CDATA[C]]></title></item></channel></rss>";
        let (title, items) = parse(rss, Some(1)).unwrap();
        assert_eq!((title.as_str(), items.len()), ("T", 1));
        assert_eq!((items[0].title.as_str(), items[0].link.as_str()), ("A &amp; B", "https://e/a"));
        assert!(parse(b"<html><body>no</body></html>", None).is_none());
        assert!(parse(b"<rss><channel><title>R&D</title></channel></rss>", None).is_none());
        assert!(parse(b"<!DOCTYPE rss [<!ENTITY a \"b\">]><rss><channel/></rss>", None).is_none());
    }
}
