"""Slip → trade: order-number dedupe, provenance columns, broker_executions evidence."""
import hashlib
import importlib
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

import book_summary
from slip_ocr import parse_tokens
from slip_ocr.layout import Token

FIXTURE = Path(__file__).parents[1] / "slip_ocr" / "tests" / "fixtures" / "dime_buy_cost_tokens.json"
REF = "STKBMF20260925099990000001"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "slip.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()
    import slip_evidence
    importlib.reload(slip_evidence)
    import routers.portfolio_v2 as mod
    importlib.reload(mod)
    monkeypatch.setattr(mod, "_get_thb_per_usd", lambda: 33.0)
    monkeypatch.setattr(book_summary, "live_usd_thb", lambda: 33.0)
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('dime','Dime','USD')")
    image = b"RIFF\x00\x00\x00\x00WEBPfake-slip"
    out = parse_tokens([Token(**t) for t in json.loads(FIXTURE.read_text(encoding="utf-8"))])
    out["image_sha256"] = hashlib.sha256(image).hexdigest()
    out["ocr"] = {"backend": "fixture"}
    slip_evidence.save(image, out)
    return mod, db, slip_evidence, out


def _save(mod, out, **kw):
    f = out["form"]
    body = dict(account_id="dime", symbol=f["symbol"], market="US", currency="USD",
                date_entry=f["date_entry"], price_entry=float(f["price_entry"]),
                volume=float(f["volume"]), exchange_rate=33.0, fee_entry=float(f["fee_entry"]),
                fee_entry_breakdown=f["fee_breakdown"], slip_sha256=out["image_sha256"])
    body.update(kw)
    return mod.create_trade(mod.TradeIn(**body))


def _one(db, sql, *args):
    with db.get_db() as conn:
        row = conn.execute(sql, args).fetchone()
        return dict(row) if row else None


def test_slip_trade_carries_provenance_and_evidence(env):
    mod, db, ev, out = env
    r = _save(mod, out)
    t = _one(db, "SELECT * FROM trades WHERE id=?", r["id"])
    assert (t["broker_order_ref"], t["executed_at"], t["entry_source"], t["source_sha256"]) == (
        REF, "2026-09-25T20:45+07:00", "slip", out["image_sha256"])
    e = _one(db, "SELECT * FROM broker_executions WHERE id=?", r["evidence_id"])
    assert e["trade_id"] == r["id"] and e["order_ref"] == REF
    assert (e["quantity"], e["unit_price"], e["gross_value"], e["commission"], e["vat"]) == (
        "2.6086934", "612.34", "1597.43", "2.40", "0.17")
    assert (e["side"], e["executed_at_local"], e["display_timezone"]) == ("BUY", "2026-09-25T20:45:00", "Asia/Bangkok")
    assert (e["order_amount"], e["exchange"], e["order_type"]) == ("1600.00", "NASDAQ", "MARKET")
    assert (ev.slip_dir() / e["source_image"]).is_file()


def test_same_order_twice_is_refused(env):
    mod, db, _, out = env
    _save(mod, out)
    with pytest.raises(HTTPException) as exc:
        _save(mod, out)
    assert exc.value.status_code == 409 and REF in exc.value.detail
    # a hand-typed order number is checked the same way
    with pytest.raises(HTTPException):
        _save(mod, out, slip_sha256=None, broker_order_ref=REF.lower())
    assert _one(db, "SELECT count(*) n FROM trades")["n"] == 1


def test_partial_sell_keeps_the_order_on_both_pieces(env):
    mod, db, _, out = env
    r = _save(mod, out)
    mod.sell_position(mod.SellIn(trade_id=r["id"], sell_volume=1, sell_price=950, sell_date="2026-09-25"))
    with db.get_db() as conn:
        refs = [x[0] for x in conn.execute("SELECT broker_order_ref FROM trades").fetchall()]
    assert refs == [REF, REF]


def test_delete_unlinks_evidence_and_allows_reentry(env):
    mod, db, _, out = env
    r = _save(mod, out)
    mod.delete_trade(r["id"])
    assert _one(db, "SELECT trade_id FROM broker_executions")["trade_id"] is None
    r2 = _save(mod, out)
    assert r2["evidence_id"] == r["evidence_id"]            # same fill, relinked
    assert _one(db, "SELECT trade_id FROM broker_executions")["trade_id"] == r2["id"]
    assert _one(db, "SELECT count(*) n FROM broker_executions")["n"] == 1


def test_unknown_slip_is_rejected(env):
    mod, _, _, out = env
    with pytest.raises(HTTPException) as exc:
        _save(mod, out, slip_sha256="0" * 64)
    assert exc.value.status_code == 422


def test_host_fee_schedule_is_the_dime_profile(env):
    _, _, ev, _ = env
    toks = [Token(**t) for t in json.loads(FIXTURE.read_text(encoding="utf-8"))]
    out = parse_tokens(toks, fee_schedule=ev.fee_schedule)
    check = next(c for c in out["checks"] if c["id"] == "schedule")
    assert check["level"] == "ok" and "Dime schedule" in check["message"]
    assert ev.fee_schedule("OTHER", "USD", "BUY", 1, 1) is None
    assert ev.fee_schedule("DIME", "THB", "BUY", 1, 1) is None


