//! What went wrong, once per problem: writes and reads `logs/errors.jsonl`.
//!
//! `logs/backend.log` says everything in the order it happened; a collector that
//! failed every hour for 17 days was in it 386 times and nobody was told. Python's
//! `logging` hands each WARNING and above to `ErrorLog.take` (backend/error_log.py:
//! only Python can reach its own exceptions); everything after that is here. The
//! same problem is one group, and the file gets
//!
//!   first   the first time this process meets the problem, with its traceback
//!   repeat  at most every `repeat_every` s after that: `count` more since the last line
//!
//! so a problem costs a few lines a day however often it happens. Fields: ts time
//! event level logger group message count, and when known error (exception type),
//! vendor (true: a data vendor or the network, not our code), where (our own deepest
//! frame, `routers/stock.py:stock_dividends`), trace (event `first`).
//!
//! What makes two records the same problem:
//!   with an exception  the logger, our deepest frame and the type — not the line
//!                      number, which an edit moves, nor the message, which has the symbol
//!   without            the logger, the function and the message with its numbers left out
//!   or                 what the caller says
//!
//! No numpy twin: held by the fixed answers below and tests/test_error_log.py.
//! Not `Sync` on purpose: the caller's handler lock is around every call.

use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use pyo3::exceptions::PyOSError;
use pyo3::prelude::*;
use serde_json::{json, Map, Value};

/// Bumped whenever this module's Python-facing calls change (error_log.py
/// `ERRLOG_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 2;

const MAX_GROUPS: usize = 500;
const MESSAGE_MAX: usize = 500;
const TRACE_MAX: usize = 6000;

/// An exception raised by one of these is the vendor or the network answering badly.
const VENDOR_MODULES: [&str; 11] = [
    "requests", "urllib3", "yfinance", "curl_cffi", "httpx", "httpcore", "websockets", "websocket",
    "http.client", "ssl", "socket",
];
/// Our own names for the same thing.
const VENDOR_TYPES: [&str; 2] = ["UpstreamRateLimited", "UpstreamUnavailable"];
/// `key=` holds back `api_key=` and `apikey=` too: what is matched is the end of the name.
const SECRET_NAMES: [&str; 3] = ["key=", "token=", "secret="];

// ── text ────────────────────────────────────────────────────────────────────

fn head(s: &str, chars: usize) -> &str {
    s.char_indices().nth(chars).map_or(s, |(i, _)| &s[..i])
}

fn tail(s: &str, chars: usize) -> &str {
    let n = s.chars().count();
    if n <= chars {
        return s;
    }
    s.char_indices().nth(n - chars).map_or(s, |(i, _)| &s[i..])
}

/// `retry in 5s` and `retry in 90s` are one problem.
fn without_numbers(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut in_number = false;
    for c in s.chars() {
        if c.is_ascii_digit() {
            if !in_number {
                out.push('N');
            }
            in_number = true;
        } else {
            out.push(c);
            in_number = false;
        }
    }
    out
}

/// Credentials of a URL, `…key=VALUE` → `…key=***`. Every requests error quotes the
/// whole URL. The value ends where a URL's or a message's part does.
fn redact_text(text: &str) -> String {
    // ASCII lower-casing keeps every byte where it was, so positions carry over.
    let low = text.to_ascii_lowercase();
    let mut out = String::with_capacity(text.len());
    let mut at = 0;
    while at < text.len() {
        let next = SECRET_NAMES
            .iter()
            .filter_map(|n| low[at..].find(n).map(|i| at + i + n.len()))
            .min();
        let Some(value) = next else { break };
        out.push_str(&text[at..value]);
        let end = text[value..]
            .find(|c: char| c.is_whitespace() || matches!(c, '&' | '\'' | '"' | ')'))
            .map_or(text.len(), |i| value + i);
        if end > value {
            out.push_str("***");
        }
        at = end;
    }
    out.push_str(&text[at..]);
    out
}

/// `2026-12-27 13:50:15`, `offset` seconds east of UTC (Howard Hinnant's civil date).
fn local_time(ts: f64, offset: i64) -> String {
    let t = ts.floor() as i64 + offset;
    let (days, s) = (t.div_euclid(86_400), t.rem_euclid(86_400));
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02} {:02}:{:02}:{:02}", s / 3_600, s / 60 % 60, s % 60)
}

