//! Quote-stream sessions: one SSE pipe per page, interest changed by diff.
//! Twin of `backend/stream_sessions.py` (read its header for the why).
//!
//! A page keeps one stream tied to a session id it chooses and changes what it
//! watches with `POST /api/stream/interest` — only the difference is acquired /
//! released in the hub. A stream that reconnects within `grace_s` resumes the
//! same session; after that the session is reaped and its symbols released.

use std::collections::{BTreeSet, HashMap};

use indexmap::IndexMap;
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::hub::Refs;

pub fn valid_id(id: &str) -> bool {
    (8..=64).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

/// symbol -> best tier it was given (lists are best-first), in the order the
/// client listed them: that order is the order the hub sees the asks, and an
/// older ask wins a tie for a slot (Python's dict keeps it the same way).
fn tier_map(tiers: &[Vec<String>]) -> IndexMap<String, usize> {
    let mut out = IndexMap::new();
    for (t, group) in tiers.iter().enumerate() {
        for s in group {
            out.entry(s.clone()).or_insert(t);
        }
    }
    out
}

struct Session {
    tiers: IndexMap<String, usize>,
    attached: u32,
    detached_at: Option<f64>,
    pending_snapshot: BTreeSet<String>,
}

pub struct Attached {
    pub resumed: bool,
}

pub type Clock = Arc<dyn Fn() -> f64 + Send + Sync>;

pub struct Registry {
    refs: Arc<dyn Refs>,
    pub grace_s: f64,
    max_sessions: usize,
    clock: Clock,
    sessions: Mutex<HashMap<String, Session>>,
}

impl Registry {
    pub fn new(refs: Arc<dyn Refs>, grace_s: f64, max_sessions: usize, clock: Clock) -> Registry {
        Registry { refs, grace_s, max_sessions, clock, sessions: Mutex::new(HashMap::new()) }
    }

    /// Acquire first, then release: a symbol moving tier never drops to zero
    /// refs in between (which would unsubscribe and resubscribe it).
    fn apply(&self, old: &IndexMap<String, usize>, new: &IndexMap<String, usize>) {
        let mut acq: [Vec<String>; 3] = Default::default();
        let mut rel: [Vec<String>; 3] = Default::default();
        for (s, &t) in new {
            if old.get(s) != Some(&t) {
                acq[t].push(s.clone());
            }
        }
        for (s, &t) in old {
            if new.get(s) != Some(&t) {
                rel[t].push(s.clone());
            }
        }
        for (t, syms) in acq.iter().enumerate() {
            if !syms.is_empty() {
                self.refs.acquire(syms, t);
            }
        }
        for (t, syms) in rel.iter().enumerate() {
            if !syms.is_empty() {
                self.refs.release(syms, t);
            }
        }
    }

    /// A stream connected. An existing session keeps its own interest (the
    /// URL's symbols may be stale); a new one takes `tiers`. None = full.
    pub fn attach(&self, id: &str, tiers: &[Vec<String>]) -> Option<Attached> {
        let mut map = self.sessions.lock().unwrap();
        self.reap_locked(&mut map);
        let resumed = map.contains_key(id);
        if !resumed {
            if map.len() >= self.max_sessions {
                return None;
            }
            let t = tier_map(tiers);
            self.apply(&IndexMap::new(), &t);
            map.insert(
                id.to_string(),
                Session { tiers: t, attached: 0, detached_at: None, pending_snapshot: BTreeSet::new() },
            );
        }
        let s = map.get_mut(id).unwrap();
        s.attached += 1;
        s.detached_at = None;
        s.pending_snapshot = s.tiers.keys().cloned().collect();
        Some(Attached { resumed })
    }

    /// Replace the session's interest by diff. None = unknown session.
    pub fn update(&self, id: &str, tiers: &[Vec<String>]) -> Option<usize> {
        let mut map = self.sessions.lock().unwrap();
        let s = map.get_mut(id)?;
        let new = tier_map(tiers);
        self.apply(&s.tiers, &new);
        for sym in new.keys() {
            if !s.tiers.contains_key(sym) {
                s.pending_snapshot.insert(sym.clone());
            }
        }
        s.pending_snapshot.retain(|x| new.contains_key(x));
        s.tiers = new;
        Some(s.tiers.len())
    }

    pub fn detach(&self, id: &str) {
        let mut map = self.sessions.lock().unwrap();
        if let Some(s) = map.get_mut(id) {
            s.attached = s.attached.saturating_sub(1);
            if s.attached == 0 {
                s.detached_at = Some((self.clock)());
            }
        }
    }

    /// Release a session now (a sessionless stream that ended).
    pub fn drop_session(&self, id: &str) {
        let removed = self.sessions.lock().unwrap().remove(id);
        if let Some(s) = removed {
            self.apply(&s.tiers, &IndexMap::new());
        }
    }

    pub fn take_snapshot_symbols(&self, id: &str) -> Vec<String> {
        let mut map = self.sessions.lock().unwrap();
        match map.get_mut(id) {
            Some(s) if !s.pending_snapshot.is_empty() => std::mem::take(&mut s.pending_snapshot).into_iter().collect(),
            _ => Vec::new(),
        }
    }

    /// The session's symbols, best tier first then by name.
    pub fn symbols(&self, id: &str) -> Vec<String> {
        let map = self.sessions.lock().unwrap();
        let Some(s) = map.get(id) else { return Vec::new() };
        let mut v: Vec<(&usize, &String)> = s.tiers.iter().map(|(k, t)| (t, k)).collect();
        v.sort();
        v.into_iter().map(|(_, k)| k.clone()).collect()
    }

    pub fn reap(&self) -> usize {
        let mut map = self.sessions.lock().unwrap();
        self.reap_locked(&mut map)
    }

    fn reap_locked(&self, map: &mut HashMap<String, Session>) -> usize {
        let now = (self.clock)();
        let dead: Vec<String> = map
            .iter()
            .filter(|(_, s)| s.attached == 0 && s.detached_at.is_some_and(|t| now - t >= self.grace_s))
            .map(|(k, _)| k.clone())
            .collect();
        for k in &dead {
            let s = map.remove(k).unwrap();
            self.apply(&s.tiers, &IndexMap::new());
        }
        dead.len()
    }

    pub fn stats(&self) -> Value {
        let map = self.sessions.lock().unwrap();
        json!({
            "sessions": map.len(),
            "attached": map.values().filter(|s| s.attached > 0).count(),
            "grace_s": self.grace_s,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    #[derive(Default)]
    struct Rec(Mutex<Vec<(char, Vec<String>, usize)>>);
    impl Refs for Rec {
        fn acquire(&self, s: &[String], t: usize) {
            let mut v = s.to_vec();
            v.sort();
            self.0.lock().unwrap().push(('+', v, t));
        }
        fn release(&self, s: &[String], t: usize) {
            let mut v = s.to_vec();
            v.sort();
            self.0.lock().unwrap().push(('-', v, t));
        }
    }

    fn v(xs: &[&str]) -> Vec<String> {
        xs.iter().map(|s| s.to_string()).collect()
    }

    fn reg() -> (Arc<Rec>, Arc<AtomicU64>, Registry) {
        let rec = Arc::new(Rec::default());
        let now = Arc::new(AtomicU64::new(0));
        let n2 = Arc::clone(&now);
        let r = Registry::new(rec.clone(), 30.0, 2, Arc::new(move || n2.load(Ordering::SeqCst) as f64));
        (rec, now, r)
    }

    #[test]
    fn ids() {
        assert!(valid_id("abcdefgh") && valid_id("1e01dc20-fe12-4100-9cc9-15bf6483a25f"));
        assert!(!valid_id("short") && !valid_id("has space1") && !valid_id(&"a".repeat(65)));
    }

    #[test]
    fn attach_update_diff_and_snapshot() {
        let (rec, _, r) = reg();
        let a = r.attach("sess-0001", &[v(&["AAPL"]), v(&["MSFT", "AAPL"]), vec![]]).unwrap();
        assert!(!a.resumed);
        assert_eq!(r.symbols("sess-0001"), v(&["AAPL", "MSFT"]));
        assert_eq!(r.take_snapshot_symbols("sess-0001"), v(&["AAPL", "MSFT"]));
        assert!(r.take_snapshot_symbols("sess-0001").is_empty());
        rec.0.lock().unwrap().clear();
        // AAPL focus -> visible, MSFT dropped, NVDA new
        assert_eq!(r.update("sess-0001", &[vec![], v(&["AAPL", "NVDA"]), vec![]]), Some(2));
        let log = rec.0.lock().unwrap().clone();
        assert_eq!(log, vec![('+', v(&["AAPL", "NVDA"]), 1), ('-', v(&["AAPL"]), 0), ('-', v(&["MSFT"]), 1)]);
        assert_eq!(r.take_snapshot_symbols("sess-0001"), v(&["NVDA"]));
        assert_eq!(r.update("unknown-1", &[]), None);
    }

    #[test]
    fn resume_within_grace_then_reap() {
        let (rec, now, r) = reg();
        r.attach("sess-0001", &[vec![], v(&["X"]), vec![]]).unwrap();
        r.detach("sess-0001");
        now.store(10, Ordering::SeqCst);
        let a = r.attach("sess-0001", &[vec![], v(&["OTHER"]), vec![]]).unwrap();
        assert!(a.resumed);
        assert_eq!(r.symbols("sess-0001"), v(&["X"])); // kept its own interest
        r.detach("sess-0001");
        now.store(39, Ordering::SeqCst);
        assert_eq!(r.reap(), 0);
        now.store(40, Ordering::SeqCst);
        assert_eq!(r.reap(), 1);
        assert_eq!(rec.0.lock().unwrap().last().unwrap(), &('-', v(&["X"]), 1));
    }

    #[test]
    fn full_registry_and_drop() {
        let (rec, _, r) = reg();
        r.attach("sess-0001", &[]).unwrap();
        r.attach("sess-0002", &[vec![], v(&["Y"]), vec![]]).unwrap();
        assert!(r.attach("sess-0003", &[]).is_none());
        r.drop_session("sess-0002");
        assert_eq!(rec.0.lock().unwrap().last().unwrap(), &('-', v(&["Y"]), 1));
        assert_eq!(r.stats()["sessions"], 1);
    }
}
