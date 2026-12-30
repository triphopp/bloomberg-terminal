//! ISO calendar dates as day numbers (days since 1970-01-01), proleptic
//! Gregorian — Howard Hinnant's civil-date algorithms. Enough for day loops
//! and weekdays without pulling in chrono.

/// "YYYY-MM-DD" (only the first 10 characters are read) → day number.
pub fn parse_iso(s: &str) -> Option<i64> {
    let s = first10(s);
    let b = s.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let y: i64 = s[0..4].parse().ok()?;
    let m: i64 = s[5..7].parse().ok()?;
    let d: i64 = s[8..10].parse().ok()?;
    if !(1..=12).contains(&m) || d < 1 || d > days_in_month(y, m) {
        return None;
    }
    Some(days_from_civil(y, m, d))
}

/// Day number → "YYYY-MM-DD".
pub fn format_iso(days: i64) -> String {
    let (y, m, d) = civil_from_days(days);
    format!("{y:04}-{m:02}-{d:02}")
}

/// The same day `months` later; a day the month lacks becomes its last one.
pub fn add_months(s: &str, months: i64) -> Option<String> {
    let (y, m, d) = civil_from_days(parse_iso(s)?);
    let total = y * 12 + (m - 1) + months;
    let (y, m) = (total.div_euclid(12), total.rem_euclid(12) + 1);
    Some(format!("{y:04}-{m:02}-{:02}", d.min(days_in_month(y, m))))
}

/// Monday = 0 … Sunday = 6, like Python's `date.weekday()`.
pub fn weekday(days: i64) -> u32 {
    // 1970-01-01 was a Thursday (3).
    (days + 3).rem_euclid(7) as u32
}

/// Python's `str(v or "")[:10]`: the first 10 characters (not bytes).
pub fn first10(s: &str) -> &str {
    match s.char_indices().nth(10) {
        Some((i, _)) => &s[..i],
        None => s,
    }
}

fn is_leap(y: i64) -> bool {
    (y % 4 == 0 && y % 100 != 0) || y % 400 == 0
}

fn days_in_month(y: i64, m: i64) -> i64 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ => {
            if is_leap(y) {
                29
            } else {
                28
            }
        }
    }
}

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = (m + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

pub(crate) fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip_and_weekday() {
        assert_eq!(parse_iso("1970-01-01"), Some(0));
        assert_eq!(weekday(0), 3); // Thursday
        let d = parse_iso("2026-12-08").unwrap();
        assert_eq!(format_iso(d), "2026-12-08");
        assert_eq!(weekday(d), 1); // Tuesday
        assert_eq!(
            format_iso(parse_iso("2024-02-28").unwrap() + 1),
            "2024-02-29"
        );
        assert_eq!(
            format_iso(parse_iso("2025-02-28").unwrap() + 1),
            "2025-03-01"
        );
        assert_eq!(parse_iso("2026-02-30"), None);
        assert_eq!(parse_iso("2026-01-15 10:30:00"), parse_iso("2026-01-15"));
    }

    #[test]
    fn months_later_keeps_the_day_or_takes_the_last() {
        assert_eq!(add_months("2026-01-31", 1).as_deref(), Some("2026-02-28"));
        assert_eq!(add_months("2026-01-31", 2).as_deref(), Some("2026-03-31"));
        assert_eq!(add_months("2024-02-29", 12).as_deref(), Some("2025-02-28"));
        assert_eq!(add_months("2026-11-05", 3).as_deref(), Some("2027-02-05"));
        assert_eq!(add_months("nope", 1), None);
    }

    #[test]
    fn first10_counts_chars() {
        assert_eq!(first10("2026-01-15T10:30"), "2026-01-15");
        assert_eq!(first10("short"), "short");
        assert_eq!(first10("ก".repeat(12).as_str()).chars().count(), 10);
    }
}
