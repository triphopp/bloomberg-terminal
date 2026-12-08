"""Write a golden fixture for backend/native/bt_core from the Python code itself.

bt_core (Rust) ports portfolio_currency.py and the NAV rebuild of
scripts/backfill_nav.py. This script runs the PYTHON functions on a set of
inputs and writes inputs + Python's outputs to JSON; `cargo test` in bt_core
replays the same inputs and must give the same numbers, bit for bit.

Nothing touches the network or the real database:
  * the DB is copied first (SQLite backup API, read-only on the source) and
    PORTFOLIO_DB points at the copy before any backend module is imported;
  * the live USD/THB fallback is pinned (LIVE_USD_THB) and the lazy FX
    history fetch is disabled, so a missing dated rate falls back the same
    way on both sides;
  * closes are synthetic and deterministic — the test checks the code, not
    the market, so real prices are not needed.

Usage (from backend/):
    python scripts/export_core_golden.py --synthetic   # committed fixture, made-up lots
    python scripts/export_core_golden.py               # real lots from portfolio.db → *.local.json (gitignored)
then:
    cd native/bt_core && cargo test
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FIXTURES = BACKEND / "native" / "bt_core" / "tests" / "fixtures"
LIVE_USD_THB = 34.25  # pinned fail-soft rate, written into the fixture for Rust too

LOT_TEXT = ("currency", "market", "resolved_symbol", "acc_currency",
            "date_entry", "date_exit", "win_loss")
LOT_NUM = ("volume", "price_entry", "amount", "fee_entry", "pnl_amount",
           "exchange_rate", "exit_exchange_rate")


def _snapshot(src: Path, dst: Path) -> None:
    s = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)  # db-ok: read-only source of the copy
    d = sqlite3.connect(str(dst))  # db-ok: private scratch copy
    s.backup(d)
    d.close()
    s.close()


def _num(v):
    if v is None or v == "":
        return None
    f = float(v)
    if math.isnan(f):
        return None
    return f


def _f(v) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _business_days(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _synthetic_closes(symbols: dict[str, float], days: list[date], gaps: dict[str, set[int]]):
    """price_k(i) = base × (1 + 0.02 sin(0.37 i + k)), 4 dp; NaN on gap days."""
    import pandas as pd

    data = {}
    for k, (sym, base) in enumerate(sorted(symbols.items())):
        col = []
        for i, _ in enumerate(days):
            if i in gaps.get(sym, ()):
                col.append(float("nan"))
            else:
                col.append(round(base * (1 + 0.02 * math.sin(0.37 * i + k)), 4))
        data[sym] = col
    return pd.DataFrame(data, index=days)


def _synthetic_lots() -> tuple[dict, list[dict]]:
    """Made-up lots that walk every branch the port has to match."""
    accounts = {"syn_th": {"id": "syn_th", "currency": "THB"},
                "syn_us": {"id": "syn_us", "currency": "USD"}}

    def t(i, acc, sym, **kw):
        row = {"id": f"syn-{i:02d}", "account_id": acc, "symbol": sym,
               "acc_currency": accounts[acc]["currency"], "win_loss": "P",
               "volume": 10.0, "price_entry": 100.0, "exchange_rate": 1.0}
        row.update(kw)
        for k in LOT_TEXT + LOT_NUM:
            row.setdefault(k, None)
        return row

    lots = [
        t(1, "syn_th", "PTT", resolved_symbol="PTT.BK", currency="THB", date_entry="2026-01-05",
          price_entry=34.5, volume=1000.0, fee_entry=25.7),
        t(2, "syn_us", "NVDA", resolved_symbol="NVDA", currency="USD", date_entry="2026-01-06",
          price_entry=140.0, volume=5.0, exchange_rate=32.1, fee_entry=1.2),
        # closed; no exit rate → dated lookup at exit
        t(3, "syn_us", "AAPL", resolved_symbol="AAPL", currency="USD", date_entry="2026-01-07",
          date_exit="2026-02-10", win_loss="W", price_entry=230.0, volume=3.0, pnl_amount=120.5,
          exchange_rate=0.0),
        # entry before the trimmed FX table → live fallback; stored exit rate
        t(4, "syn_us", "MSFT", resolved_symbol="MSFT", currency="USD", date_entry="2025-11-03",
          date_exit="2026-03-02", win_loss="L", price_entry=410.0, volume=2.0, pnl_amount=-40.0,
          exchange_rate=0.9, exit_exchange_rate=33.0),
        # NULL currency, inferred THB from .BK
        t(5, "syn_th", "SCB", resolved_symbol="SCB.BK", date_entry="2026-01-12 10:30:00",
          price_entry=120.0, volume=200.0, amount=24100.0),
        # NULL currency, inferred from the dash quote
        t(6, "syn_us", "BTC", resolved_symbol="BTC-USD", date_entry="2026-01-20",
          price_entry=95000.0, volume=0.05),
        # USDT: converted as USD, but valued at rate 1.0 in the replay
        t(7, "syn_us", "ETH", resolved_symbol="ETH-USD", currency="USDT", date_entry="2026-01-21",
          price_entry=3300.0, volume=0.4),
        # option symbol: never held in NAV, but its fee and realized count
        t(8, "syn_us", "PUT_NVDA_20260320_120", resolved_symbol="NVDA", currency="USD",
          date_entry="2026-01-08", date_exit="2026-02-02", win_loss="W", price_entry=3.1,
          volume=100.0, pnl_amount=55.0, fee_entry=0.65),
        # no entry date: never held, never charged
        t(9, "syn_th", "KBANK", resolved_symbol="KBANK.BK", currency="THB", date_entry="",
          price_entry=150.0, volume=100.0, fee_entry=10.0),
        # no close at all → carried at cost, reported unpriced
        t(10, "syn_th", "NOPRICE", resolved_symbol="NOPRICE.BK", currency="THB",
          date_entry="2026-01-09", price_entry=10.0, volume=50.0),
        # gap in closes and first days before its first close
        t(11, "syn_us", "TSLA", resolved_symbol="TSLA", market="US", date_entry="2026-01-05",
          price_entry=400.0, volume=1.0),
        # flagged closed but empty exit: not realized, held to the end
        t(12, "syn_th", "AOT", resolved_symbol="AOT.BK", currency="THB", date_entry="2026-01-15",
          date_exit="", win_loss="W", price_entry=60.0, volume=300.0, pnl_amount=999.0),
        # amount of zero falls through to price × volume
        t(13, "syn_th", "CPALL", resolved_symbol="CPALL.BK", currency="THB",
          date_entry="2026-02-03", date_exit="2026-03-10", win_loss="W", amount=0.0,
          price_entry=55.0, volume=400.0, pnl_amount=1200.0, fee_entry=0.0),
    ]
    return accounts, lots


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(BACKEND / "portfolio.db"))
    ap.add_argument("--synthetic", action="store_true",
                    help="made-up lots and a trimmed public FX table (safe to commit)")
    ap.add_argument("--out", help="default: tests/fixtures/golden.{synthetic|local}.json")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="bt_core_golden_"))
    try:
        copy = tmp / "golden.db"
        _snapshot(Path(args.db), copy)
        if args.synthetic:
            with sqlite3.connect(str(copy)) as c:  # db-ok: private scratch copy
                c.execute("DELETE FROM fx_rates WHERE date < '2025-12-01' OR date > '2026-04-30'")
        os.environ["PORTFOLIO_DB"] = str(copy)
        sys.path.insert(0, str(BACKEND))

        import pandas as pd  # noqa: F401  (build() needs it)
        import portfolio_currency as pc

        pc.live_usd_thb = lambda: LIVE_USD_THB
        pc._ensure_history_once = lambda conn=None: None

        from routers.portfolio_v2 import _trade_yf_symbol
        from scripts.backfill_nav import build, trading_days
        from db import connect

        conn = connect(readonly=True)
        if args.synthetic:
            accounts, trades = _synthetic_lots()
            start, end = "2025-12-15", "2026-03-31"
        else:
            from scripts.backfill_nav import load
            accounts, trades = load(conn)
            firsts = sorted(str(t.get("date_entry") or "")[:10] for t in trades if t.get("date_entry"))
            start = max(firsts[0], "2025-01-01") if firsts else "2026-01-01"
            end = date.today().isoformat()
        fx_rows = [(r["date"], r["base"], r["quote"], r["rate"]) for r in conn.execute(
            "SELECT date, base, quote, rate FROM fx_rates ORDER BY base, quote, date")]
        conn.close()

        # Synthetic closes for every held provider symbol except the "no price" ones.
        ysym = {t["id"]: _trade_yf_symbol(t) for t in trades}
        bases: dict[str, float] = {}
        for t in trades:
            s = ysym[t["id"]]
            if not s or s.startswith("NOPRICE") or str(t["symbol"]).upper().startswith(("PUT_", "CALL_")):
                continue
            bases.setdefault(s, _f(t.get("price_entry")) or 100.0)
        d0 = date.fromisoformat(start) - timedelta(days=10)
        cdays = _business_days(d0, date.fromisoformat(end))
        syms = sorted(bases)
        gaps = {s: {i for i in range(len(cdays)) if (i + 3 * k) % 23 == 0} for k, s in enumerate(syms)}
        if "TSLA" in gaps:
            gaps["TSLA"] |= set(range(0, 30))  # no close until after its entry
        closes = _synthetic_closes(bases, cdays, gaps)
        import pandas as pd
        usd_vals = {}
        by_date = {d: r for d, b, q, r in fx_rows if b == "USD" and q == "THB"}
        for i, d in enumerate(cdays):
            if i < 5 or i % 17 == 0:
                continue  # leading gap exercises bfill, holes exercise ffill
            usd_vals[d] = by_date.get(d.isoformat(), LIVE_USD_THB + 0.01 * (i % 7))
        fx_close = pd.Series(usd_vals, dtype="float64")

        days = trading_days(start, end, closes)
        rows, unpriced = build(accounts, trades, closes, fx_close, days)

        per_lot = []
        for t in trades:
            native = _f(t.get("amount")) or _f(t.get("price_entry")) * _f(t.get("volume"))
            e = {"id": str(t["id"]), "currency": pc.trade_currency(t)}
            for rc in ("THB", "USD"):
                e[f"entry_{rc}"] = pc.trade_value_in_report(t, native, rc, when="entry")
                e[f"exit_{rc}"] = pc.trade_value_in_report(t, native, rc, when="exit")
                e[f"live_{rc}"] = pc.trade_value_in_report(t, native, rc, when="live")
                e[f"realized_{rc}"] = pc.realized_pnl_in_report(t, rc)
                e[f"fee_{rc}"] = pc.entry_fee_in_report(t, rc)
                e[f"economic_{rc}"] = pc.realized_economic_pnl_in_report(t, rc)
            per_lot.append(e)

        lots = []
        for t in trades:
            lot = {"id": str(t["id"]), "account_id": t["account_id"], "symbol": str(t["symbol"]),
                   "yf_symbol": ysym[t["id"]]}
            for k in LOT_TEXT:
                v = t.get(k)
                lot[k] = None if v is None else str(v)
            for k in LOT_NUM:
                lot[k] = _num(t.get(k))
            lots.append(lot)

        def series(s):
            return [[d.isoformat(), None if pd.isna(v) else float(v)] for d, v in s.items()]

        fixture = {
            "name": "synthetic" if args.synthetic else "local",
            "live_usd_thb": LIVE_USD_THB,
            "fx_rows": [list(r) for r in fx_rows],
            "accounts": list(accounts),
            "lots": lots,
            "closes": {c: series(closes[c]) for c in closes.columns},
            "usd_thb_close": series(fx_close),
            "start": start,
            "end": end,
            "expected": {
                "per_lot": per_lot,
                "days": days,
                "rows": [list(r) for r in rows],
                "unpriced": {k: sorted(v) for k, v in sorted(unpriced.items())},
            },
        }
        out = Path(args.out) if args.out else FIXTURES / f"golden.{fixture['name']}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(fixture, allow_nan=False, indent=1), encoding="utf-8")
        print(f"{out}: {len(lots)} lots, {len(days)} days, {len(rows)} NAV rows, "
              f"{len(unpriced)} unpriced keys")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