// ── what a traceback says ───────────────────────────────────────────────────

/// (path with `/`, function) of a traceback's `  File "…", line N, in f`.
fn frame(line: &str) -> Option<(String, &str)> {
    let rest = line.strip_prefix("  File \"")?;
    let (path, rest) = rest.split_once('"')?;
    Some((path.replace('\\', "/"), rest.rsplit_once(", in ").map_or("?", |(_, f)| f)))
}

fn installed(path: &str) -> bool {
    path.contains("/site-packages/") || path.contains("/.venv/")
}

/// The deepest frame that is our code. A chained traceback ends with the outermost
/// exception, so the last such line is the place that gave up.
fn own_frame(trace: &str, root: &str) -> Option<String> {
    let mut found = None;
    for (path, func) in trace.lines().filter_map(frame) {
        let ours = path.len() > root.len()
            && path.is_char_boundary(root.len())
            && path[..root.len()].eq_ignore_ascii_case(root);
        if ours && !installed(&path) {
            found = Some(format!("{}:{func}", path[root.len()..].trim_start_matches('/')));
        }
    }
    found
}

/// `chain` = (module, type) of the exception and of what it was raised from.
fn is_vendor(chain: &[(String, String)]) -> bool {
    chain.iter().any(|(module, name)| {
        let top = module.split('.').next().unwrap_or("");
        VENDOR_TYPES.contains(&name.as_str())
            || VENDOR_MODULES.contains(&top)
            || VENDOR_MODULES.contains(&module.as_str())
    })
}

// ── writing ─────────────────────────────────────────────────────────────────

struct Group {
    level: String,
    logger: String,
    message: String,
    pending: u64,
    last: f64,
    written: f64,
}

#[pyclass]
pub struct ErrorLog {
    path: PathBuf,
    root: String,
    max_bytes: u64,
    repeat_every: f64,
    groups: HashMap<String, Group>,
}

fn dot_one(path: &Path) -> PathBuf {
    let mut p = path.as_os_str().to_owned();
    p.push(".1");
    p.into()
}

impl ErrorLog {
    fn write(&self, ts: f64, offset: i64, fields: Vec<(&str, Value)>) -> std::io::Result<()> {
        let mut rec = Map::new();
        rec.insert("ts".into(), json!((ts * 1000.0).round() / 1000.0));
        rec.insert("time".into(), json!(local_time(ts, offset)));
        for (k, v) in fields {
            rec.insert(k.into(), v);
        }
        if let Some(dir) = self.path.parent() {
            fs::create_dir_all(dir)?;
        }
        if fs::metadata(&self.path).is_ok_and(|m| m.len() > self.max_bytes) {
            fs::rename(&self.path, dot_one(&self.path))?;
        }
        let mut line = Value::Object(rec).to_string();
        line.push('\n');
        OpenOptions::new().create(true).append(true).open(&self.path)?.write_all(line.as_bytes())
    }

    /// Dated by the last time it happened, not by when the line is written.
    fn write_repeat(&self, group: &str, g: &Group, offset: i64) -> std::io::Result<()> {
        if g.pending == 0 {
            return Ok(());
        }
        self.write(g.last, offset, vec![
            ("event", json!("repeat")), ("level", json!(g.level)), ("logger", json!(g.logger)),
            ("group", json!(group)), ("message", json!(g.message)), ("count", json!(g.pending)),
        ])
    }

    fn flush_due(&mut self, now: f64, offset: i64, all: bool) -> std::io::Result<()> {
        let due: Vec<String> = self
            .groups
            .iter()
            .filter(|(_, g)| g.pending > 0 && (all || now - g.written >= self.repeat_every))
            .map(|(k, _)| k.clone())
            .collect();
        for key in due {
            self.write_repeat(&key, &self.groups[&key], offset)?;
            if let Some(g) = self.groups.get_mut(&key) {
                (g.pending, g.written) = (0, now);
            }
        }
        Ok(())
    }
}

#[pymethods]
impl ErrorLog {
    #[new]
    #[pyo3(signature = (path, root, max_bytes=5 * 1024 * 1024, repeat_every=600.0))]
    fn new(path: PathBuf, root: &str, max_bytes: u64, repeat_every: f64) -> Self {
        let root = root.replace('\\', "/").trim_end_matches('/').to_string() + "/";
        ErrorLog { path, root, max_bytes, repeat_every, groups: HashMap::new() }
    }

