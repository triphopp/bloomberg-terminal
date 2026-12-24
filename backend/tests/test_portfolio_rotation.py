"""Portfolio rotation map — weekly open-lot cost by bucket (pure, no DB)."""

from __future__ import annotations

from datetime import date

import portfolio_rotation as pr


def _t(symbol, entry, exit_=None, amount=100.0, market="US", win_loss=None, sector="X"):
    return {"symbol": symbol, "date_entry": entry, "date_exit": exit_, "amount": amount,
            "market": market, "win_loss": win_loss, "sector": sector}


# A list as the user would keep it. The code itself names no symbol.
DOC = {
    "themes": [{"name": n, "view": ""} for n in ("PLATFORM", "COMPUTE", "MEMORY", "HEDGE")],
    "symbols": {"GOOGL": "PLATFORM", "INTC": "COMPUTE", "MU": "MEMORY", "SNDK": "MEMORY",
                "SGOV": "HEDGE", "AOT": "TH LEGACY", "DELTA": "COMPUTE"},
    "sectors": {"SKHU": "Information Technology", "SGOV": "T-Bills"},
}
ORDER = ["TH LEGACY", "PLATFORM", "COMPUTE", "MEMORY", "HEDGE", "OTHER"]


def _theme(t):
    return pr.theme_of(t, DOC)


def _build(trades, today=date(2026, 3, 6)):
    return pr.build_rotation(trades, _theme, lambda t: t["amount"], today=today, order=ORDER)


def test_a_theme_is_what_the_user_said_and_nothing_else():
    assert _theme({"symbol": "SNDK", "market": "US"}) == "MEMORY"
    assert _theme({"symbol": "aot.bk", "market": "TH"}) == "TH LEGACY"
    # A new Thai stock is not legacy, and a coin is not a theme, until the user says so.
    for market in ("US", "TH", "CRYPTO"):
        assert _theme({"symbol": "ZZZZ", "market": market}) == "OTHER"


def test_sector_view_takes_the_users_word_for_a_wrapper_and_speaks_gics():
    def sector(**t):
        return pr.sector_of(t, DOC)
    assert sector(symbol="SKHU", sector="ETF - Leveraged") == "Information Technology"
    assert sector(symbol="SGOV", sector="ETF") == "T-Bills"
    assert sector(symbol="BH.BK", sector="HELTH") == "Health Care"
    assert sector(symbol="NEWETF", sector="ETF") == "ETF"
    assert sector(symbol="XYZ", sector="") == "UNKNOWN"


def test_placements_put_what_is_held_and_unplaced_first():
    rows = pr.placements({"MU": "MEMORY", "NEW": "OTHER", "OLD": "OTHER", "INTC": "COMPUTE"},
                         {"MU", "NEW"}, "theme", DOC)
    assert [(r["symbol"], r["placed"], r["open"]) for r in rows] == [
        ("NEW", False, True), ("MU", True, True), ("OLD", False, False), ("INTC", True, False)]


def test_sector_placements_list_wrappers_only():
    rows = pr.placements({"NEWETF": "ETF", "SKHU": "Information Technology", "MU": "Information Technology"},
                         {"NEWETF", "SKHU", "MU"}, "sector", DOC)
    assert [(r["symbol"], r["placed"]) for r in rows] == [("NEWETF", False), ("SKHU", True)]


def test_choices_are_the_users_themes_or_gics_plus_their_own_labels():
    assert pr.choices("theme", DOC) == ["TH LEGACY", "PLATFORM", "COMPUTE", "MEMORY", "HEDGE"]
    sectors = pr.choices("sector", DOC)
    assert "Health Care" in sectors and sectors[-1] == "T-Bills" and len(sectors) == len(set(sectors))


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
    assert [(m["kind"], m["label"]) for m in out["markers"]] == [("cut", "ลดพอร์ต −83.33%")]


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
        _theme, lambda t: t["amount"], today=date(2026, 3, 6),
        order=ORDER, is_base=lambda t: pr.is_legacy(t, DOC))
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
    assert [(m["date"], m["pct"]) for m in out["markers"]] == [("2026-02-20", 83.33)]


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
