"""tape_store.py (the days TAPE can read: recorded Webull prints, GEX log) and the hedging
test in analytics/tape_flow.py, on files in a temp folder."""
import json
from datetime import date

import numpy as np
import pytest

import gex_log
import tape_store
from analytics import tape_flow

DAY = "2026-12-02"
OPEN_MS = tape_flow.session_origin_ms(date(2026, 12, 2))   # 09:30 ET


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    import tape_drive
    monkeypatch.setattr(tape_store, "CACHE_DIR", tmp_path / "tape")
    monkeypatch.setattr(tape_drive, "root", lambda: None)      # these tests are one machine, no Drive
    return tmp_path / "tape"


def row(t, price, size=1.0, side=0):
    return (t, price, size, side, 0)


def record_day(symbol, day, rows, covered=None, gex=None):
    """A day as the Webull recorder left it: `<day>.bin` + `<day>.json`."""
    path = tape_store.bin_path(symbol, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(np.array(rows, dtype=tape_store.RECORD).tobytes())
    tape_store.meta_path(symbol, day).write_text(json.dumps(
        {"symbol": symbol, "sessionDate": day, "prints": len(rows), "holes": [],
         "covered": covered or [], "gex": gex or []}), encoding="utf-8")


# ── reading what is kept ─────────────────────────────────────────────────────

def test_a_record_cut_short_is_left_out():
    record_day("INTC", DAY, [row(OPEN_MS, 20)])
    with open(tape_store.bin_path("INTC", DAY), "ab") as fh:
        fh.write(b"\x01\x02\x03")
    assert len(tape_store.read_prints("INTC", DAY)) == 1


def test_a_day_with_only_a_gex_reading_is_a_day_without_prints():
    record_day("SPY", "2026-12-01", [row(OPEN_MS, 10)], gex=[{"capturedAt": "a", "net": 1.0}])
    gex_log.add("SPY", DAY, {"capturedAt": "b", "net": -2.0})
    gex_log.add("MSFT", DAY, {"capturedAt": "b", "net": 3.0})
    assert tape_store.days("SPY") == ["2026-12-01", DAY] and tape_store.print_days("SPY") == ["2026-12-01"]
    assert tape_store.days("MSFT") == [DAY] and tape_store.print_days("MSFT") == []
    assert tape_store.read_meta("MSFT", DAY)["gex"][0]["net"] == 3.0
    assert tape_store.read_meta("MSFT", "2026-12-01") is None
    assert tape_store.symbols() == ["MSFT", "SPY"] and tape_store.recorded_symbols() == ["SPY"]


def test_readings_of_both_sources_join_by_capture():
    record_day("SPY", DAY, [row(OPEN_MS, 10)], gex=[{"capturedAt": "15:00", "net": 1.0}])
    gex_log.add("SPY", DAY, {"capturedAt": "15:00", "net": 9.0})      # the same capture: the recorder's stays
    gex_log.add("SPY", DAY, {"capturedAt": "14:30", "net": 2.0})
    assert [g["net"] for g in tape_store.read_meta("SPY", DAY)["gex"]] == [2.0, 1.0]


def test_bad_symbol_never_becomes_a_path():
    with pytest.raises(ValueError):
        tape_store.bin_path("../x", DAY)
    assert tape_store.days("..") == []


# ── the hedging test on a made-up tape ───────────────────────────────────────

def synthetic_day(day: str, b_true: float, net_gex: float, rng):
    """One session of 1-minute bars whose next-bar flow leans on the last move by b_true."""
    origin = tape_flow.session_origin_ms(date.fromisoformat(day))
    price, f_prev, rows = 100.0, 0.0, []
    r_prev = 0.0
    for k in range(390):
        f = float(np.clip(b_true * r_prev + 0.2 * f_prev + rng.normal(0, 0.15), -0.95, 0.95))
        vol = 10_000
        buy = round(vol * (1 + f) / 2)
        r_bp = rng.normal(0, 4)
        new_price = round(price * np.exp(r_bp / 1e4), 4)
        t0 = origin + k * 60_000
        rows.append(row(t0 + 1_000, price, buy, 1))
        rows.append(row(t0 + 30_000, new_price, vol - buy, 2))
        r_prev = np.log(new_price / price) * 1e4 if k else 0.0
        # the bar's return is close_k / close_{k-1}: both prints of a bar set it
        price, f_prev = new_price, f
    record_day("TST", day, rows, covered=[[origin, origin + 390 * 60_000]],
               gex=[{"capturedAt": day, "net": net_gex, "spot": 100.0}])


def test_hedge_test_finds_a_planted_difference():
    rng = np.random.default_rng(3)
    for i in range(24):
        day = f"2026-{9 + i // 20:02d}-{1 + i % 20:02d}"
        long_day = i % 2 == 0
        synthetic_day(day, -0.02 if long_day else 0.02, 5e8 if long_day else -5e8, rng)
    out = tape_flow.hedge_test("TST", bar_s=60, kind="quote")
    g = out["groups"]
    assert g["long"]["days"] == 12 and g["short"]["days"] == 12
    assert g["long"]["b"] < 0 < g["short"]["b"]
    assert out["difference"]["shortMinusLong"] > 0 and out["difference"]["t"] > 5
    assert not out["enough"]                       # 12 days a side is below MIN_DAYS
    assert out["days"][0]["hedgeSharesPer1Pct"] == pytest.approx(5e6)
    # the route's answer is the generated HedgeTestOut, field for field
    import api_schemas
    from routers import tape as tape_router
    api_schemas.HedgeTestOut.model_validate(tape_router._with_state("TST", "webull", out))


def test_bars_are_masked_outside_coverage():
    origin = OPEN_MS
    rows = [row(origin + i * 60_000, 10 + (i % 3) / 100, 100, 1) for i in range(30)]
    record_day("TST", DAY, rows, covered=[[origin, origin + 10 * 60_000]])
    db = tape_flow.day_bars("TST", DAY, 60)
    # coverage runs from the first print to the pull's moment: bars 0..9 only
    assert db.covered[:10].all() and not db.covered[10:].any()
    assert db.cols["count"][:30].sum() == 30
    y, r, f = tape_flow.day_rows(db, "quote")
    assert len(y) == 8                              # k = 1..8 have k−1, k, k+1 covered
