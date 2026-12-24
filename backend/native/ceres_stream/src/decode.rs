//! Yahoo pricing frame -> tick. Twin of `quote_stream._decode` / `_on_frame`.
//!
//! A frame is JSON `{"type": "pricing", "message": "<base64 protobuf>"}`. Kept,
//! with a symbol and a non-zero price: regular-session ticks (`market_hours ==
//! 1`) and, marked `Session::Overnight`, those of the overnight session (4).
//! Pre/post prices are dropped: a different number (PORT shows them in its own
//! PRE/POST column) that must not move the regular price.
//!
//! price / change / change_pct / bid / ask are float32 on the wire. Python
//! sends `ToShortestFloat(x)` — the shortest decimal that reads back as the
//! same float32 (0.26961, not 0.2696099877…). `ryu` on an `f32` prints exactly
//! that decimal; parsed as `f64` it is the same number Python sends.

use base64::Engine;
use prost::Message;
use serde::Serialize;

/// The fields of yfinance's `pricing.proto` this hub reads. prost skips the
/// others; tags and types must match the .proto (sint64 = zigzag).
#[derive(Clone, PartialEq, Message)]
pub struct PricingData {
    #[prost(string, tag = "1")]
    pub id: String,
    #[prost(float, tag = "2")]
    pub price: f32,
    #[prost(sint64, tag = "3")]
    pub time: i64,
    #[prost(int32, tag = "7")]
    pub market_hours: i32,
    #[prost(float, tag = "8")]
    pub change_percent: f32,
    #[prost(float, tag = "12")]
    pub change: f32,
    #[prost(float, tag = "23")]
    pub bid: f32,
    #[prost(float, tag = "25")]
    pub ask: f32,
}

/// One tick as it goes out on the SSE wire (field order = Python's dict order).
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Tick {
    pub price: f64,
    /// proto3 has no presence: 0 means "not sent" and goes out as null —
    /// the frontend derives it from the previous close.
    pub change: Option<f64>,
    pub change_pct: Option<f64>,
    pub ts: i64,
    /// Option contracts carry the best bid/ask; equities send 0 for both.
    /// Only a two-sided book is passed on.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bid: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ask: Option<f64>,
}

/// Which price a tick moves — the two are never mixed.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Session {
    Regular,
    Overnight,
}

/// Shortest decimal that round-trips the float32, as f64 (= `ToShortestFloat`).
pub fn shortest(x: f32) -> f64 {
    if !x.is_finite() {
        return x as f64;
    }
    let mut buf = ryu::Buffer::new();
    buf.format_finite(x).parse::<f64>().unwrap_or(x as f64)
}

#[derive(serde::Deserialize)]
struct Envelope<'a> {
    #[serde(borrow)]
    message: std::borrow::Cow<'a, str>,
}

/// (symbol, tick, session) for a regular or overnight tick, else None.
pub fn decode(raw: &[u8]) -> Option<(String, Tick, Session)> {
    let env: Envelope = serde_json::from_slice(raw).ok()?;
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(env.message.as_bytes())
        .ok()?;
    let pb = PricingData::decode(bytes.as_slice()).ok()?;
    let session = match pb.market_hours {
        1 => Session::Regular,
        4 => Session::Overnight,
        _ => return None,
    };
    if pb.id.is_empty() || pb.price == 0.0 {
        return None;
    }
    let opt = |v: f32| if v != 0.0 { Some(shortest(v)) } else { None };
    let two_sided = session == Session::Regular && pb.bid > 0.0 && pb.ask > 0.0;
    let tick = Tick {
        price: shortest(pb.price),
        change: opt(pb.change),
        change_pct: opt(pb.change_percent),
        ts: pb.time,
        bid: two_sided.then(|| shortest(pb.bid)),
        ask: two_sided.then(|| shortest(pb.ask)),
    };
    Some((pb.id, tick, session))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(pb: &PricingData) -> Vec<u8> {
        let b64 = base64::engine::general_purpose::STANDARD.encode(pb.encode_to_vec());
        serde_json::to_vec(&serde_json::json!({"type": "pricing", "message": b64})).unwrap()
    }

    fn pb(id: &str, price: f32, mh: i32) -> PricingData {
        PricingData { id: id.into(), price, time: 42, market_hours: mh, ..Default::default() }
    }

    #[test]
    fn float32_goes_out_as_its_shortest_decimal() {
        let mut p = pb("ENA-USD", 0.26961, 1);
        p.change = 0.049059987;
        p.change_percent = 22.244383;
        let (_, t, _) = decode(&frame(&p)).unwrap();
        assert_eq!(t.price, 0.26961);
        assert_eq!(t.change, Some(0.049059987));
        assert_eq!(t.change_pct, Some(22.244383));
    }

    #[test]
    fn zero_change_is_null() {
        let (_, t, _) = decode(&frame(&pb("USDT-USD", 0.99977, 1))).unwrap();
        assert_eq!((t.change, t.change_pct), (None, None));
        let js = serde_json::to_string(&t).unwrap();
        assert_eq!(js, r#"{"price":0.99977,"change":null,"change_pct":null,"ts":42}"#);
    }

    #[test]
    fn rejects_off_session_empty_and_garbage() {
        assert!(decode(&frame(&pb("AAPL", 1.0, 0))).is_none());
        assert!(decode(&frame(&pb("AAPL", 1.0, 2))).is_none());
        assert!(decode(&frame(&pb("", 1.0, 1))).is_none());
        assert!(decode(&frame(&pb("AAPL", 0.0, 1))).is_none());
        assert!(decode(b"not json").is_none());
        assert!(decode(br#"{"type":"pricing"}"#).is_none());
        assert!(decode(br#"{"message":"@@@"}"#).is_none());
        assert!(decode(br#"{"message":"////"}"#).is_none());
    }

    #[test]
    fn overnight_is_marked_and_carries_no_book() {
        let mut p = pb("NVDA", 143.78, 4);
        p.bid = 143.7;
        p.ask = 143.8;
        let (_, t, s) = decode(&frame(&p)).unwrap();
        assert_eq!((s, t.price, t.bid, t.ask), (Session::Overnight, 143.78, None, None));
        assert_eq!(decode(&frame(&pb("NVDA", 141.22, 1))).unwrap().2, Session::Regular);
    }

    #[test]
    fn option_book_only_when_two_sided() {
        let mut p = pb("SPY261231C00600000", 8.8, 1);
        p.bid = 7.9;
        p.ask = 8.5;
        let (_, t, _) = decode(&frame(&p)).unwrap();
        assert_eq!((t.bid, t.ask), (Some(7.9), Some(8.5)));
        p.ask = 0.0;
        let (_, t, _) = decode(&frame(&p)).unwrap();
        assert_eq!((t.bid, t.ask), (None, None));
        assert!(!serde_json::to_string(&t).unwrap().contains("bid"));
    }
}
