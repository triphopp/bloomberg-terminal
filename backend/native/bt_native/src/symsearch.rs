//! Symbol search kernel for `backend/symbol_search.py`: which instruments a
//! typed text names, best first. Mirrors the Python twin `_TwinIndex` (held
//! equal by tests/test_symbol_search.py).
//!
//! Structure: two sorted arrays searched by binary search — every ticker
//! without its exchange suffix (`PTT.BK` → `PTT`), and every distinct word of
//! the names with the rows that use it. Strings lie end to end in one buffer
//! with u32 offsets, so a probe is one slice compare and no pointer is followed.
//! Measured against an FST on the same 36,160 listings (2026-12-16): no faster
//! at this size and no smaller once values are attached; ranking is the cost.
//!
//! Match classes, per row the lowest that applies:
//!   0 ticker equal · 1 ticker starts with the text · 2 every typed word starts
//!   a word of the name · 3 one typo from a ticker / name word · 4 one typo from
//!   the start of one. 3 and 4 are tried only when 0–2 found nothing.
//!
//! Order: equal tickers first (home market, then not `low`), then the rest with
//! `low` rows last, then class, then size. `low` = secondary lines (a Thai NVDR
//! or depositary receipt), decided by the caller.
//!
//! Text is compared as bytes exactly as given: the caller upper-cases, folds
//! accents and splits words, so no Unicode rule exists twice.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Bumped whenever this module's Python-facing calls change. Python
/// (symbol_search.py `SYMSEARCH_KERNEL_VERSION`) ignores a build whose version
/// does not match its own.
pub const KERNEL_VERSION: u32 = 1;

const EXACT: u8 = 0;
const TICKER: u8 = 1;
const NAME: u8 = 2;
const TYPO: u8 = 3;
const TYPO_START: u8 = 4;

/// A shorter text is one typo away from a large part of the market.
const TYPO_MIN_LEN: usize = 4;

/// Strings end to end in one buffer.
struct Strs {
    buf: Vec<u8>,
    off: Vec<u32>,
}

impl Strs {
    fn new<'a>(items: impl Iterator<Item = &'a [u8]>) -> Self {
        let mut s = Strs { buf: Vec::new(), off: vec![0] };
        for it in items {
            s.buf.extend_from_slice(it);
            s.off.push(s.buf.len() as u32);
        }
        s
    }

    fn len(&self) -> usize {
        self.off.len() - 1
    }

    fn get(&self, i: usize) -> &[u8] {
        &self.buf[self.off[i] as usize..self.off[i + 1] as usize]
    }

    /// First index in [lo, len) where `before` stops holding (sorted input).
    fn partition(&self, mut lo: usize, before: impl Fn(&[u8]) -> bool) -> usize {
        let mut hi = self.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if before(self.get(mid)) {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        lo
    }

    /// [lo, hi) of the strings that start with `q`.
    fn prefix_range(&self, q: &[u8]) -> (usize, usize) {
        let lo = self.partition(0, |s| s < q);
        (lo, self.partition(lo, |s| s.starts_with(q)))
    }
}

/// True when one insertion, deletion, substitution or swap of neighbours turns
/// `a` into `b` (or they are equal).
fn one_edit(a: &[u8], b: &[u8]) -> bool {
    if a.len().abs_diff(b.len()) > 1 {
        return false;
    }
    let same = a.iter().zip(b).take_while(|(x, y)| x == y).count();
    let (x, y) = (&a[same..], &b[same..]);
    if x.is_empty() || y.is_empty() {
        return true; // equal, or one extra byte at the end
    }
    x[1..] == y[1..]
        || x[1..] == *y
        || *x == y[1..]
        || (x.len() > 1 && y.len() > 1 && x[0] == y[1] && x[1] == y[0] && x[2..] == y[2..])
}

/// TYPO when the whole word is one edit away, TYPO_START when its beginning is.
fn typo_class(q: &[u8], w: &[u8]) -> Option<u8> {
    if one_edit(q, w) {
        return Some(TYPO);
    }
    let n = q.len();
    (n - 1..=n + 1).any(|k| k < w.len() && one_edit(q, &w[..k])).then_some(TYPO_START)
}

