//! Where one company stands among others (`backend/peers.py`: EQUITY ANALYSIS → COMPARE, 2026-12-29).
//!
//! `standing`: a table of companies (rows) × measures (columns), NaN = no figure. Per measure:
//!   how many companies have it, the middle and the two quarter marks (linear between the two
//!   nearest values, as numpy's percentile), and for the row asked about the share of the OTHER
//!   companies that are lower (a tie counts half) and its place counted from the highest.
//!   Whether high is good is the caller's to say.
//! `percent`: part ÷ whole × 100, NaN unless the whole is above zero.
//! `nearest`: the k rows closest in size to row i, by ratio (twice as large = half as large).
//! `alike`: which companies do the same business, read from what each says it does (TF-IDF over
//!   words and pairs of words, cosine), with a little for the same industry label and less the
//!   further apart in size. Comes with the words they share: the reason a person can check.
//!   Measured 2026-12-29 by the share of known rivals among the first 12: 106 of 141 for 35 US
//!   companies (the industry label by size alone 70%, the words alone 60%), 26 of 31 for 13 Thai.
//!   How common a word is, is counted in the pool given: counting it over 3,600 companies found no more.
//! `ratings`: 0-100 per factor and overall. A company's place in every measure of a factor,
//!   averaged, then placed again among the group; the overall is the same over the factors, equal
//!   weights. An infinity is a real place (the caller's "worst": a loss has no P/E), NaN is none.
//!
//! No Python twin: fixed answers here and in `backend/tests/test_peers.py`.

use std::collections::HashMap;