def test_manual_trade_is_marked_manual(env):
    mod, db, _, out = env
    r = _save(mod, out, slip_sha256=None)
    t = _one(db, "SELECT entry_source, broker_order_ref FROM trades WHERE id=?", r["id"])
    assert t == {"entry_source": "manual", "broker_order_ref": None}


# ── ENTRY → ขายจากล็อต: a sell slip read on ENTRY, booked through /sell-lots ──
SELL_REF = "STKSMF20260926000000000001"


def _sell_slip(ev, out, ref=SELL_REF, tag=b"one"):
    """The fixture's slip as a SELL with its own order number and image."""
    sell = json.loads(json.dumps(out))
    sell["slip"]["fields"]["side"]["value"] = "SELL"
    sell["slip"]["fields"]["order_ref"]["value"] = ref
    image = b"RIFF\x00\x00\x00\x00WEBPfake-sell-slip-" + tag
    sell["image_sha256"] = hashlib.sha256(image).hexdigest()
    ev.save(image, sell)
    return sell["image_sha256"]


def _sell(mod, lots, sha, **kw):
    body = dict(lots=[mod.SellLotIn(trade_id=t, sell_volume=v) for t, v in lots],
                sell_price=950, sell_date="2026-09-28", commission=2.57,
                fee_exit_breakdown={"commission": "2.40", "vat": "0.17"}, slip_sha256=sha)
    body.update(kw)
    return mod.sell_lots(mod.SellLotsIn(**body))


def test_a_sell_slip_is_kept_with_the_sale(env):
    mod, db, ev, out = env
    lot = _save(mod, out, slip_sha256=None)["id"]
    entry = json.loads(_one(db, "SELECT fee_detail FROM trades WHERE id=?", lot)["fee_detail"])["entry"]
    sha = _sell_slip(ev, out)
    r = _sell(mod, [(lot, 0)], sha)
    e = _one(db, "SELECT * FROM broker_executions WHERE id=?", r["evidence_id"])
    assert (e["side"], e["order_ref"], e["trade_id"], e["source_sha256"]) == (
        "SELL", SELL_REF, r["sold_trade_ids"][0], sha)
    detail = json.loads(_one(db, "SELECT fee_detail FROM trades WHERE id=?", lot)["fee_detail"])
    assert detail["exit"] == {"total": 2.57, "source": "slip", "commission": 2.40, "vat": 0.17}
    assert detail["entry"] == entry                          # the buy's own detail stays


def test_the_same_sell_slip_twice_sells_nothing_more(env):
    mod, db, ev, out = env
    lot = _save(mod, out, slip_sha256=None)["id"]
    sha = _sell_slip(ev, out)
    _sell(mod, [(lot, 1)], sha)
    before = _one(db, "SELECT volume FROM trades WHERE id=?", lot)["volume"]
    with pytest.raises(HTTPException) as exc:
        _sell(mod, [(lot, 0.5)], sha)
    assert exc.value.status_code == 409 and SELL_REF in exc.value.detail
    assert _one(db, "SELECT volume FROM trades WHERE id=?", lot)["volume"] == before
    assert _one(db, "SELECT count(*) n FROM trades")["n"] == 2   # the lot + one sold piece


def test_a_sell_over_two_lots_keeps_the_order_fee_whole(env):
    mod, db, ev, out = env
    a = _save(mod, out, slip_sha256=None, volume=1.0)["id"]
    b = _save(mod, out, slip_sha256=None, volume=3.0)["id"]
    r = _sell(mod, [(a, 0), (b, 0)], _sell_slip(ev, out))
    details = [json.loads(_one(db, "SELECT fee_detail FROM trades WHERE id=?", t)["fee_detail"])["exit"]
               for t in r["sold_trade_ids"]]
    assert [d["total"] for d in details] == [0.6425, 1.9275]    # shared by volume, as the fee is
    order = {"total": 2.57, "source": "slip", "commission": 2.40, "vat": 0.17}
    assert all(d["source"] == "slip" and d["order"] == order for d in details)


def test_an_unknown_sell_slip_sells_nothing(env):
    mod, db, _, out = env
    lot = _save(mod, out, slip_sha256=None)["id"]
    with pytest.raises(HTTPException) as exc:
        _sell(mod, [(lot, 0)], "0" * 64)
    assert exc.value.status_code == 422
    assert _one(db, "SELECT win_loss FROM trades WHERE id=?", lot)["win_loss"] == "P"


def test_a_sale_without_a_slip_keeps_the_typed_fee_and_no_evidence(env):
    mod, db, _, out = env
    lot = _save(mod, out, slip_sha256=None)["id"]
    r = _sell(mod, [(lot, 0)], None, fee_exit_breakdown=None)
    assert r["evidence_id"] is None
    detail = json.loads(_one(db, "SELECT fee_detail FROM trades WHERE id=?", lot)["fee_detail"])
    assert detail["exit"] == {"total": 2.57, "source": "manual"}      # since 2026-12-24


