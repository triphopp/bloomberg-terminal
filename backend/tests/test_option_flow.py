"""Flow-signed GEX: option_flow.py (signed volume per session), analytics/dealer_inventory.py
(dealer position from ΔOI × side), analytics/gex.py with `dealer`, GET /gex?sign=flow."""
from datetime import datetime, timezone

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import option_flow
import option_oi
from analytics import dealer_inventory
from analytics import gex as gex_engine
from routers import options as options_router

UTC = timezone.utc
SESSION = datetime(2026, 12, 2).date()  # a Wednesday; 09:30 ET = 14:30 UTC, close 21:00 UTC
CALL = option_flow.contract_key("2026-12-18", True, 100.0)
PUT = option_flow.contract_key("2026-12-18", False, 100.0)


def at(h, m=0, day=2):
    return datetime(2026, 12, day, h, m, tzinfo=UTC)


def row(call, volume, last, trade, oi=1000.0, bid=1.0, ask=1.1):
    return {"expiry": "2026-12-18", "strike": 100.0, "call": call, "oi": oi, "volume": volume,
            "last": last, "bid": bid, "ask": ask, "lastTrade": trade}


# ── quote rule ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("last,bid,ask,side", [
    (1.1, 1.0, 1.1, 1), (1.2, 1.0, 1.1, 1), (1.0, 1.0, 1.1, -1), (0.9, 1.0, 1.1, -1),
    (1.08, 1.0, 1.1, 1), (1.02, 1.0, 1.1, -1), (1.05, 1.0, 1.1, 0),
    (1.05, 0.0, 1.1, 0), (0.0, 1.0, 1.1, 0), (1.05, 1.2, 1.1, 0),
])
def test_trade_side_is_the_quote_rule(last, bid, ask, side):
    assert option_flow.trade_side(last, bid, ask) == side


# ── recording ──────────────────────────────────────────────────────────────────

def test_record_signs_each_interval_by_its_fresh_print_only(tmp_path):
    # 10:00 ET: call print at the ask 5 min ago → 100 bought; put print from before the open → unsigned
    log = option_flow.record(tmp_path, "intc", SESSION, at(15), [
        row(True, 100, 1.1, at(14, 55)), row(False, 50, 1.0, at(14, 20))])
    assert log["contracts"][CALL] == {"oi": 1000.0, "vol": 100, "buy": 100, "sell": 0.0, "unk": 0.0}
    assert log["contracts"][PUT]["unk"] == 50 and log["contracts"][PUT]["sell"] == 0
    # 11:00 ET: 60 more on the call at the bid → sold; put unchanged → nothing added
    log = option_flow.record(tmp_path, "INTC", SESSION, at(16), [
        row(True, 160, 1.0, at(15, 55)), row(False, 50, 1.0, at(15, 50))])
    assert log["contracts"][CALL]["sell"] == 60 and log["contracts"][CALL]["vol"] == 160
    assert log["contracts"][PUT]["unk"] == 50
    # 14:00 ET: three hours since the last capture → one print does not sign them
    log = option_flow.record(tmp_path, "INTC", SESSION, at(19), [row(True, 200, 1.1, at(18, 59))])
    assert log["contracts"][CALL]["unk"] == 40
    assert log["captures"] == 3 and log["closeCaptured"] is False
    # a print 40 min old at the capture: the quote has moved on → unsigned
    log = option_flow.record(tmp_path, "INTC", SESSION, at(20, 45), [row(True, 230, 1.1, at(20, 5))])
    assert log["contracts"][CALL]["unk"] == 70
    assert log["closeCaptured"] is True                      # 15:45 ET, inside the close window
    assert option_flow.load_days(tmp_path, "INTC")[0] == log