use numpy::{IntoPyArray, PyArray1, PyArray2, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

/// Bumped whenever this module's Python-facing calls change (peers.py `PEERS_KERNEL_VERSION`).
pub const KERNEL_VERSION: u32 = 2;

#[derive(Debug, Clone, PartialEq)]
pub struct Stand {
    pub n: u32,
    pub low: f64,
    pub middle: f64,
    pub high: f64,
    /// Percent of the other companies below the row; NaN without a figure or another company.
    pub below: f64,
    /// 1 = the highest; 0 = no figure.
    pub place: u32,
}

fn quantile(sorted: &[f64], q: f64) -> f64 {
    if sorted.is_empty() {
        return f64::NAN;
    }
    let at = q * (sorted.len() - 1) as f64;
    let i = at.floor() as usize;
    let next = sorted[(i + 1).min(sorted.len() - 1)];
    sorted[i] + (next - sorted[i]) * (at - i as f64)
}

pub fn stand(column: impl Iterator<Item = f64>, own: f64) -> Stand {
    let mut have: Vec<f64> = column.filter(|x| x.is_finite()).collect();
    have.sort_by(f64::total_cmp);
    let (mut below, mut place) = (f64::NAN, 0);
    if own.is_finite() {
        let lower = have.iter().filter(|&&x| x < own).count();
        let higher = have.iter().filter(|&&x| x > own).count();
        let others = have.len().saturating_sub(1);
        place = higher as u32 + 1;
        if others > 0 {
            let ties = others - lower - higher;
            below = 100.0 * (lower as f64 + ties as f64 / 2.0) / others as f64;
        }
    }
    Stand {
        n: have.len() as u32,
        low: quantile(&have, 0.25),
        middle: quantile(&have, 0.5),
        high: quantile(&have, 0.75),
        below,
        place,
    }
}

pub fn percent_core(part: &[f64], whole: &[f64]) -> Vec<f64> {
    part.iter().zip(whole).map(|(p, w)| if *w > 0.0 { 100.0 * p / w } else { f64::NAN }).collect()
}

pub fn nearest_core(size: &[f64], i: usize, k: usize) -> Vec<usize> {
    let usable = |x: f64| x.is_finite() && x > 0.0;
    if !size.get(i).is_some_and(|&x| usable(x)) {
        return Vec::new();
    }
    let mut far: Vec<(f64, usize)> = size
        .iter()
        .enumerate()
        .filter(|&(j, &x)| j != i && usable(x))
        .map(|(j, &x)| ((x / size[i]).ln().abs(), j))
        .collect();
    far.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
    far.into_iter().take(k).map(|(_, j)| j).collect()
}

// ── The same business ────────────────────────────────────────────────────────

/// Words that say nothing about what a company does, stemmed.
const EMPTY: &[&str] = &[
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "in", "into", "is", "it", "its", "of", "on", "or",
    "that", "the", "their", "this", "to", "through", "under", "with", "was", "were", "which", "who", "also", "other",
    "we", "our", "you", "your", "be", "can", "has", "have", "not", "than", "both", "over", "well", "such", "where",
    "within", "acros", "across", "between", "among", "during", "while", "these", "those", "they", "them", "more",
    "company", "corporation", "inc", "incorporat", "incorporated", "ltd", "limit", "limited", "plc", "hold",
    "holding", "group", "together", "subsidiary", "operate", "operat", "offer", "provide", "provid", "engage",
    "engag", "headquarter", "found", "formerly", "known", "name", "change", "chang", "base", "segment", "various",
    "include", "includ", "product", "service", "servic", "solution", "worldwide", "internationally", "international",
    "global", "unit", "united", "state", "america", "north", "europe", "asia", "canada", "kingdom", "pacific",
    "latin", "africa", "middle", "east", "china", "japan", "india", "germany", "busines", "business", "thailand", "com", "what",
    "million", "billion", "approximately", "highly", "type", "lead", "leading", "develop", "sell", "market",
];
/// Where a description turns from what the company does to where and when it began.
const TAIL: &[&str] = &[
    " was founded", " was incorporated", " was based", " was headquartered", " is based", " is headquartered",
    " formerly known", " was formerly", " was established",
];
/// Added when both carry the same industry label.
const LABEL: f64 = 0.06;
/// Ten times apart in size keeps 78%, a hundred times 37%.
const SIZE_SPREAD: f64 = 2.0;
/// Least likeness of the words: of the same industry, and of another.
const LEAST_SAME: f64 = 0.03;
const LEAST_OTHER: f64 = 0.08;
/// Of another industry but the same sector, and of another sector altogether: it must also come this
/// near to the likest of all. Where real rivals share half of their words, a tenth is chance (a bank
/// and a chain of shops that both take payments; cafes and a steel mill that both "distribute").
const OF_THE_LIKEST: f64 = 0.4;
const OF_THE_LIKEST_ELSEWHERE: f64 = 0.6;

/// `kin`: what the labels say of a row and the company asked about.
pub const SAME_SECTOR: u8 = 1;
pub const SAME_INDUSTRY: u8 = 2;

fn stem(w: &str) -> String {
    if !w.ends_with("ss") {
        for (end, with) in [("ies", "y"), ("ing", ""), ("ed", ""), ("es", "e"), ("s", "")] {
            if w.ends_with(end) && w.len() - end.len() >= 4 {
                return format!("{}{with}", &w[..w.len() - end.len()]);
            }
        }
    }
    w.to_string()
}

/// (stem, the word as written) in order, the empty ones and the company's own name left out.
fn read_words(text: &str, name: &str) -> Vec<(String, String)> {
    let split = |t: &str| -> Vec<String> {
        t.split(|c: char| !(c.is_ascii_lowercase() || c == '-'))
            .map(|w| w.trim_matches('-').to_string())
            .filter(|w| w.len() > 2)
            .collect()
    };
    let lower = text.to_lowercase();
    let end = TAIL.iter().filter_map(|t| lower.find(t)).min().unwrap_or(lower.len());
    let own: Vec<String> = split(&name.to_lowercase()).iter().map(|w| stem(w)).collect();
    split(&lower[..end])
        .into_iter()
        .map(|w| (stem(&w), w))
        .filter(|(s, w)| !EMPTY.contains(&s.as_str()) && !EMPTY.contains(&w.as_str()) && !own.contains(s))
        .collect()
}

#[derive(Debug, Clone, PartialEq)]
pub struct Like {
    pub row: usize,
    /// Cosine of the two descriptions, 0-1.
    pub words: f64,
    /// What they share, the most telling first.
    pub shared: Vec<String>,
}

/// The rows that do the same business as row `i`, the likest first, at most `most`.
pub fn alike_core(texts: &[String], names: &[String], size: &[f64], kin: &[u8], i: usize, most: usize) -> Vec<Like> {
    let read: Vec<Vec<(String, String)>> = texts.iter().zip(names).map(|(t, n)| read_words(t, n)).collect();
    let mut ids: HashMap<String, usize> = HashMap::new();
    let mut held: Vec<u32> = Vec::new(); // in how many descriptions a term is
    let mut docs: Vec<HashMap<usize, f64>> = Vec::with_capacity(read.len());
    for words in &read {
        let mut doc: HashMap<usize, f64> = HashMap::new();
        let pairs = words.windows(2).map(|p| format!("{} {}", p[0].0, p[1].0));
        for term in words.iter().map(|w| w.0.clone()).chain(pairs) {
            let next = ids.len();
            let id = *ids.entry(term).or_insert(next);
            if id == held.len() {
                held.push(0);
            }
            *doc.entry(id).or_insert(0.0) += 1.0;
        }
        for &id in doc.keys() {
            held[id] += 1;
        }
        docs.push(doc);
    }
    let n = docs.iter().filter(|d| !d.is_empty()).count() as f64;
    // A word only one company uses ties it to nobody.
    let rare = |id: usize| if held[id] >= 2 { (n / held[id] as f64).ln() } else { 0.0 };
    for doc in &mut docs {
        for (id, count) in doc.iter_mut() {
            *count = (1.0 + count.ln()) * rare(*id);
        }
        // Summed in the order of the terms: a hash map's own order would move the last bits.
        let mut parts: Vec<(usize, f64)> = doc.iter().map(|(&id, &x)| (id, x * x)).collect();
        parts.sort_by_key(|p| p.0);
        let long = parts.iter().map(|p| p.1).sum::<f64>().sqrt();
        if long > 0.0 {
            doc.values_mut().for_each(|x| *x /= long);
        }
    }
    let Some(own) = docs.get(i).filter(|d| !d.is_empty()) else { return Vec::new() };
    // The terms as the company itself writes them.
    let mut written: HashMap<usize, String> = HashMap::new();
    for w in &read[i] {
        written.entry(ids[&w.0]).or_insert_with(|| w.1.clone());
    }
    for p in read[i].windows(2) {
        written.entry(ids[&format!("{} {}", p[0].0, p[1].0)]).or_insert_with(|| format!("{} {}", p[0].1, p[1].1));
    }

    let mut found: Vec<(f64, Like)> = Vec::new();
    for (row, doc) in docs.iter().enumerate() {
        if row == i {
            continue;
        }
        let mut parts: Vec<(usize, f64)> =
            own.iter().filter_map(|(id, x)| doc.get(id).map(|y| (*id, x * y))).filter(|p| p.1 > 0.0).collect();
        parts.sort_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(&b.0)));
        let words: f64 = parts.iter().map(|p| p.1).sum();
        if words < if kin[row] == SAME_INDUSTRY { LEAST_SAME } else { LEAST_OTHER } {
            continue;
        }
        let apart = (size[row] / size[i]).log10();
        let near = if apart.is_finite() { (-(apart / SIZE_SPREAD).powi(2)).exp() } else { 0.0 };
        let mut shared: Vec<String> = Vec::new();
        for (id, _) in &parts {
            let term = &written[id];
            // "security" adds nothing beside "network security", nor the other way round.
            if !shared.iter().any(|s| term.split(' ').any(|t| s.split(' ').any(|u| stem(t) == stem(u)))) {
                shared.push(term.clone());
            }
            if shared.len() == 4 {
                break;
            }
        }
        found.push(((words + if kin[row] == SAME_INDUSTRY { LABEL } else { 0.0 }) * near, Like { row, words, shared }));
    }
    let likest = found.iter().map(|f| f.1.words).fold(0.0, f64::max);
    found.retain(|(_, l)| match kin[l.row] {
        SAME_INDUSTRY => true,
        SAME_SECTOR => l.words >= OF_THE_LIKEST * likest,
        _ => l.words >= OF_THE_LIKEST_ELSEWHERE * likest,
    });
    found.sort_by(|a, b| b.0.total_cmp(&a.0).then(a.1.row.cmp(&b.1.row)));
    found.into_iter().take(most).map(|(_, l)| l).collect()
}

