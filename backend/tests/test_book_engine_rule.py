"""A held lot is priced, and the book added up, in one place: book_core.py.

Two pages used to answer the same question with two models — RISK's delta of a
call read 27% under POSITIONS' until 2026-12-23 — because each computed its own.
A new greeks call or a new NAV sum fails here unless it is listed below with the
reason it is not the open book.
"""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FRONTEND = BACKEND.parent / "components" / "ceres"

_GREEKS = re.compile(r"\b(?:leg_greeks|compute_greeks)\(")
_NAV = re.compile(r"\b(?:nav|nlv|worth|net_worth|total_nav|nav_value)\s*=\s*[^=\n]*\+\s*(?:cash|\(cash|opt|stock|holdings)")
ALLOWED = {
    "book_core.py": "the engine's Python twin",
    "greeks.py": "defines compute_greeks, kept as the closed-form check the tests hold the engine to",
    "analytics/option_payoff.py": "defines leg_greeks",
    "margin.py": "the broker's net liquidation value, re-priced under stressed spots",
    "routers/fund.py": "unit pricing in Decimal: no value at all while a holding is unpriced",
}
_SKIP_DIRS = {"tests", "scripts", "__pycache__", "venv", ".venv", "backups", "cache", "native"}


def _hits():
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(BACKEND)
        if _SKIP_DIRS & set(rel.parts):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _GREEKS.search(line) or _NAV.search(line):
                yield rel.as_posix(), n, line.strip()


def test_no_second_model_or_second_nav():
    offenders = [f"{f}:{n}: {line}" for f, n, line in _hits() if f not in ALLOWED]
    assert not offenders, ("Read the lot from portfolio_options.open_option_positions and the totals from "
                           "book_core.value_book instead:\n" + "\n".join(offenders))


def test_the_allowed_list_is_not_stale():
    assert set(ALLOWED) == {f for f, _, _ in _hits()}


def test_the_pages_do_not_add_the_book_up():
    # What was deleted from TypeScript when the engine took it over (2026-12-23).
    gone = re.compile(r"\b(?:navBreakdown|bookLeverage|optionBookRisk|maxLossUsd|equityMarketValue)\b")
    found = [p.name for p in FRONTEND.rglob("*.ts*") if gone.search(p.read_text(encoding="utf-8"))]
    assert not found


def test_the_rule_sees_the_shapes_it_is_meant_to():
    for line in ("nav = total + cash_value + option_value", "worth = stock_sum + (cash or 0.0) + options"):
        assert _NAV.search(line), line
    assert not _NAV.search("nav = np.empty((n, H + 1))")