def test_record_skips_empty_rows_and_never_counts_volume_twice(tmp_path):
    log = option_flow.record(tmp_path, "X", SESSION, at(14, 40), [row(True, 0, 0, None, oi=0)])
    assert log["contracts"] == {}
    option_flow.record(tmp_path, "X", SESSION, at(15), [row(True, 10, 1.1, at(14, 58))])
    log = option_flow.record(tmp_path, "X", SESSION, at(15, 30), [row(True, 8, 1.1, at(15, 29))])
    assert log["contracts"][CALL]["vol"] == 10 and log["contracts"][CALL]["buy"] == 10


def test_old_session_logs_are_pruned(tmp_path):
    option_flow.record(tmp_path, "X", datetime(2026, 7, 1).date(), datetime(2026, 7, 1, 15, tzinfo=UTC), [])
    option_flow.record(tmp_path, "X", SESSION, at(15), [])
    assert [d["sessionDate"] for d in option_flow.load_days(tmp_path, "X")] == ["2026-12-02"]


def test_needs_capture_takes_one_in_the_last_twenty_minutes(monkeypatch):
    snap = {"sessionDate": "2026-12-02", "capturedAt": "2026-12-02 20:00:00",
            "contracts": [{"bid": 1.0, "ask": 1.1}]}
    assert not option_oi.needs_capture(snap, at(20, 30))      # 15:30 ET, 30 min old
    assert option_oi.needs_capture(snap, at(20, 41))          # 15:41 ET: close capture due
    late = {**snap, "capturedAt": "2026-12-02 20:42:00"}
    assert not option_oi.needs_capture(late, at(20, 55))      # already have one


# ── inventory ──────────────────────────────────────────────────────────────────

def day(session, contracts, close=True):
    return {"sessionDate": session, "closeCaptured": close, "contracts": contracts}


def c(oi, buy=0.0, sell=0.0, unk=0.0):
    return {"oi": oi, "vol": buy + sell + unk, "buy": buy, "sell": sell, "unk": unk}


def test_first_sighting_is_the_convention_then_flow_moves_it():
    inv = dealer_inventory.build([
        day("2026-12-01", {CALL: c(1000, buy=300, sell=100), PUT: c(500, sell=200)}),
        day("2026-12-02", {CALL: c(1200), PUT: c(300)}),
    ])
    call, put = inv["positions"][CALL], inv["positions"][PUT]
    # call: q = 0.5, φ = 1, ΔOI +200 → customers +100 net → dealer 1000 − 100
    assert call["dealer"] == pytest.approx(900) and call["covered"] == pytest.approx(200)
    # put: customers sold 200 to close (ΔOI −200) → the dealers' short shrinks by 200
    assert put["dealer"] == pytest.approx(-300) and put["covered"] == pytest.approx(200)
    assert inv["asOf"] == "2026-12-02" and inv["stats"]["consecutivePairs"] == 1
    assert inv["stats"]["signedVolume"] == inv["stats"]["volume"] == 600


def test_a_gap_between_sessions_falls_back_to_the_convention():
    inv = dealer_inventory.build([
        day("2026-12-01", {CALL: c(1000, buy=400), PUT: c(500, sell=200)}),
        day("2026-12-03", {CALL: c(1200), PUT: c(300)}),            # 12-02 never captured
    ])
    assert inv["positions"][CALL]["dealer"] == pytest.approx(1200)
    assert inv["positions"][PUT]["dealer"] == pytest.approx(-300)
    assert inv["positions"][CALL]["covered"] == 0
    assert inv["stats"]["consecutivePairs"] == 0


def test_unsigned_volume_keeps_its_share_on_the_convention_and_weekends_link():
    inv = dealer_inventory.build([
        day("2026-12-04", {CALL: c(1000, buy=50, unk=150)}),         # Friday
        day("2026-12-07", {CALL: c(1200)}),                          # Monday
    ])
    # φ = 50 / 200 → flow: −1·0.25·200 = −50; convention: +0.75·200 = +150
    assert inv["positions"][CALL]["dealer"] == pytest.approx(1100)
    assert inv["positions"][CALL]["covered"] == pytest.approx(50)