// ── Ratings ──────────────────────────────────────────────────────────────────

/// Percent of the others that are worse, per row (a tie counts half); NaN where there is no figure
/// or fewer than `enough` have one.
fn places(column: &[f64], high_is_good: bool, enough: usize) -> Vec<f64> {
    let mut have: Vec<f64> = column.iter().copied().filter(|x| !x.is_nan()).collect();
    if have.len() < enough.max(2) {
        return vec![f64::NAN; column.len()];
    }
    have.sort_by(f64::total_cmp);
    let others = (have.len() - 1) as f64;
    column
        .iter()
        .map(|&x| {
            if x.is_nan() {
                return f64::NAN;
            }
            let lower = have.partition_point(|&h| h < x) as f64;
            let up_to = have.partition_point(|&h| h <= x) as f64;
            let below = 100.0 * (lower + (up_to - lower - 1.0) / 2.0) / others;
            if high_is_good { below } else { 100.0 - below }
        })
        .collect()
}

/// The mean of the columns a row has, NaN when it has fewer than half of those in use.
fn mean_of(columns: &[&Vec<f64>], row: usize) -> f64 {
    let used: Vec<&&Vec<f64>> = columns.iter().filter(|c| c.iter().any(|x| !x.is_nan())).collect();
    let have: Vec<f64> = used.iter().map(|c| c[row]).filter(|x| !x.is_nan()).collect();
    if have.is_empty() || have.len() * 2 < used.len() {
        return f64::NAN;
    }
    have.iter().sum::<f64>() / have.len() as f64
}