    /// One record of `logging`. `chain` is empty without an exception; `trace` may
    /// still be given then (a browser's stack); `group` = the caller's own.
    #[pyo3(signature = (now, offset, level, logger, func, message, chain, trace, group=None))]
    #[allow(clippy::too_many_arguments)]
    fn take(
        &mut self, now: f64, offset: i64, level: &str, logger: &str, func: &str, message: &str,
        chain: Vec<(String, String)>, trace: &str, group: Option<String>,
    ) -> PyResult<()> {
        let message = head(&redact_text(message), MESSAGE_MAX).to_string();
        let error = chain.first().map(|(_, name)| name.clone());
        let place = error.as_ref().and_then(|_| own_frame(trace, &self.root));
        let group = group.filter(|g| !g.is_empty()).unwrap_or_else(|| match (&place, &error) {
            (Some(at), Some(kind)) => format!("{logger} {at} {kind}"),
            _ => format!("{logger} {func} {}", head(&without_numbers(&message), 120)),
        });
        if let Some(g) = self.groups.get_mut(&group) {
            g.pending += 1;
            g.last = now;
            g.level = level.to_string();
            g.message = message;
        } else {
            if self.groups.len() >= MAX_GROUPS {
                let oldest = self.groups.iter().min_by(|a, b| a.1.last.total_cmp(&b.1.last));
                if let Some(key) = oldest.map(|(k, _)| k.clone()) {
                    if let Some(g) = self.groups.remove(&key) {
                        self.write_repeat(&key, &g, offset)?;
                    }
                }
            }
            let mut fields = vec![
                ("event", json!("first")), ("level", json!(level)), ("logger", json!(logger)),
                ("group", json!(group)), ("message", json!(message)), ("count", json!(1)),
            ];
            if let Some(kind) = error {
                fields.push(("error", json!(kind)));
            }
            if is_vendor(&chain) {
                fields.push(("vendor", json!(true)));
            }
            if let Some(at) = place {
                fields.push(("where", json!(at)));
            }
            if !trace.is_empty() {
                fields.push(("trace", json!(tail(&redact_text(trace), TRACE_MAX))));
            }
            self.write(now, offset, fields)?;
            self.groups.insert(group, Group {
                level: level.to_string(), logger: logger.to_string(), message,
                pending: 0, last: now, written: now,
            });
        }
        Ok(self.flush_due(now, offset, false)?)
    }

    /// Everything still counted in memory, for a process that ends.
    fn flush(&mut self, now: f64, offset: i64) -> PyResult<()> {
        Ok(self.flush_due(now, offset, true)?)
    }
}

/// A crash the page sent → (line for the log, group, stack). Cut here: a page can send
/// anything. A boot that stalled is one problem however long it waited; the rest group
/// by their text.
#[pyfunction]
#[pyo3(signature = (kind, message, place=None, name=None, stack=None, view=None, build=None))]
fn page_error(
    kind: &str, message: &str, place: Option<&str>, name: Option<&str>, stack: Option<&str>,
    view: Option<&str>, build: Option<&str>,
) -> (String, String, String) {
    let filled = |s: Option<&str>| s.filter(|s| !s.is_empty()).map(str::to_string);
    // One line: what a page sends must not write lines of its own.
    let flat = |s: &str, n: usize| head(&s.split_whitespace().collect::<Vec<_>>().join(" "), n).to_string();
    let (kind, message) = (flat(kind, 20), flat(message, 400));
    let place = flat(&filled(place).unwrap_or_else(|| "page".into()), 80);
    let mut line = format!("{kind} in {place}: {message}");
    for (k, v) in [("view", filled(view)), ("build", filled(build))] {
        if let Some(v) = v {
            line += &format!(" {k}={}", flat(&v, 60));
        }
    }
    let mut group = format!("web {kind} {place}");
    if kind != "boot" {
        let name = flat(&filled(name).unwrap_or_else(|| "Error".into()), 40);
        group += &format!(": {name} {}", head(&without_numbers(&message), 120));
    }
    (line, group, head(stack.unwrap_or(""), TRACE_MAX).to_string())
}