def test_a_contract_listed_while_tracked_is_traced_by_flow_alone_and_held_inside_oi():
    new = option_flow.contract_key("2026-12-31", True, 120.0)
    inv = dealer_inventory.build([
        day("2026-12-01", {new: c(0, buy=100)}),
        day("2026-12-02", {new: c(100, buy=10, sell=300)}),
        day("2026-12-03", {new: c(50)}),
    ])
    # day 1: customers bought 100 opening → dealers short 100 (all of the OI, all traced)
    # day 2: q = −290/310, ΔOI −50 → dealers +46.8 → −53.2, then held inside ±50
    pos = inv["positions"][new]
    assert pos["dealer"] == pytest.approx(-50) and pos["covered"] == pytest.approx(50)


def test_expired_contracts_leave_the_book():
    old = option_flow.contract_key("2026-12-01", True, 100.0)
    inv = dealer_inventory.build([day("2026-12-01", {old: c(10)}), day("2026-12-02", {old: c(10)})])
    assert old not in inv["positions"]


# ── GEX with an estimated side ────────────────────────────────────────────────

def _contracts(side=None):
    """Six contracts; `side(call)` → (dealer, signed), or the convention when None."""
    return [gex_engine.Contract(expiry="2026-12-18", strike=k, is_call=call, oi=1000.0, iv=0.3,
                                quoted=True, t=20 / 365,
                                **({} if side is None else dict(zip(("dealer", "signed"), side(call)))))
            for k in (90.0, 100.0, 110.0) for call in (True, False)]


def test_gex_with_the_conventions_own_positions_equals_the_convention():
    base = gex_engine.compute(_contracts(), 100.0, 0.04)
    same = gex_engine.compute(_contracts(lambda call: (1000.0 if call else -1000.0, 0.0)), 100.0, 0.04)
    assert same["net"] == base["net"] and same["gross"] == base["gross"]
    assert same["signedShare"] == 0.0 and "signedShare" not in base
    assert same["strikes"][1]["callDealer"] == 1000 and same["strikes"][1]["putDealer"] == -1000


def test_gex_with_every_side_flipped_flips_net_and_keeps_gross():
    base = gex_engine.compute(_contracts(), 100.0, 0.04)
    flipped = gex_engine.compute(_contracts(lambda call: (-1000.0 if call else 1000.0, 1.0)), 100.0, 0.04)
    assert flipped["net"] == pytest.approx(-base["net"])
    assert flipped["gross"] == pytest.approx(base["gross"])
    assert flipped["signedShare"] == pytest.approx(1.0)


# ── endpoint ───────────────────────────────────────────────────────────────────

class FlowTicker:
    """Every contract trades 5 at the ask, 5 min before the capture."""

    def __init__(self):
        self.options = ("2026-12-18",)
        self.info = {"regularMarketPrice": 100.0}
        self.oi = 1000.0
        self.trade_at = at(14, 55)

    def option_chain(self, exp):
        def side(iv):
            return pd.DataFrame({
                "strike": [90.0, 100.0, 110.0], "openInterest": [self.oi] * 3,
                "impliedVolatility": [iv] * 3, "bid": [1.0] * 3, "ask": [1.1] * 3,
                "volume": [5] * 3, "lastPrice": [1.1] * 3,
                "lastTradeDate": [pd.Timestamp(self.trade_at)] * 3,
            })

        return type("Chain", (), {"calls": side(0.3), "puts": side(0.35)})()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(option_oi, "CACHE_DIR", tmp_path / "options_oi")
    ticker = FlowTicker()
    from sources import market_data
    monkeypatch.setattr(market_data, "get_ticker", lambda symbol: ticker)
    import risk_free
    monkeypatch.setattr(risk_free, "short_rate", lambda ccy="USD": {"rate": 0.04, "source": "test", "series": "T", "as_of": None})
    monkeypatch.setattr(options_router.option_inputs, "time_to_expiry", lambda exp, now=None: 20 / 365)
    options_router._gex_cache.clear()
    app = FastAPI()
    app.include_router(options_router.router)
    return TestClient(app), ticker


