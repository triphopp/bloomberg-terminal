"""tape_store.py (Webull time and sales kept day by day) and the hedging test
in analytics/tape_flow.py, on files in a temp folder — no Webull call."""
from datetime import date, datetime, timezone

import numpy as np
import pytest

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


def row(t, price, volume=1, side="N", session="RTH"):
    return {"time": str(t), "price": str(price), "volume": str(volume), "side": side,
            "trading_session": session}


def newest_first(rows):
    return list(reversed(rows))


# ── parsing and merging ──────────────────────────────────────────────────────

def test_parse_keeps_time_order_and_drops_junk():
    rows = newest_first([row(100, 10, side="B"), row(100, 10.01), row(200, 10, session="ATH")])
    rows.append({"time": "x", "price": "1", "volume": "1"})
    rows.append(row(300, 0))
    parsed = tape_store.parse_rows(rows)
    assert [(r[0], r[1], r[3], r[4]) for r in parsed] == [(100, 10.0, 1, 0), (100, 10.01, 0, 0), (200, 10.0, 0, 2)]
    assert tape_store.parse_rows([row(1, 1, session="WHAT")])[0][4] == tape_store.SESSION_OTHER


def test_merge_counts_identical_prints_at_the_boundary():
    from collections import Counter
    pulled = tape_store.parse_rows(newest_first(
        [row(90, 10), row(100, 10), row(100, 10), row(100, 10), row(110, 11)]))
    # two identical prints at 100 were stored; the pull shows three → one is new
    new, reached = tape_store.merge(100, Counter({(10.0, 1.0, 0): 2}), pulled)
    assert reached and [(r[0], r[1]) for r in new] == [(100, 10.0), (110, 11.0)]
    new, reached = tape_store.merge(None, Counter(), pulled)
    assert not reached and len(new) == 5


def test_pulls_append_without_doubles_and_record_holes():
    a = newest_first([row(OPEN_MS + i * 10, 10 + i / 100, side="B") for i in range(5)])
    done = tape_store.apply_pull("SPY", DAY, a, asked=5, now_ms=OPEN_MS + 1000)
    assert done == {"new": 5, "pulled": 5, "full": True, "hole": None}
    # overlaps by two prints, adds three
    b = newest_first([row(OPEN_MS + i * 10, 10 + i / 100, side="B") for i in range(3, 8)])
    assert tape_store.apply_pull("SPY", DAY, b, asked=5, now_ms=OPEN_MS + 2000)["new"] == 3
    # a full pull that no longer reaches the stored tail → hole, coverage restarts
    c = newest_first([row(OPEN_MS + 5000 + i, 11) for i in range(5)])
    done = tape_store.apply_pull("SPY", DAY, c, asked=5, now_ms=OPEN_MS + 9000)
    assert done["hole"] == [OPEN_MS + 70, OPEN_MS + 5000]
    # a pull with nothing new extends coverage to its moment
    tape_store.apply_pull("SPY", DAY, c[:2], asked=5, now_ms=OPEN_MS + 12000)

    prints = tape_store.read_prints("SPY", DAY)
    assert len(prints) == 13 and np.all(np.diff(prints["t"]) >= 0)
    meta = tape_store.read_meta("SPY", DAY)
    assert meta["prints"] == 13 and meta["pulls"] == 4 and meta["fullPulls"] == 3
    assert meta["holes"] == [[OPEN_MS + 70, OPEN_MS + 5000]]
    assert meta["covered"] == [[OPEN_MS, OPEN_MS + 2000], [OPEN_MS + 5000, OPEN_MS + 12000]]
    assert meta["sessionLabels"] == {"RTH": 13}


def test_a_record_cut_short_is_left_out():
    tape_store.apply_pull("INTC", DAY, [row(OPEN_MS, 20)], asked=1000, now_ms=OPEN_MS)
    with open(tape_store.bin_path("INTC", DAY), "ab") as fh:
        fh.write(b"\x01\x02\x03")
    assert len(tape_store.read_prints("INTC", DAY)) == 1
    # and the next pull still merges against the whole records
    tape_store.apply_pull("INTC", DAY, [row(OPEN_MS + 5, 20)], asked=1000, now_ms=OPEN_MS + 10)


def test_gex_reading_is_kept_once_per_capture():
    reading = {"capturedAt": "2026-12-02 15:00:00", "net": 1e9, "spot": 700.0}
    assert tape_store.add_gex_reading("SPY", DAY, reading)
    assert not tape_store.add_gex_reading("SPY", DAY, dict(reading))
    assert len(tape_store.read_meta("SPY", DAY)["gex"]) == 1