#[pyfunction]
fn redact(text: &str) -> String {
    redact_text(text)
}

// ── reading ─────────────────────────────────────────────────────────────────

#[derive(Default)]
struct Row {
    group: String,
    count: u64,
    first: String,
    last: String,
    /// `ts` of the first line the file has of this problem.
    seen: f64,
    new: bool,
    level: String,
    message: String,
    trace: String,
    vendor: bool,
}

fn rank(level: &str) -> u8 {
    match level {
        "CRITICAL" => 0,
        "ERROR" => 1,
        "WARNING" => 2,
        _ => 3,
    }
}

/// One row per group: how often since `since`, first / last time, newest message and
/// traceback. `new` = not in the file before `since`. Ours first, the most serious first.
fn summarise(events: &[Value], since: f64, want: &str) -> Vec<Row> {
    let mut rows: Vec<Row> = Vec::new();
    let mut at: HashMap<String, usize> = HashMap::new();
    for e in events {
        let text = |k: &str| e[k].as_str().unwrap_or("");
        let (group, ts) = (text("group"), e["ts"].as_f64().unwrap_or(0.0));
        if group.is_empty() {
            continue;
        }
        let i = *at.entry(group.to_string()).or_insert_with(|| {
            rows.push(Row { group: group.into(), seen: ts, new: ts >= since, ..Row::default() });
            rows.len() - 1
        });
        let r = &mut rows[i];
        // The details stand in the `first` line, which may be older than `since`.
        for (k, to) in [("level", &mut r.level), ("message", &mut r.message), ("trace", &mut r.trace)] {
            if !text(k).is_empty() {
                *to = text(k).into();
            }
        }
        r.vendor |= e["vendor"].as_bool().unwrap_or(false);
        if ts >= since {
            r.count += e["count"].as_u64().unwrap_or(1);
            if r.first.is_empty() {
                r.first = text("time").into();
            }
            r.last = text("time").into();
        }
    }
    let want = want.to_lowercase();
    rows.retain(|r| r.count > 0 && format!("{} {}", r.group, r.message).to_lowercase().contains(&want));
    rows.sort_by(|a, b| (a.vendor, rank(&a.level), b.count).cmp(&(b.vendor, rank(&b.level), a.count)));
    rows
}

/// The traceback without the frames of installed packages: our frames, and what was
/// raised. The file keeps all of it.
fn own_lines(trace: &str) -> Vec<&str> {
    let mut skip = false;
    let mut out = Vec::new();
    for line in trace.trim_end().lines() {
        if let Some((path, _)) = frame(line) {
            skip = installed(&path) || path.to_ascii_lowercase().contains("/lib/")
                || path.ends_with("/request_latency.py");
        } else if !line.starts_with("    ") {
            skip = false;
        }
        if !skip && !line.trim_matches(|c| c == ' ' || c == '^' || c == '~').is_empty() {
            out.push(line);
        }
    }
    out
}

fn render(rows: &[Row], hours: f64, vendor: bool, trace: bool) -> String {
    let (ours, theirs): (Vec<&Row>, Vec<&Row>) = rows.iter().partition(|r| !r.vendor);
    let mut out = vec![format!(
        "Error report - last {hours}h: {} problem(s) of ours, {} from vendors / the network",
        ours.len(), theirs.len()
    )];
    let times: u64 = theirs.iter().map(|r| r.count).sum();
    let hidden = if vendor { 0 } else { theirs.len() };
    for r in ours.into_iter().chain(if vendor { theirs } else { Vec::new() }) {
        out.push(String::new());
        out.push(format!("{:<8} x{:<5} {}{}", r.level, r.count, r.group, if r.new { "   NEW" } else { "" }));
        out.push(format!("         {} -> {}", r.first, r.last));
        out.push(format!("         {}", head(r.message.lines().next().unwrap_or(""), 200)));
        if trace && !r.trace.is_empty() {
            let lines = own_lines(&r.trace);
            out.extend(lines[lines.len().saturating_sub(30)..].iter().map(|l| format!("         | {l}")));
        }
    }
    if hidden > 0 {
        out.push(String::new());
        out.push(format!(
            "Vendors / network: {times} time(s) in {hidden} place(s) - see upstream_report.py, or --vendor"
        ));
    }
    out.join("\n")
}

