"""FX revaluation of foreign-currency cash in the THB NAV (cash_fx.revaluation)."""
import sqlite3

import cash_fx

RATES = {
    "2026-10-29": 33.687,
    "2026-10-30": 33.70,
    # 10-31 / 11-01 weekend: the lookup returns Friday's rate
    "2026-11-02": 33.90,
    "2026-11-26": 34.036,
}


def rate_of(ccy, day):
    assert ccy == "USD"
    known = [d for d in RATES if d <= day]
    return RATES[max(known)] if known else None


def test_all_cash_book_earns_the_fx_move():
    # $24,024 sitting in USD wallets from 10-29 → 11-26 (the flat Dime month).
    ev = [("dime/USD", "USD", "2026-10-29", 21581.77), ("dime/FCD", "USD", "2026-10-29", 2442.40)]
    out = cash_fx.revaluation(ev, ["2026-10-29", "2026-11-26"], rate_of)
    assert out["2026-10-29"] == 0.0
    assert abs(out["2026-11-26"] - 24024.17 * (34.036 - 33.687)) < 0.02


def test_event_earns_from_its_own_day_only():
    ev = [("a/USD", "USD", "2026-10-29", 1000.0), ("a/USD", "USD", "2026-11-02", 500.0)]
    out = cash_fx.revaluation(ev, ["2026-10-30", "2026-11-02", "2026-11-26"], rate_of)
    assert abs(out["2026-10-30"] - 1000 * (33.70 - 33.687)) < 1e-6
    # 11-02: the 1,000 earns the 33.70 → 33.90 move; the 500 booked that day does not.
    assert abs(out["2026-11-02"] - 1000 * (33.90 - 33.687)) < 0.01
    assert abs(out["2026-11-26"] - (1000 * (34.036 - 33.687) + 500 * (34.036 - 33.90))) < 0.01


def test_thb_events_and_days_before_the_ledger_add_nothing():
    ev = [("d/SAVE", "THB", "2026-10-29", 8408.09), ("d/USD", "USD", "2026-10-30", 100.0)]
    out = cash_fx.revaluation(ev, ["2026-10-01", "2026-10-29", "2026-10-30"], rate_of)
    assert out == {"2026-10-01": 0.0, "2026-10-29": 0.0, "2026-10-30": 0.0}


def test_negative_balance_loses_when_the_dollar_rises():
    ev = [("d/USD", "USD", "2026-10-29", -100.0)]
    out = cash_fx.revaluation(ev, ["2026-11-26"], rate_of)
    assert out["2026-11-26"] < 0


def test_unknown_rate_moves_nothing():
    ev = [("d/EUR", "EUR", "2026-10-29", 100.0)]
    out = cash_fx.revaluation(ev, ["2026-11-26"], lambda c, d: None)
    assert out["2026-11-26"] == 0.0


def test_no_events_or_no_days():
    assert cash_fx.revaluation([], ["2026-11-26"], rate_of) == {"2026-11-26": 0.0}
    assert cash_fx.revaluation([("a/USD", "USD", "2026-10-29", 1.0)], [], rate_of) == {}


def test_only_ledger_mode_accounts_are_read():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """CREATE TABLE portfolio_accounts (id TEXT, ledger_mode TEXT);
           CREATE TABLE ledger_events (account_id TEXT, wallet TEXT, currency TEXT,
                                       book_date TEXT, net_cash REAL);
           INSERT INTO portfolio_accounts VALUES ('dime', 'SHADOW'), ('old', 'LEGACY');
           INSERT INTO ledger_events VALUES ('dime', 'USD', 'USD', '2026-10-29', 10),
                                            ('dime', 'SAVE', 'THB', '2026-10-29', 99),
                                            ('old', 'USD', 'USD', '2026-10-29', 50);"""
    )
    assert cash_fx.ledger_events(conn, ["dime", "old"]) == [("dime/USD", "USD", "2026-10-29", 10.0)]
    assert cash_fx.ledger_events(conn, ["old"]) == []


def test_unreadable_ledger_gives_zeros():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    assert cash_fx.nav_revaluation(conn, ["dime"], ["2026-11-26"]) == {"2026-11-26": 0.0}


def test_live_revaluation_uses_the_live_rate_and_only_in_thb(monkeypatch):
    import portfolio_currency

    monkeypatch.setattr(portfolio_currency, "fx_rate", lambda a, b, date=None, conn=None: rate_of(a, date))
    monkeypatch.setattr(cash_fx, "ledger_events",
                        lambda conn, ids: [("dime/USD", "USD", "2026-10-29", 1000.0)] if "dime" in ids else [])
    out = cash_fx.live_revaluation(None, ["dime", "old"], "THB", 34.10, today="2026-11-26")
    # 34.10 is the rate the holdings are valued at, not the stored 34.036.
    assert out == {"dime": round(1000 * (34.10 - 33.687), 2), "old": 0.0}
    assert cash_fx.live_revaluation(None, ["dime"], "USD", 34.10, today="2026-11-26") == {"dime": 0.0}
