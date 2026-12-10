"""Portfolio rotation map — weekly open-lot cost by bucket (pure, no DB)."""

from __future__ import annotations

from datetime import date

import portfolio_rotation as pr


def _t(symbol, entry, exit_=None, amount=100.0, market="US", win_loss=None, sector="X"):
    return {"symbol": symbol, "date_entry": entry, "date_exit": exit_, "amount": amount,
            "market": market, "win_loss": win_loss, "sector": sector}


def _build(trades, today=date(2026, 3, 6)):
    return pr.build_rotation(trades, pr.theme_of, lambda t: t["amount"], today=today,
                             order=pr.THEME_ORDER)


def test_theme_mapping_order_of_precedence():
    assert pr.theme_of({"symbol": "SNDK", "market": "US"}) == "MEMORY"
    assert pr.theme_of({"symbol": "DELTA", "market": "TH"}) == "POWER"  # symbol beats market
    assert pr.theme_of({"symbol": "AOT", "market": "TH"}) == "TH LEGACY"
    assert pr.theme_of({"symbol": "SOL-USD", "market": "CRYPTO"}) == "CRYPTO"
    assert pr.theme_of({"symbol": "ZZZZ", "market": "US"}) == "OTHER"
    # 2026-12-09: a Thai-listed memory DR is a memory bet, not legacy
    assert pr.theme_of({"symbol": "KIOXIA23", "market": "TH"}) == "MEMORY"


def test_every_theme_has_a_view_and_a_place():
    """A row on the chart is a view the owner holds: each theme says which one,
    sits in THEME_ORDER, and no symbol is filed under two themes."""
    assert set(pr.THEMES) | {"TH LEGACY", "OTHER"} == set(pr.THEME_ORDER)
    assert set(pr.THEME_ORDER) == set(pr.THEME_VIEWS)
    syms = [s for v in pr.THEMES.values() for s in v]
    assert len(syms) == len(set(syms))
    # hedges are split by view, not lumped
    assert pr.theme_of({"symbol": "GLD", "market": "US"}) == "GOLD"
    assert pr.theme_of({"symbol": "SGOV", "market": "US"}) == "T-BILLS"
    assert pr.theme_of({"symbol": "QID", "market": "US"}) == "SHORT NDX"
    assert pr.theme_of({"symbol": "VT", "market": "US"}) == "INDEX"


def test_sector_view_buckets_wrappers_by_exposure_and_speaks_gics():
    assert pr.sector_of({"symbol": "SKHU", "sector": "ETF - Leveraged"}) == "Information Technology"
    assert pr.sector_of({"symbol": "SGOV", "sector": "ETF"}) == "T-Bills"
    assert pr.sector_of({"symbol": "GC=F", "sector": "Materials"}) == "Gold"
    assert pr.sector_of({"symbol": "BH", "sector": "HELTH"}) == "Health Care"
    assert pr.sector_of({"symbol": "BH.BK", "sector": "Health Care"}) == "Health Care"
    assert pr.sector_of({"symbol": "XYZ", "sector": ""}) == "UNKNOWN"


def test_lot_counts_only_while_open():
    out = _build([_t("MU", "2026-01-05", "2026-01-21", amount=500)])
    mem = next(s for s in out["series"] if s["key"] == "MEMORY")
    by_week = dict(zip(out["weeks"], mem["values"]))
    assert by_week["2026-01-09"] == 500
    assert by_week["2026-01-16"] == 500
    assert by_week["2026-01-23"] == 0  # sold on the 21st
    assert mem["latest"] == 0 and mem["peak"] == 500


def test_last_week_is_today_and_total_is_sum():
    out = _build([_t("MU", "2026-01-05", amount=200), _t("GOOGL", "2026-01-05", amount=300)],
                 today=date(2026, 3, 4))
    assert out["weeks"][-1] == "2026-03-04"
    assert out["total"][-1] == 500
    assert [s["key"] for s in out["series"]] == ["PLATFORM", "MEMORY"]  # THEME_ORDER


def test_closed_without_exit_date_is_excluded():
    out = _build([_t("MU", "2026-01-05", win_loss="W"), _t("MU", "2026-01-05")])
    assert out["excluded"] == 1
    assert out["total"][-1] == 100


def test_markers_are_cuts_only():
    trades = [_t("INTC", "2026-01-02", "2026-02-10", amount=1000),
              _t("GOOGL", "2026-01-02", amount=200),
              _t("SNDK", "2026-02-18", amount=400)]
    out = _build(trades)
    assert [(m["kind"], m["label"]) for m in out["markers"]] == [("cut", "ลดพอร์ต −83%")]