/// Rows × (1 + factors): overall first. `better` per column: 1 high, -1 low, 0 = not rated;
/// `factor`: 0.. or -1.
pub fn ratings_core(v: &[f64], cols: usize, better: &[i32], factor: &[i32], enough: usize) -> Vec<Vec<f64>> {
    let rows = if cols == 0 { 0 } else { v.len() / cols };
    let factors = factor.iter().copied().max().unwrap_or(-1) + 1;
    let placed: Vec<Vec<f64>> = (0..cols)
        .map(|c| {
            if better[c] == 0 || factor[c] < 0 {
                return vec![f64::NAN; rows];
            }
            let column: Vec<f64> = (0..rows).map(|r| v[r * cols + c]).collect();
            places(&column, better[c] > 0, enough)
        })
        .collect();
    let by_factor: Vec<Vec<f64>> = (0..factors)
        .map(|f| {
            let own: Vec<&Vec<f64>> = (0..cols).filter(|&c| factor[c] == f).map(|c| &placed[c]).collect();
            places(&(0..rows).map(|r| mean_of(&own, r)).collect::<Vec<_>>(), true, enough)
        })
        .collect();
    let all: Vec<&Vec<f64>> = by_factor.iter().collect();
    let overall = places(&(0..rows).map(|r| mean_of(&all, r)).collect::<Vec<_>>(), true, enough);
    (0..rows).map(|r| std::iter::once(overall[r]).chain(by_factor.iter().map(|f| f[r])).collect()).collect()
}

#[pyfunction]
fn alike(
    py: Python<'_>,
    texts: Vec<String>,
    names: Vec<String>,
    size: PyReadonlyArray1<'_, f64>,
    kin: Vec<u8>,
    i: usize,
    most: usize,
) -> PyResult<Vec<(usize, f64, Vec<String>)>> {
    let size = size.as_slice()?.to_vec();
    let n = texts.len();
    if names.len() != n || size.len() != n || kin.len() != n || i >= n {
        return Err(PyValueError::new_err("texts, names, size and kin differ in length, or i is outside"));
    }
    let found = py.allow_threads(|| alike_core(&texts, &names, &size, &kin, i, most));
    Ok(found.into_iter().map(|l| (l.row, l.words, l.shared)).collect())
}

#[pyfunction]
fn ratings<'py>(
    py: Python<'py>,
    values: PyReadonlyArray2<'py, f64>,
    better: Vec<i32>,
    factor: Vec<i32>,
    enough: usize,
) -> PyResult<Bound<'py, PyArray2<f64>>> {
    let cols = values.shape()[1];
    if !values.is_c_contiguous() {
        return Err(PyValueError::new_err("values must be C-ordered"));
    }
    if better.len() != cols || factor.len() != cols {
        return Err(PyValueError::new_err("better and factor need one entry a column"));
    }
    Ok(PyArray2::from_vec2(py, &ratings_core(values.as_slice()?, cols, &better, &factor, enough))?)
}