struct Core {
    /// Tickers in byte order (repeats kept) and the row of each.
    keys: Strs,
    key_row: Vec<u32>,
    /// Distinct name words in byte order; rows of word i = post[post_off[i]..post_off[i + 1]].
    words: Strs,
    post_off: Vec<u32>,
    post: Vec<u32>,
    /// Full symbols by row.
    symbols: Strs,
    /// Place of each row by size (largest = 0), then ticker length, ticker, symbol.
    rank: Vec<u32>,
    low: Vec<bool>,
    home: Vec<bool>,
    market: Vec<u8>,
}

impl Core {
    fn build(
        keys: &[String],
        symbols: &[String],
        names: &[String],
        caps: &[f64],
        low: Vec<bool>,
        home: Vec<bool>,
        market: Vec<u8>,
    ) -> Self {
        let n = keys.len();
        let mut by_key: Vec<u32> = (0..n as u32).collect();
        by_key.sort_unstable_by(|&a, &b| {
            let (a, b) = (a as usize, b as usize);
            (keys[a].as_bytes(), symbols[a].as_bytes()).cmp(&(keys[b].as_bytes(), symbols[b].as_bytes()))
        });

        let size = |i: usize| if caps[i].is_finite() && caps[i] > 0.0 { caps[i] } else { 0.0 };
        let mut by_size: Vec<u32> = (0..n as u32).collect();
        by_size.sort_unstable_by(|&a, &b| {
            let (a, b) = (a as usize, b as usize);
            size(b)
                .total_cmp(&size(a))
                .then_with(|| keys[a].len().cmp(&keys[b].len()))
                .then_with(|| keys[a].as_bytes().cmp(keys[b].as_bytes()))
                .then_with(|| symbols[a].as_bytes().cmp(symbols[b].as_bytes()))
        });
        let mut rank = vec![0u32; n];
        for (place, &row) in by_size.iter().enumerate() {
            rank[row as usize] = place as u32;
        }

        let mut uses: Vec<(&[u8], u32)> = Vec::new();
        for (row, name) in names.iter().enumerate() {
            uses.extend(name.split(' ').filter(|w| !w.is_empty()).map(|w| (w.as_bytes(), row as u32)));
        }
        uses.sort_unstable();
        uses.dedup();
        let mut distinct: Vec<&[u8]> = Vec::new();
        let mut post_off = Vec::new();
        for (i, (w, _)) in uses.iter().enumerate() {
            if distinct.last() != Some(w) {
                distinct.push(w);
                post_off.push(i as u32);
            }
        }
        post_off.push(uses.len() as u32);

        Core {
            keys: Strs::new(by_key.iter().map(|&r| keys[r as usize].as_bytes())),
            key_row: by_key,
            words: Strs::new(distinct.into_iter()),
            post_off,
            post: uses.iter().map(|u| u.1).collect(),
            symbols: Strs::new(symbols.iter().map(|s| s.as_bytes())),
            rank,
            low,
            home,
            market,
        }
    }

    fn rows_of_words(&self, lo: usize, hi: usize) -> &[u32] {
        &self.post[self.post_off[lo] as usize..self.post_off[hi] as usize]
    }

    /// Rows whose name has, for every typed word, a word starting with it.
    fn by_name(&self, words: &[String]) -> Vec<u32> {
        let mut hit: Option<Vec<u32>> = None;
        for w in words {
            let (lo, hi) = self.words.prefix_range(w.as_bytes());
            let mut rows = self.rows_of_words(lo, hi).to_vec();
            rows.sort_unstable();
            rows.dedup();
            if let Some(prev) = &hit {
                rows.retain(|r| prev.binary_search(r).is_ok());
            }
            if rows.is_empty() {
                return rows;
            }
            hit = Some(rows);
        }
        hit.unwrap_or_default()
    }

    fn by_typo(&self, q: &[u8], out: &mut Vec<(u32, u8)>) {
        for i in 0..self.keys.len() {
            if let Some(c) = typo_class(q, self.keys.get(i)) {
                out.push((self.key_row[i], c));
            }
        }
        for i in 0..self.words.len() {
            if let Some(c) = typo_class(q, self.words.get(i)) {
                out.extend(self.rows_of_words(i, i + 1).iter().map(|&r| (r, c)));
            }
        }
    }