# ── a slip lands only in its own broker's account, market and currency ──
def _account(db, id, name, currency="THB", broker=""):
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, broker, currency) VALUES (?,?,?,?)",
                     (id, name, broker, currency))


def _refused(call):
    with pytest.raises(HTTPException) as exc:
        call()
    assert exc.value.status_code == 409
    return exc.value.detail


def test_a_dime_slip_is_refused_on_another_brokers_account(env):
    mod, db, _, out = env
    _account(db, "finansia", "Finansia", broker="Finansia Securities")
    why = _refused(lambda: _save(mod, out, account_id="finansia"))
    assert "Dime" in why and "Finansia" in why
    assert _one(db, "SELECT count(*) n FROM trades")["n"] == 0
    assert _one(db, "SELECT count(*) n FROM broker_executions")["n"] == 0


def test_a_second_account_at_the_same_broker_is_accepted(env):
    mod, db, _, out = env
    _account(db, "longterm", "Long term", "USD", broker="Dime!")
    assert _save(mod, out, account_id="longterm")["ok"]


@pytest.mark.parametrize("kw", [
    {"market": "TH", "currency": "THB", "resolved_symbol": "COST.BK"},
    {"market": None, "currency": None, "resolved_symbol": "COST.BK"},
    {"market": "US", "currency": "USD", "resolved_symbol": "COST.BK"},
    {"market": "CRYPTO", "currency": "USD", "resolved_symbol": "COST-USD"},
])
def test_a_us_slip_is_refused_on_another_market(env, kw):
    mod, db, _, out = env
    _refused(lambda: _save(mod, out, **kw))
    assert _one(db, "SELECT count(*) n FROM trades")["n"] == 0


def test_a_thai_trade_typed_by_hand_in_dime_still_saves(env):
    mod, db, _, out = env
    r = _save(mod, out, slip_sha256=None, fee_entry_breakdown=None, symbol="BH",
              resolved_symbol="BH.BK", market="TH", currency="THB")
    assert r["currency"] == "THB"


def test_an_order_is_refused_a_second_time_in_another_account(env):
    mod, db, _, out = env
    _account(db, "dime2", "Dime 2", "USD")
    _save(mod, out)
    why = _refused(lambda: _save(mod, out, account_id="dime2"))
    assert REF in why and "account dime" in why
    _refused(lambda: _save(mod, out, account_id="dime2", slip_sha256=None, broker_order_ref=REF))
    assert _one(db, "SELECT count(*) n FROM trades")["n"] == 1


def test_a_sell_slip_is_refused_on_another_brokers_lot_and_on_a_second_account(env):
    mod, db, ev, out = env
    _account(db, "finansia", "Finansia", "USD")
    _account(db, "dime2", "Dime 2", "USD")
    sha = _sell_slip(ev, out)
    ours, theirs, second = (_save(mod, out, slip_sha256=None, account_id=a)["id"]
                            for a in ("dime", "finansia", "dime2"))
    _refused(lambda: _sell(mod, [(theirs, 0)], sha))
    _sell(mod, [(ours, 0)], sha)
    assert SELL_REF in _refused(lambda: _sell(mod, [(second, 0)], sha))
    # nor typed again as a whole round trip
    _refused(lambda: _save(mod, out, slip_sha256=sha))
    assert _one(db, "SELECT count(*) n FROM trades WHERE win_loss = 'P'")["n"] == 2


def test_an_option_slip_follows_the_same_rules(env):
    mod, db, ev, out = env
    import option_fills
    _account(db, "finansia", "Finansia", "USD")
    _account(db, "dime2", "Dime 2", "USD")
    slip = json.loads(json.dumps(out))
    slip["slip"]["fields"]["order_ref"]["value"] = "OPTBLO1"
    image = b"RIFF\x00\x00\x00\x00WEBPfake-option-slip"
    sha = slip["image_sha256"] = hashlib.sha256(image).hexdigest()
    ev.save(image, slip)
    body = dict(account_id="dime", underlying="COST", expiry="2026-10-16", strike=900, option_type="call",
                multiplier=100, currency="USD", action="OPEN", side="BUY", quantity=1, price=5.0,
                trade_date="2026-09-25", broker_order_ref="OPTBLO1", slip_sha256s=[sha])
    with db.get_db() as conn:
        with pytest.raises(option_fills.FillError, match="Dime slip"):
            option_fills.plan(conn, {**body, "account_id": "finansia"})
        option_fills.book(conn, body)
        with pytest.raises(option_fills.FillError, match="already in the book"):
            option_fills.plan(conn, {**body, "account_id": "dime2"})
        # the number on the slip counts even when the form's was edited
        with pytest.raises(option_fills.FillError, match="already in the book"):
            option_fills.plan(conn, {**body, "account_id": "dime2", "broker_order_ref": "OTHER"})