def test_prune_removes_old_days_only():
    for day in ("2026-08-01", DAY):
        tape_store.apply_pull("SPY", day, [row(OPEN_MS, 10)], asked=1000, now_ms=OPEN_MS)
    assert tape_store.prune(30, date(2026, 12, 3)) == 2
    assert tape_store.days("SPY") == [DAY]


def test_bad_symbol_never_becomes_a_path():
    with pytest.raises(ValueError):
        tape_store.bin_path("../x", DAY)
    assert tape_store.days("..") == []


# ── the recorder, with Webull faked ──────────────────────────────────────────

class FakeResponse:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload
        self.ok = status < 400
        self.text = ""

    def json(self):
        return self._payload


def test_recorder_pull_and_refusals(monkeypatch):
    import webull_client as wb

    monkeypatch.setattr(wb, "configured", lambda: True)
    monkeypatch.setattr(wb, "active_token", lambda: "tok")
    monkeypatch.setattr(tape_store, "target_symbols", lambda: ["SPY"])
    monkeypatch.setenv("TAPE_INTERVAL", "20")
    answers = [FakeResponse(200, {"result": newest_first([row(OPEN_MS + 1, 10, side="S")])})]
    monkeypatch.setattr(wb, "call", lambda *a, **k: answers.pop(0))
    rec = tape_store.Recorder()
    monkeypatch.setattr(rec, "record_gex", lambda *a, **k: None)
    in_session = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)     # 10:00 ET
    assert rec.tick(in_session) > 0 and rec.state == "recording"
    assert len(tape_store.read_prints("SPY", DAY)) == 1

    rec = tape_store.Recorder()
    answers[:] = [FakeResponse(403, {})]
    monkeypatch.setattr("routers.webull._subscription", lambda: None)
    rec.tick(in_session)
    assert rec._paused == {"SPY": DAY}                 # not asked again today
    assert rec.tick(in_session) == 1.0 and not answers

    shut = datetime(2026, 12, 2, 22, 0, tzinfo=timezone.utc)           # 17:00 ET
    assert rec.tick(shut) == 30.0 and rec.state == "closed"


def test_a_new_snapshot_never_pushes_out_a_series_under_way(monkeypatch):
    import option_oi

    stored = {"AAPL": 11, "INTC": 9, "SPY": 9, "ABBV": 1}
    monkeypatch.setattr(option_oi, "target_symbols", lambda: ["AAPL", "ABBV", "ARM", "INTC", "SPY", "^VIX"])
    monkeypatch.setattr(tape_store, "days", lambda s: ["d"] * stored.get(s, 0))
    monkeypatch.setattr(tape_store, "_day_counts", {})
    monkeypatch.delenv("TAPE_SYMBOLS", raising=False)
    monkeypatch.setenv("TAPE_MAX_SYMBOLS", "3")
    assert tape_store.target_symbols() == ["AAPL", "INTC", "SPY"]
    monkeypatch.setenv("TAPE_SYMBOLS", "arm")
    assert tape_store.target_symbols() == ["ARM", "AAPL", "INTC"]      # the user's list is never cut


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
        rows.append(row(t0 + 1_000, price, buy, "B"))
        rows.append(row(t0 + 30_000, new_price, vol - buy, "S"))
        r_prev = np.log(new_price / price) * 1e4 if k else 0.0
        # the bar's return is close_k / close_{k-1}: both prints of a bar set it
        price, f_prev = new_price, f
    tape_store.apply_pull("TST", day, newest_first(rows), asked=10**6, now_ms=origin)
    meta = tape_store.read_meta("TST", day)
    meta["covered"] = [[origin, origin + 390 * 60_000]]
    tape_store._write_meta("TST", day, meta)
    tape_store.add_gex_reading("TST", day, {"capturedAt": day, "net": net_gex, "spot": 100.0})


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
    rows = newest_first([row(origin + i * 60_000, 10 + (i % 3) / 100, 100, "B") for i in range(30)])
    tape_store.apply_pull("TST", DAY, rows, asked=10**6, now_ms=origin + 10 * 60_000)
    db = tape_flow.day_bars("TST", DAY, 60)
    # coverage runs from the first print to the pull's moment: bars 0..9 only
    assert db.covered[:10].all() and not db.covered[10:].any()
    assert db.cols["count"][:30].sum() == 30
    y, r, f = tape_flow.day_rows(db, "quote")
    assert len(y) == 8                              # k = 1..8 have k−1, k, k+1 covered
