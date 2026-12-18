"""Recorded time and sales (backend/tape_store.py) and the dealer-hedging test
(backend/analytics/tape_flow.py). Read-only: the recorder is the only writer.

  GET /api/tape/status                       recorder state, symbols, last pull of each
  GET /api/tape/{symbol}/days                stored sessions: prints, holes, coverage, GEX readings
  GET /api/tape/{symbol}/bars?date=&bar=60   one session in bars: OHLC, volume, buy/sell by
                                             Webull side and by tick rule, unsigned, covered
  GET /api/tape/{symbol}/hedge-test?bar=60&days=60&flow=all&gex=all|0-1|30-45
                                             does next-bar order flow lean on the last move
                                             differently on long- vs short-gamma days
  GET /api/tape/{symbol}/hedge-power?bar=60&days=60&flow=all&gex=all|0-1|30-45
                                             how often that test would see hedging, false-alarm,
                                             or take momentum for it — a Monte Carlo of a bar
                                             model calibrated on the stored days, plus a
                                             permutation of the real days' labels
  GET /api/tape/{symbol}/dealer-posterior?bar=60&days=60&flow=all
                                             P(dealers net long gamma) per day: the options'
                                             flow-signed prior × the tape's likelihood, and the
                                             share of hedging that reaches the tape (reach)
  GET /api/tape/{symbol}/phase?bar=60&days=60&flow=all
                                             OPT → GEX → PHASE: per day M (dealers' net Γ ÷ gross),
                                             χ (Kyle λ, variance ratio), flow noise, distance to
                                             the zero-gamma level, χ against M across days

Every test takes `source=auto|sip|webull` (2026-12-18): sip = every print of the
session from Alpaca (sip_prints.py), on the days the recorder kept GEX readings
for; auto = sip when Alpaca keys are set. SIP days not pulled yet are queued and
counted in `sipPending`; SIP bars are whole minutes.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query

import tape_store
from analytics import dealer_posterior, gex_phase, hedge_power, tape_flow
from api_schemas import GexPhaseOut, HedgeTestOut
from cache import TTLCache

router = APIRouter()

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Seeds are fixed, so an answer changes only with the stored days: half an hour keeps
# today's growing day from going stale for long.
_power_cache = TTLCache(ttl=1800, maxsize=50)
_posterior_cache = TTLCache(ttl=1800, maxsize=50)
_phase_cache = TTLCache(ttl=1800, maxsize=50)
# PHASE is cheap (~0.1–0.7 s) and is read while the session runs: half an hour behind
# showed λ 168.7 while the tape said 75 (INTC 2026-12-10). While today's session is open
# it is recomputed after a minute; the frontend polls it at the same pace (`live`).
PHASE_LIVE_TTL = 60


_SOURCE = Query("auto", pattern="^(auto|sip|webull)$")


def _source(source: str, bar: int) -> str:
    src = tape_flow.resolve_source(source)
    if src == "sip" and bar % 60:
        raise HTTPException(422, {"message": "SIP bars are whole minutes: bar must be a multiple of 60",
                                  "code": "bad_bar"})
    return src


def _with_state(sym: str, src: str, out: dict) -> dict:
    out = dict(out)
    out["source"] = src
    out["sipPending"], out["sipProgress"], out["sipErrors"] = None, [], []
    if src == "sip":
        st = tape_flow.sip_state(sym)
        out["sipPending"], out["sipProgress"], out["sipErrors"] = st["pending"], st["progress"], st["errors"]
    return out


def _symbol(symbol: str) -> str:
    sym = symbol.strip().upper()
    if not tape_store._SYMBOL.match(sym):
        raise HTTPException(422, {"message": f"{symbol!r}: US stocks and ETFs only", "code": "unsupported"})
    return sym


@router.get("/api/tape/status")
def tape_status():
    out = tape_store.recorder.status()
    out["stored"] = {s: len(tape_store.days(s)) for s in tape_store.symbols()}
    out["engine"] = tape_flow.engine()
    out["engineStatus"] = tape_flow.NATIVE_STATUS
    return out


@router.get("/api/tape/{symbol}/days")
def tape_days(symbol: str):
    sym = _symbol(symbol)
    rows = []
    for day in tape_store.days(sym):
        meta = tape_store.read_meta(sym, day) or {}
        rows.append({"date": day, "prints": meta.get("prints"), "pulls": meta.get("pulls"),
                     "fullPulls": meta.get("fullPulls"), "holes": meta.get("holes") or [],
                     "covered": meta.get("covered") or [], "sessionLabels": meta.get("sessionLabels") or {},
                     "gex": meta.get("gex") or []})
    return {"symbol": sym, "days": rows, "source": "Webull OpenAPI " + tape_store.TICKS_PATH}


@router.get("/api/tape/{symbol}/bars")
def tape_bars(symbol: str, date: str = Query(...), bar: int = Query(60, ge=5, le=1800),
              source: str = _SOURCE):
    sym = _symbol(symbol)
    if not _DATE.match(date):
        raise HTTPException(422, {"message": "date must be YYYY-MM-DD", "code": "bad_date"})
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    src = _source(source, bar)
    if date not in tape_flow.days(sym, src):
        raise HTTPException(404, {"message": f"{sym}: no {src} prints held for {date}", "code": "empty"})
    return {"symbol": sym, "source": src, **tape_flow.bars_payload(tape_flow.day_bars(sym, date, bar, src))}


@router.get("/api/tape/{symbol}/hedge-test", responses={200: {"model": HedgeTestOut}})
def tape_hedge_test(symbol: str, bar: int = Query(60, ge=5, le=1800),
                    days: int = Query(60, ge=1, le=250),
                    flow: str = Query("all", pattern="^(all|quote)$"),
                    gex: str = Query("all", pattern="^(all|0-1|30-45)$"), source: str = _SOURCE):
    sym = _symbol(symbol)
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    src = _source(source, bar)
    if not tape_store.days(sym):
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    return _with_state(sym, src, tape_flow.hedge_test(sym, bar_s=bar, max_days=days, kind=flow, gex_by=gex,
                                                      source=src))


@router.get("/api/tape/{symbol}/hedge-power")
def tape_hedge_power(symbol: str, bar: int = Query(60, ge=5, le=1800),
                     days: int = Query(60, ge=1, le=250),
                     flow: str = Query("all", pattern="^(all|quote)$"),
                     gex: str = Query("all", pattern="^(all|0-1|30-45)$"), source: str = _SOURCE):
    sym = _symbol(symbol)
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    src = _source(source, bar)
    if not tape_store.days(sym):
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    stored = tape_flow.days(sym, src) or ["-"]
    if not stored:
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    key = f"{sym}|{bar}|{days}|{flow}|{gex}|{src}|{','.join(stored[-days:])}"
    return _with_state(sym, src, _power_cache.get_or_set(key, lambda: hedge_power.power(
        sym, bar_s=bar, max_days=days, kind=flow, gex_by=gex, source=src)))


@router.get("/api/tape/{symbol}/dealer-posterior")
def tape_dealer_posterior(symbol: str, bar: int = Query(60, ge=5, le=1800),
                          days: int = Query(60, ge=1, le=250),
                          flow: str = Query("all", pattern="^(all|quote)$"), source: str = _SOURCE):
    sym = _symbol(symbol)
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    src = _source(source, bar)
    if not tape_store.days(sym):
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    stored = tape_flow.days(sym, src) or ["-"]
    if not stored:
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    key = f"{sym}|{bar}|{days}|{flow}|{src}|{','.join(stored[-days:])}"
    return _with_state(sym, src, _posterior_cache.get_or_set(key, lambda: dealer_posterior.dealer_posterior(
        sym, bar_s=bar, max_days=days, kind=flow, source=src)))


@router.get("/api/tape/{symbol}/phase", responses={200: {"model": GexPhaseOut}})
def tape_phase(symbol: str, bar: int = Query(60, ge=5, le=1800),
               days: int = Query(60, ge=1, le=250),
               flow: str = Query("all", pattern="^(all|quote)$"), source: str = _SOURCE):
    sym = _symbol(symbol)
    if (tape_flow.SESSION_MINUTES * 60) % bar:
        raise HTTPException(422, {"message": "bar must divide the 390-minute session", "code": "bad_bar"})
    src = _source(source, bar)
    stored = tape_store.days(sym)
    if not stored:
        raise HTTPException(404, {"message": f"{sym}: no prints stored yet — the recorder keeps the "
                                             "symbols with an OI snapshot plus TAPE_SYMBOLS", "code": "empty"})
    used = tape_flow.days(sym, src) or ["-"]
    key = f"{sym}|{bar}|{days}|{flow}|{src}|{','.join(used[-days:])}"
    ttl = PHASE_LIVE_TTL if gex_phase.is_live(stored[-1]) else None
    return _phase_cache.get_or_set(key, lambda: gex_phase.phase(sym, bar_s=bar, max_days=days, kind=flow,
                                                                source=src), ttl=ttl)
