"""How an option may be exercised is a term of its contract: told from the root when the
contract is recorded, stored with it, and what a held lot is priced by."""
import asyncio
import importlib

import pytest

import option_contract as oc


@pytest.mark.parametrize("symbol,style", [
    ("SPX", "european"), ("SPXW", "european"), ("spxw ", "european"), ("^SPX", "european"), ("^VIX", "european"),
    ("NDXP", "european"), ("XEO", "european"), ("OEX", "american"), ("^OEX", "american"),
    ("SPY", "american"), ("QQQ", "american"), ("BRK-B", "american"),
])
def test_the_style_of_a_root(symbol, style):
    assert oc.exercise_style(symbol) == style


def test_an_index_root_is_read_from_its_index_on_yahoo():
    assert (oc.yahoo_symbol("SPXW"), oc.yahoo_symbol("^SPX"), oc.yahoo_symbol("spy")) == ("^SPX", "^SPX", "SPY")
    # SPX and SPXW share the chain and, on a third Friday, the date.
    assert oc.in_series("SPX", "SPX270115C05000000") and not oc.in_series("SPX", "SPXW270115C05000000")
    assert oc.in_series("^SPX", "SPXW270115C05000000") and oc.in_series("SPY", "SPY1270115C00500000")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "book.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    start(db)
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('t','Test','USD')")
    return db


def start(db):
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()


def fill(underlying):
    return dict(account_id="t", underlying=underlying, expiry="2027-01-15", strike=100, option_type="call",
                action="OPEN", side="BUY", quantity=1, price=1.0, trade_date="2026-12-22", fee_items=[])


def test_a_booked_contract_keeps_its_style(db):
    import option_fills
    importlib.reload(option_fills)
    with db.get_db() as conn:
        for u in ("SPXW", "XYZ"):
            option_fills.book(conn, fill(u))
        rows = conn.execute("SELECT underlying, exercise_style FROM v_option_open_lots ORDER BY 1").fetchall()
    assert [tuple(r) for r in rows] == [("SPXW", "european"), ("XYZ", "american")]


def test_a_row_without_one_is_filled_at_start_and_not_sent_as_an_edit(db):
    import option_fills
    importlib.reload(option_fills)
    with db.get_db() as conn:
        option_fills.book(conn, fill("SPX"))
        conn.execute("UPDATE option_contracts SET exercise_style = NULL")
    q = "SELECT exercise_style, updated_at FROM option_contracts"
    with db.get_db() as conn:
        style, stamp = conn.execute(q).fetchone()
        assert style is None
        audits = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
    start(db)
    with db.get_db() as conn:
        assert tuple(conn.execute(q).fetchone()) == ("european", stamp)
        assert conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == audits


def lot(**kw):
    return {"underlying": "XYZ", "expiry": "2099-01-16", "strike": 100.0, "option_type": "call",
            "quantity": 1, "entry_price": 5.0, "multiplier": 100, "currency": "USD", **kw}


def test_the_stored_style_decides_the_model(monkeypatch):
    import portfolio_options as po
    from analytics.option_payoff import LegPricing
    asked = []

    def tree(u, e):
        asked.append(u)
        return LegPricing(model="crr_american", rate=0.04, time_years=1.0, steps=30), {("call", 100.0): 0.3}, None
    monkeypatch.setattr(po, "american_inputs", tree)
    monkeypatch.setattr(po, "underlying_spot", lambda u: 100.0)
    monkeypatch.setattr(po, "_chain_rows", lambda u, e: {("call", 100.0): {"last": 5, "bid": 4.9, "ask": 5.1, "iv": 0.3}})
    out = po.value_option_rows([lot(exercise_style="american"), lot(underlying="AAA", exercise_style="european"),
                                lot(underlying="SPXW", exercise_style=None)], "USD")
    assert [o["greeks_model"] for o in out] == ["crr_american", "black_scholes", "black_scholes"]
    assert asked == ["XYZ"]


# ── the market state frozen at a fill ─────────────────────────────────────────

@pytest.fixture()
def fills(db, monkeypatch):
    from routers import options
    monkeypatch.setattr(options, "get_db", db.get_db)
    import option_fills
    importlib.reload(option_fills)
    with db.get_db() as conn:
        tid = option_fills.book(conn, fill("XYZ"))["trade_id"]

    def capture():
        source = asyncio.run(options._capture_trade_greeks(tid, "XYZ", "2027-01-15", 100.0, "call"))
        with db.get_db() as conn:
            row = conn.execute("SELECT * FROM option_trade_greeks WHERE trade_id = ?", (tid,)).fetchone()
            assert conn.execute("SELECT COUNT(*) FROM option_trades").fetchone()[0] == 1
        assert row["source"] == source
        return row
    return options, capture


def test_a_fill_keeps_what_the_book_engine_says(fills, monkeypatch):
    options, capture = fills
    priced = {"spot": 101.0, "implied_volatility": 0.31, "delta": 0.52, "gamma": 0.03, "theta": -0.05,
              "vega": 0.11, "rho": 0.03}
    monkeypatch.setattr(options, "value_option_rows", lambda rows, base: [{**rows[0], **priced}])
    row = capture()
    assert row["source"] == "live" and row["iv"] == 0.31
    assert {k: row[k] for k in ("spot", "delta", "gamma", "theta", "vega", "rho")} == \
        {k: v for k, v in priced.items() if k != "implied_volatility"}


def test_no_market_never_loses_the_fill(fills, monkeypatch):
    options, capture = fills

    def down(rows, base):
        raise RuntimeError("vendor down")
    monkeypatch.setattr(options, "value_option_rows", down)
    row = capture()
    assert row["source"] == "unavailable" and row["delta"] is None and row["spot"] is None


def test_an_expired_contract_has_no_market_state(fills, monkeypatch):
    options, capture = fills
    monkeypatch.setattr(options, "value_option_rows", lambda rows, base: [
        {"spot": 90.0, "implied_volatility": None, "delta": 0.0, "gamma": None, "theta": None, "vega": None, "rho": None}])
    row = capture()
    assert row["source"] == "unavailable" and row["delta"] is None and row["spot"] == 90.0


def test_the_page_is_told_the_style_and_the_rate(monkeypatch):
    from routers import options
    monkeypatch.setattr(options, "_chain", lambda s, e, saved: {"expiry": "2027-01-15"})
    out = options.option_terms("^spx")
    assert (out["symbol"], out["exercise"]) == ("^SPX", "european")
    assert out["rate"]["quoted"] == 0.0425 and out["rate"]["continuous"] < 0.0425
    # A saved day answers with the rate kept with it.
    monkeypatch.setattr(options.chain_source, "as_of", lambda chain: object())
    monkeypatch.setattr(options, "_saved_inputs", lambda s, saved: {"rate": {"rate": 0.03, "source": "then", "as_of": "d"}})
    assert options.option_terms("SPY", "2026-12-17")["rate"]["quoted"] == 0.03