    fn order(&self, row: u32, class: u8) -> (u8, bool, bool, u8, u32) {
        let r = row as usize;
        if class == EXACT {
            (0, !self.home[r], self.low[r], 0, self.rank[r])
        } else {
            (1 + self.low[r] as u8, false, false, class, self.rank[r])
        }
    }

    fn search(&self, q: &str, words: &[String], limit: usize, market: Option<u8>) -> Vec<(u32, u8)> {
        if q.is_empty() || limit == 0 {
            return Vec::new();
        }
        let wanted = |row: u32| market.is_none_or(|m| self.market[row as usize] == m);
        let mut found: Vec<(u32, u8)> = Vec::new();

        if let Some(dot) = q.rfind('.') {
            // A suffix was typed: the ticker is whole, the symbol may not be yet.
            let key = q[..dot].as_bytes();
            let (lo, hi) = self.keys.prefix_range(key);
            for i in lo..hi {
                let row = self.key_row[i];
                let sym = self.symbols.get(row as usize);
                if self.keys.get(i) == key && sym.starts_with(q.as_bytes()) && wanted(row) {
                    found.push((row, if sym == q.as_bytes() { EXACT } else { TICKER }));
                }
            }
        } else {
            let (lo, hi) = self.keys.prefix_range(q.as_bytes());
            for i in lo..hi {
                let row = self.key_row[i];
                if wanted(row) {
                    found.push((row, if self.keys.get(i).len() == q.len() { EXACT } else { TICKER }));
                }
            }
        }

        // A name match sorts after every ticker match that is not `low`, so with
        // enough of those the names cannot change the answer.
        let ahead = found.iter().filter(|&&(r, c)| c == EXACT || !self.low[r as usize]).count();
        if ahead < limit {
            found.extend(self.by_name(words).into_iter().filter(|&r| wanted(r)).map(|r| (r, NAME)));
        }
        if found.is_empty() && words.len() == 1 && words[0].len() >= TYPO_MIN_LEN {
            self.by_typo(words[0].as_bytes(), &mut found);
            found.retain(|&(r, _)| wanted(r));
        }

        found.sort_unstable();
        found.dedup_by_key(|f| f.0); // the lowest class of each row stays
        if found.len() > limit {
            found.select_nth_unstable_by_key(limit, |&(r, c)| self.order(r, c));
            found.truncate(limit);
        }
        found.sort_unstable_by_key(|&(r, c)| self.order(r, c));
        found
    }
}

/// The index over one listing. Every argument has one entry per row:
/// `keys` ticker without suffix, `symbols` full symbol (unique), `names` the
/// name's words joined by a space, `caps` company size in one currency (0 =
/// unknown), `low` secondary line, `home` wins an equal ticker, `market` code.
#[pyclass(frozen)]
struct SymbolIndex {
    core: Core,
}

#[pymethods]
impl SymbolIndex {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        py: Python<'_>,
        keys: Vec<String>,
        symbols: Vec<String>,
        names: Vec<String>,
        caps: Vec<f64>,
        low: Vec<bool>,
        home: Vec<bool>,
        market: Vec<u8>,
    ) -> PyResult<Self> {
        let n = keys.len();
        if [symbols.len(), names.len(), caps.len(), low.len(), home.len(), market.len()].iter().any(|&m| m != n) {
            return Err(PyValueError::new_err("every column must have the same length"));
        }
        let bytes = |v: &[String]| v.iter().map(|s| s.len()).sum::<usize>();
        if n >= u32::MAX as usize || bytes(&names).max(bytes(&symbols)) >= u32::MAX as usize {
            return Err(PyValueError::new_err("listing too large for 32-bit offsets"));
        }
        let core = py.allow_threads(|| Core::build(&keys, &symbols, &names, &caps, low, home, market));
        Ok(SymbolIndex { core })
    }

    /// Up to `limit` (row, class), best first. `q` and `words` are normalised
    /// by the caller the way the columns were.
    #[pyo3(signature = (q, words, limit, market = None))]
    fn search(&self, py: Python<'_>, q: String, words: Vec<String>, limit: usize, market: Option<u8>) -> Vec<(u32, u8)> {
        py.allow_threads(|| self.core.search(&q, &words, limit, market))
    }

    fn __len__(&self) -> usize {
        self.core.key_row.len()
    }
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_class::<SymbolIndex>()?;
    Ok(())
}