/// Eight hex digits that stand for a problem wherever its name is too long (FNV-1a).
fn short_id(group: &str) -> String {
    let h = group.bytes().fold(0xcbf2_9ce4_8422_2325_u64, |h, b| (h ^ u64::from(b)).wrapping_mul(0x100_0000_01b3));
    format!("{:08x}", (h ^ (h >> 32)) as u32)
}

/// What a person should be told of: ours, and an ERROR, or a WARNING that came back
/// `warnings_from` times. A route that refused on purpose (an HTTPException: "History
/// still loading", 504) counts as a warning. The one met last for the first time stands first.
fn worth_telling(events: &[Value], since: f64, warnings_from: u64) -> Vec<Row> {
    let mut rows = summarise(events, since, "");
    rows.retain(|r| {
        let broke = rank(&r.level) < 2 && !r.group.ends_with(" HTTPException");
        !r.vendor && (broke || (rank(&r.level) <= 2 && r.count >= warnings_from))
    });
    rows.sort_by(|a, b| b.seen.total_cmp(&a.seen));
    rows
}

/// `worth_telling` as a JSON list: id, group, level, count, first, last, message.
#[pyfunction]
#[pyo3(signature = (path, now, hours=24.0, warnings_from=10))]
fn problems(path: PathBuf, now: f64, hours: f64, warnings_from: u64) -> PyResult<String> {
    let rows = worth_telling(&read_events(path)?, now - hours * 3_600.0, warnings_from);
    let out: Vec<Value> = rows.iter().map(|r| json!({
        "id": short_id(&r.group), "group": r.group, "level": r.level, "count": r.count,
        "first": r.first, "last": r.last,
        "message": head(r.message.lines().next().unwrap_or(""), 200),
    })).collect();
    Ok(Value::from(out).to_string())
}

/// The rotated file, then the live one. A cut line is skipped; a file that is not there
/// yet holds nothing, one that cannot be read is an error.
fn read_events(path: PathBuf) -> PyResult<Vec<Value>> {
    let mut events: Vec<Value> = Vec::new();
    for p in [dot_one(&path), path] {
        match fs::read(&p) {
            Ok(bytes) => events.extend(
                String::from_utf8_lossy(&bytes).lines().filter_map(|l| serde_json::from_str(l).ok()),
            ),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(PyOSError::new_err(format!("{}: {e}", p.display()))),
        }
    }
    Ok(events)
}