def test_capture_writes_the_flow_log_beside_the_snapshot(client):
    _, ticker = client
    option_oi.capture("INTC", at(15))
    days = option_flow.load_days(option_oi.CACHE_DIR, "INTC")
    assert len(days) == 1 and len(days[0]["contracts"]) == 6
    assert all(v["buy"] == 5 for v in days[0]["contracts"].values())
    assert option_oi.target_symbols() == ["INTC"]  # the flow folder is not a symbol


def test_gex_sign_flow_moves_the_side_and_reports_how_much_rests_on_flow(client, monkeypatch):
    http, ticker = client
    option_oi.capture("INTC", at(15))
    ticker.oi, ticker.trade_at = 1005.0, at(14, 55, day=3)
    option_oi.capture("INTC", at(15, day=3))
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)

    conv = http.get("/api/options/INTC/gex").json()
    flow = http.get("/api/options/INTC/gex?sign=flow").json()
    assert conv["sign"] == "convention" and "flow" not in conv
    assert flow["sign"] == "flow" and flow["gross"] == pytest.approx(conv["gross"])
    f = flow["flow"]
    assert f["conventionNet"] == pytest.approx(conv["net"])
    assert f["consecutivePairs"] == 1 and f["signedVolumeShare"] == 1.0
    assert 0 < f["signedShare"] < 0.01                       # 5 of 1,005 contracts traced
    # customers bought 5 of every contract: dealers 5 less long calls, 5 more short puts
    k100 = next(s for s in flow["strikes"] if s["strike"] == 100.0)
    assert k100["callDealer"] == pytest.approx(995) and k100["putDealer"] == pytest.approx(-1005)
    assert flow["net"] < conv["net"]


def test_gex_sign_flow_without_two_sessions_says_it_is_the_convention(client, monkeypatch):
    http, _ = client
    option_oi.capture("INTC", at(15))
    monkeypatch.setattr(option_oi, "market_open", lambda now=None: False)
    body = http.get("/api/options/INTC/gex?sign=flow").json()
    assert body["flow"]["consecutivePairs"] == 0 and body["flow"]["signedShare"] == 0.0
    assert "No two consecutive sessions" in body["notes"][0]
    assert http.get("/api/options/INTC/gex?sign=other").status_code == 422


# ── vectorised build = the per-contract loop it replaced ─────────────────────────

def _build_loop(days):
    """The first implementation (2026-12-04), one contract at a time — the reference."""
    from datetime import date as _date, timedelta as _td

    def nxt(d):
        d = _date.fromisoformat(d) + _td(days=1)
        while d.weekday() >= 5:
            d += _td(days=1)
        return d.isoformat()

    def conv(key):
        return 1.0 if option_flow.parse_key(key)[1] else -1.0

    state, prev = {}, None
    vol_total = vol_signed = oi_moved = oi_signed = 0.0
    for d in days:
        session, today = d["sessionDate"], d.get("contracts") or {}
        linked = prev is not None and nxt(prev["sessionDate"]) == session
        flows = (prev or {}).get("contracts") or {}
        for key, c in today.items():
            if option_flow.parse_key(key)[0] < session:
                continue
            oi = float(c.get("oi") or 0)
            st = state.get(key)
            if st is None:
                state[key] = {"dealer": conv(key) * oi, "covered": 0.0, "oi": oi}
                continue
            d_oi = oi - st["oi"]
            f = flows.get(key) if linked else None
            phi = q = 0.0
            if f is not None:
                buy, sell, unk = float(f.get("buy") or 0), float(f.get("sell") or 0), float(f.get("unk") or 0)
                signed = buy + sell
                vol_total += signed + unk
                vol_signed += signed
                if signed > 0:
                    q = (buy - sell) / signed
                    phi = signed / max(signed + unk, abs(d_oi))
            dealer = st["dealer"] - q * phi * abs(d_oi) + conv(key) * (1 - phi) * d_oi
            st["dealer"] = max(-oi, min(oi, dealer))
            st["covered"] = min(oi, st["covered"] + phi * abs(d_oi))
            st["oi"] = oi
            oi_moved += abs(d_oi)
            oi_signed += phi * abs(d_oi)
        state = {k: v for k, v in state.items() if option_flow.parse_key(k)[0] >= session}
        prev = d
    return state, (vol_total, vol_signed, oi_moved, oi_signed)