def test_open_symbols_list_only_unclosed_lots():
    out = _build([_t("MU", "2026-01-05", "2026-01-20"), _t("SNDK", "2026-01-05")])
    mem = next(s for s in out["series"] if s["key"] == "MEMORY")
    assert mem["open_symbols"] == ["SNDK"]


def test_empty_book():
    out = _build([])
    assert out["weeks"] == [] and out["series"] == []


def test_leading_flat_run_is_trimmed():
    trades = [_t("AOT", "2025-01-01", market="TH", amount=1000),
              _t("MU", "2026-02-10", amount=100)]
    out = _build(trades)
    assert out["flat_since"] == "2025-01-03"
    assert out["weeks"][0] == "2026-02-06"  # one week before the first move
    assert out["total"][:2] == [1000, 1100]


# ── 2026-12-09 redesign: base apart, flows, switch, cut filter, options ──────

def test_base_lots_are_kept_apart_from_the_mix():
    out = pr.build_rotation(
        [_t("AOT", "2026-01-05", market="TH", amount=900), _t("MU", "2026-01-05", amount=100)],
        pr.theme_of, lambda t: t["amount"], today=date(2026, 3, 6),
        order=pr.THEME_ORDER, is_base=pr.is_legacy)
    assert out["base_key"] == "TH LEGACY"
    assert out["base"][-1] == 900
    assert [s["key"] for s in out["series"]] == ["MEMORY"]
    assert out["total"][-1] == 1000  # total still counts the base
    assert out["base_open_symbols"] == ["AOT"]


def test_flows_count_a_round_trip_inside_one_week():
    # Bought Tuesday, sold Thursday: never open at a week-end, still a flow.
    out = _build([_t("MU", "2026-01-05", amount=100), _t("SNDK", "2026-02-10", "2026-02-12", amount=400)])
    i = out["weeks"].index("2026-02-13")
    mem = next(s for s in out["series"] if s["key"] == "MEMORY")
    assert mem["values"][i] == 100
    assert mem["in"][i] == 400 and mem["out"][i] == 400
    assert out["flows"]["in"][i] == 400 and out["flows"]["out"][i] == 400


def test_switch_is_money_moved_between_buckets_only():
    trades = [_t("MU", "2026-01-05", "2026-02-11", amount=500),
              _t("SNDK", "2026-02-11", amount=500),   # MEMORY → MEMORY: no switch
              _t("GOOGL", "2026-01-05", "2026-02-25", amount=300),
              _t("SGOV", "2026-02-25", amount=200)]   # PLATFORM → HEDGE: 200 moved
    out = _build(trades)
    sw = dict(zip(out["weeks"], out["flows"]["switch"]))
    assert sw["2026-02-13"] == 0
    assert sw["2026-02-27"] == 200


def test_cut_on_a_tiny_book_is_not_marked():
    trades = [_t("MU", "2026-01-05", "2026-01-14", amount=10),        # −100% of a tiny book
              _t("GOOGL", "2026-01-20", "2026-02-18", amount=1000),
              _t("SNDK", "2026-01-20", amount=200)]
    out = _build(trades)
    assert [(m["date"], m["pct"]) for m in out["markers"]] == [("2026-02-20", 83)]


def test_option_lane_buckets_by_week():
    weeks = ["2026-01-09", "2026-01-16", "2026-01-23"]
    lane = pr.option_lane(weeks, [
        {"date": "2026-01-12", "kind": "open", "key": "COMPUTE", "underlying": "INTC",
         "premium": 120.0, "delta_notional": 900.0},
        {"date": "2026-01-14", "kind": "close", "key": "COMPUTE", "underlying": "INTC", "realized": 30.0},
        {"date": "2026-01-20", "kind": "open", "key": "MEMORY", "underlying": "SNDK", "premium": -50.0},
        {"date": "2026-01-21", "kind": "close", "key": "MEMORY", "underlying": "SNDK", "realized": None},
        {"date": "2025-06-01", "kind": "open", "key": "X", "underlying": "X", "premium": 1.0},
    ])
    assert lane["premium_paid"] == [0, 120, 0]
    assert lane["premium_received"] == [0, 0, 50]
    assert lane["realized"] == [0, 30, 0]
    assert lane["delta_notional"] == [0, 900, 0] and lane["delta_known"] == [0, 1, 0]
    assert lane["opens"] == [0, 1, 1] and lane["closes"] == [0, 1, 1]
    assert lane["keys"][1] == ["COMPUTE"] and lane["underlyings"][2] == ["SNDK"]
    assert lane["outside"] == 1