#[pyfunction]
fn standing<'py>(py: Python<'py>, values: PyReadonlyArray2<'py, f64>, row: usize) -> PyResult<Bound<'py, PyDict>> {
    let (rows, cols) = (values.shape()[0], values.shape()[1]);
    if row >= rows {
        return Err(PyValueError::new_err("row is outside the table"));
    }
    if !values.is_c_contiguous() {
        return Err(PyValueError::new_err("values must be C-ordered"));
    }
    let v = values.as_slice()?;
    let all: Vec<Stand> =
        (0..cols).map(|c| stand((0..rows).map(|r| v[r * cols + c]), v[row * cols + c])).collect();
    let out = PyDict::new(py);
    out.set_item("n", all.iter().map(|s| s.n).collect::<Vec<_>>().into_pyarray(py))?;
    out.set_item("low", all.iter().map(|s| s.low).collect::<Vec<_>>().into_pyarray(py))?;
    out.set_item("middle", all.iter().map(|s| s.middle).collect::<Vec<_>>().into_pyarray(py))?;
    out.set_item("high", all.iter().map(|s| s.high).collect::<Vec<_>>().into_pyarray(py))?;
    out.set_item("below", all.iter().map(|s| s.below).collect::<Vec<_>>().into_pyarray(py))?;
    out.set_item("place", all.iter().map(|s| s.place).collect::<Vec<_>>().into_pyarray(py))?;
    Ok(out)
}

#[pyfunction]
fn percent<'py>(
    py: Python<'py>,
    part: PyReadonlyArray1<'py, f64>,
    whole: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let (p, w) = (part.as_slice()?, whole.as_slice()?);
    if p.len() != w.len() {
        return Err(PyValueError::new_err("part and whole differ in length"));
    }
    Ok(percent_core(p, w).into_pyarray(py))
}