def _random_days(seed, n_days=30, per_day=300):
    import random
    from datetime import date as _date, timedelta as _td

    rng = random.Random(seed)
    sessions, d = [], _date(2026, 9, 1)
    while len(sessions) < n_days:
        if d.weekday() < 5 and rng.random() > 0.1:   # ~10% of sessions never captured → gaps
            sessions.append(d)
        d += _td(days=1)
    oi, days = {}, []
    for s in sessions:
        exps = [(s + _td(days=k)).isoformat() for k in (0, 3, 10, 24, 45)]
        contracts = {}
        for _ in range(per_day):
            key = option_flow.contract_key(rng.choice(exps), rng.random() < 0.5, float(rng.randint(80, 120)))
            o = oi.get(key, 0.0 if rng.random() < 0.3 else float(rng.randint(0, 5000)))
            o = max(0.0, o + rng.randint(-300, 300))
            oi[key] = o
            buy, sell, unk = (float(rng.choice([0, rng.randint(0, 800)])) for _ in range(3))
            contracts[key] = {"oi": o, "vol": buy + sell + unk, "buy": buy, "sell": sell, "unk": unk}
        days.append(day(s.isoformat(), contracts, close=rng.random() < 0.8))
    return days


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_vectorised_build_equals_the_per_contract_loop(seed):
    days = _random_days(seed)
    ref, (vol, vol_signed, moved, moved_signed) = _build_loop(days)
    inv = dealer_inventory.build(days)
    assert set(inv["positions"]) == set(ref)
    for key, r in ref.items():
        p = inv["positions"][key]
        assert (p["dealer"], p["covered"], p["oi"]) == (r["dealer"], r["covered"], r["oi"]), key
    st = inv["stats"]
    assert st["volume"] == pytest.approx(vol) and st["signedVolume"] == pytest.approx(vol_signed)
    assert st["oiMoved"] == pytest.approx(moved) and st["oiMovedSigned"] == pytest.approx(moved_signed)
    assert 0 < st["consecutivePairs"] < st["pairs"]          # the data has gaps and links


def test_route_checkpoint_equals_a_full_rebuild_as_files_change(tmp_path, monkeypatch):
    monkeypatch.setattr(option_oi, "CACHE_DIR", tmp_path)
    options_router._flow_checkpoints.clear()
    days = _random_days(7, n_days=8)
    folder = tmp_path / "flow" / "SYM"
    folder.mkdir(parents=True)
    import json as _json

    def write(d):
        (folder / f"{d['sessionDate']}.json").write_text(_json.dumps(d))

    for d in days[:-1]:
        write(d)
    snap = {"sessionDate": days[-1]["sessionDate"]}
    first = options_router._flow_positions("SYM", snap)
    assert first == dealer_inventory.build(days[:-1])
    write(days[-1])                                            # a new session arrives
    assert options_router._flow_positions("SYM", snap) == dealer_inventory.build(days)
    changed = {**days[-1], "contracts": {k: {**v, "oi": v["oi"] + 7} for k, v in days[-1]["contracts"].items()}}
    write(changed)                                             # the newest file is rewritten (a capture)
    assert options_router._flow_positions("SYM", snap) == dealer_inventory.build(days[:-1] + [changed])