/// The report as text.
#[pyfunction]
#[pyo3(signature = (path, now, hours=24.0, find="", vendor=false, trace=false))]
fn report(path: PathBuf, now: f64, hours: f64, find: &str, vendor: bool, trace: bool) -> PyResult<String> {
    Ok(render(&summarise(&read_events(path)?, now - hours * 3_600.0, find), hours, vendor, trace))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_class::<ErrorLog>()?;
    m.add_function(wrap_pyfunction!(page_error, m)?)?;
    m.add_function(wrap_pyfunction!(redact, m)?)?;
    m.add_function(wrap_pyfunction!(problems, m)?)?;
    m.add_function(wrap_pyfunction!(report, m)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    const TB: &str = "Traceback (most recent call last):\n  File \"D:\\app\\Backend\\routers\\stock.py\", line 9, in f\n    g()\n    ^^^\n  File \"C:\\x\\site-packages\\pandas\\io.py\", line 1, in read\n    raise it\nKeyError: 1";

    #[test]
    fn secrets_go_and_the_rest_stays() {
        assert_eq!(redact_text("https://x/?API_KEY=abc&s=1 token=q) ค่า key="), "https://x/?API_KEY=***&s=1 token=***) ค่า key=");
        assert_eq!(redact_text("ไม่มีอะไร"), "ไม่มีอะไร");
    }

    #[test]
    fn the_deepest_own_frame() {
        assert_eq!(own_frame(TB, "d:/app/backend/").as_deref(), Some("routers/stock.py:f"));
        assert_eq!(own_frame(TB, "d:/other/"), None);
        assert_eq!(own_lines(TB), ["Traceback (most recent call last):", "  File \"D:\\app\\Backend\\routers\\stock.py\", line 9, in f", "    g()", "KeyError: 1"]);
    }

    #[test]
    fn text_is_cut_by_character() {
        assert_eq!((head("กขค", 2), tail("กขค", 2), head("a", 5)), ("กข", "ขค", "a"));
        assert_eq!(without_numbers("retry 12 in 5s"), "retry N in Ns");
    }

    #[test]
    fn known_moments() {
        assert_eq!(local_time(1_798_353_715.9, 7 * 3600), "2026-12-27 13:41:55");
        assert_eq!(local_time(951_782_400.0, 0), "2000-02-29 00:00:00");
        assert_eq!(local_time(0.0, -3600), "1969-12-31 23:00:00");
    }

    #[test]
    fn vendor_anywhere_in_the_chain() {
        let c = |m: &str, n: &str| (m.to_string(), n.to_string());
        assert!(is_vendor(&[c("builtins", "RuntimeError"), c("requests.exceptions", "HTTPError")]));
        assert!(is_vendor(&[c("http.client", "RemoteDisconnected")]) && !is_vendor(&[c("http.server", "X")]));
        assert!(!is_vendor(&[]));
    }

    #[test]
    fn told_of_errors_and_of_warnings_that_come_back() {
        let e = |ts: f64, group: &str, level: &str, count: u64, vendor: bool| json!({
            "ts": ts, "time": format!("t{ts}"), "group": group, "level": level, "count": count, "vendor": vendor, "message": "m"});
        let events = [
            e(10.0, "old error", "ERROR", 1, false),        // over before the window
            e(20.0, "slow warning", "WARNING", 1, false),   // known for long, still there
            e(100.0, "one warning", "WARNING", 9, false),
            e(110.0, "crash", "ERROR", 1, false),
            e(120.0, "vendor down", "ERROR", 50, true),
            e(130.0, "slow warning", "WARNING", 10, false),
            e(140.0, "api routers/stock.py:history HTTPException", "ERROR", 9, false),
        ];
        let got = worth_telling(&events, 100.0, 10);
        let seen: Vec<_> = got.iter().map(|r| (r.group.as_str(), r.count, r.last.as_str())).collect();
        assert_eq!(seen, [("crash", 1, "t110"), ("slow warning", 10, "t130")]);
        assert_eq!((short_id("a").len(), short_id("a") == short_id("b")), (8, false));
    }

    #[test]
    fn a_page_error_is_one_line() {
        let (line, group, stack) = page_error("crash", "x is\nnull 12", Some("NEWS"), None, Some("at a\nat b"), Some("news"), Some(""));
        assert_eq!(line, "crash in NEWS: x is null 12 view=news");
        assert_eq!(group, "web crash NEWS: Error x is null N");
        assert_eq!(stack, "at a\nat b");
        assert_eq!(page_error("boot", "late", None, None, None, None, None).1, "web boot page");
    }

    #[test]
    fn counts_orders_and_marks_new() {
        let ev = [
            json!({"ts": 5, "time": "t5", "level": "ERROR", "group": "old", "message": "O", "count": 1}),
            json!({"ts": 10, "time": "t10", "level": "WARNING", "group": "a", "message": "A", "count": 1, "trace": "TB"}),
            json!({"ts": 200, "time": "t200", "level": "WARNING", "group": "a", "message": "A2", "count": 7}),
            json!({"ts": 210, "time": "t210", "level": "ERROR", "group": "b", "message": "B", "count": 1}),
            json!({"ts": 220, "time": "t220", "level": "ERROR", "group": "v", "message": "V", "count": 3, "vendor": true}),
        ];
        let rows = summarise(&ev, 100.0, "");
        let got: Vec<_> = rows.iter().map(|r| (r.group.as_str(), r.count, r.new)).collect();
        assert_eq!(got, [("b", 1, true), ("a", 7, false), ("v", 3, true)]);
        assert_eq!((rows[1].trace.as_str(), rows[1].message.as_str(), rows[1].first.as_str()), ("TB", "A2", "t200"));
        let text = render(&rows, 24.0, false, false);
        assert!(text.starts_with("Error report - last 24h: 2 problem(s) of ours, 1 from vendors"));
        assert!(text.contains("Vendors / network: 3 time(s) in 1 place(s)") && !text.contains("x3 "));
        assert_eq!(summarise(&ev, 100.0, "a2").len(), 1);
    }
}