#[pyfunction]
fn nearest(size: PyReadonlyArray1<'_, f64>, i: usize, k: usize) -> PyResult<Vec<usize>> {
    Ok(nearest_core(size.as_slice()?, i, k))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("KERNEL_VERSION", KERNEL_VERSION)?;
    m.add_function(wrap_pyfunction!(standing, m)?)?;
    m.add_function(wrap_pyfunction!(percent, m)?)?;
    m.add_function(wrap_pyfunction!(nearest, m)?)?;
    m.add_function(wrap_pyfunction!(alike, m)?)?;
    m.add_function(wrap_pyfunction!(ratings, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONE: f64 = f64::NAN;

    #[test]
    fn middle_quarters_and_place() {
        // 10 20 30 40 50: quarter marks 20 and 40; 40 has three of the other four below it.
        let s = stand([50.0, 10.0, NONE, 40.0, 20.0, 30.0].into_iter(), 40.0);
        assert_eq!(s, Stand { n: 5, low: 20.0, middle: 30.0, high: 40.0, below: 75.0, place: 2 });
        // An even count: the middle lies between two values.
        let s = stand([1.0, 2.0, 3.0, 4.0].into_iter(), 1.0);
        assert_eq!((s.low, s.middle, s.high, s.below, s.place), (1.75, 2.5, 3.25, 0.0, 4));
    }

    #[test]
    fn ties_count_half_and_share_a_place() {
        let s = stand([5.0, 5.0, 5.0, 1.0, 9.0].into_iter(), 5.0);
        assert_eq!((s.below, s.place), (50.0, 2));
    }

    #[test]
    fn no_figure_no_place() {
        let s = stand([1.0, 2.0].into_iter(), NONE);
        assert!(s.below.is_nan() && s.place == 0 && s.n == 2);
        let alone = stand([7.0].into_iter(), 7.0);
        assert!(alone.below.is_nan() && alone.place == 1 && alone.middle == 7.0);
        assert!(stand([NONE].into_iter(), NONE).middle.is_nan());
    }

    #[test]
    fn a_percent_needs_something_to_be_a_part_of() {
        let p = percent_core(&[25.0, -10.0, 5.0], &[100.0, 50.0, 0.0]);
        assert_eq!(&p[..2], &[25.0, -20.0]);
        assert!(p[2].is_nan());
    }

    #[test]
    fn nearest_is_by_ratio() {
        // 100 against 50 (half), 190 (1.9×), 1000, no size: 190 is nearer than 50.
        assert_eq!(nearest_core(&[100.0, 50.0, 190.0, 1000.0, NONE], 0, 2), vec![2, 1]);
        assert!(nearest_core(&[NONE, 1.0], 0, 3).is_empty());
    }

    fn owned(x: &[&str]) -> Vec<String> {
        x.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn the_same_business_is_found_by_its_words() {
        let texts = owned(&[
            "Acme sells firewalls and network security to banks. It was founded in 1990 in Oslo with trucks.",
            "Bolt makes firewalls, network security and cloud software.",
            "Corn grows wheat and lends money to banks.",
            "Dray moves freight by trucks. It was founded in Oslo.",
            "",
        ]);
        let names = owned(&["Acme", "Bolt", "Corn", "Dray", "Unread"]);
        let found = alike_core(&texts, &names, &[10.0, 20.0, 10.0, 10.0, 10.0], &[2, 2, 2, 0, 2], 0, 9);
        // Where and when it was founded ties nobody to it, an unread description neither.
        assert_eq!(found.iter().map(|l| l.row).collect::<Vec<_>>(), vec![1, 2]);
        // As the company writes it; "security" alone is not repeated.
        assert!(found[0].shared.iter().any(|s| s.contains("firewalls")), "{:?}", found[0].shared);
        assert!(found[0].words > found[1].words);
        assert!(alike_core(&texts, &names, &[1.0; 5], &[2; 5], 4, 9).is_empty());
    }

    #[test]
    fn a_chance_likeness_goes_when_a_real_rival_is_there() {
        let row = |texts: &[&str]| {
            let texts = owned(texts);
            let found = alike_core(&texts, &owned(&["", "", "", ""]), &[1.0; 4], &[1; 4], 0, 9);
            found.iter().map(|l| l.row).collect::<Vec<_>>()
        };
        let (bank, shops) = ("deposits loans mortgages cards payment", "snacks drinks toys cards payment");
        assert_eq!(row(&[bank, bank, shops, "coal mines"]), vec![1]);
        assert_eq!(row(&[bank, "", shops, "coal mines"]), vec![2]);
    }

    #[test]
    fn a_far_sector_must_come_nearer() {
        let texts = owned(&["cafes desserts tea", "cafes desserts tea", "cafes steel wire", "steel wire", "tea ships"]);
        let run = |kin: u8| {
            let found = alike_core(&texts, &owned(&["", "", "", "", ""]), &[1.0; 5], &[0, 2, kin, 0, 0], 0, 9);
            found.iter().map(|l| l.row).collect::<Vec<_>>()
        };
        let share = alike_core(&texts, &owned(&["", "", "", "", ""]), &[1.0; 5], &[2; 5], 0, 9);
        let words = share.iter().find(|l| l.row == 2).unwrap().words;
        assert!(words > LEAST_OTHER && words < OF_THE_LIKEST, "{words}");
        assert_eq!(run(SAME_INDUSTRY), vec![1, 2]);
        assert_eq!(run(SAME_SECTOR), vec![1]);
    }

    #[test]
    fn a_nearer_size_comes_first() {
        let texts = owned(&["runs coal mines", "runs coal mines", "runs coal mines", "bakes bread"]);
        let names = owned(&["", "", "", ""]);
        let found = alike_core(&texts, &names, &[1.0, 1000.0, 2.0, 1.0], &[2; 4], 0, 9);
        assert_eq!(found.iter().map(|l| l.row).collect::<Vec<_>>(), vec![2, 1]);
        assert_eq!(found[0].words, found[1].words);
        assert!((found[0].words - 1.0).abs() < 1e-12);
    }

    #[test]
    fn ratings_are_places_of_places() {
        // Two measures of factor 0 (high good, low good), one of factor 1; the last is not rated.
        let v = [
            4.0, 1.0, 1.0, 9.0, //
            3.0, 2.0, 2.0, 9.0, //
            2.0, 3.0, 3.0, 9.0, //
            1.0, f64::INFINITY, NONE, 9.0,
        ];
        let r = ratings_core(&v, 4, &[1, -1, 1, 0], &[0, 0, 1, -1], 3);
        let col = |c: usize| r.iter().map(|x| x[c]).collect::<Vec<_>>();
        let third = 100.0 / 3.0;
        for (got, want) in col(1).iter().zip([100.0, 2.0 * third, third, 0.0]) {
            assert!((got - want).abs() < 1e-9, "{:?}", col(1));
        }
        assert_eq!(&col(2)[..3], &[0.0, 50.0, 100.0]);
        assert!(col(2)[3].is_nan());
        // Overall: means 50, 58.3, 66.7 and 0 (its one factor is half of the two) → places.
        for (got, want) in col(0).iter().zip([third, 2.0 * third, 100.0, 0.0]) {
            assert!((got - want).abs() < 1e-9, "{:?}", col(0));
        }
        // Too few figures: no rating at all.
        assert!(ratings_core(&v, 4, &[1, -1, 1, 0], &[0, 0, 1, -1], 5).iter().flatten().all(|x| x.is_nan()));
    }
}
