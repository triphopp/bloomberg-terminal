"""risk_free.py: one short rate per currency, and nobody holding another."""
import math
import re
from pathlib import Path

import pytest

import risk_free

ROOT = Path(__file__).resolve().parent.parent.parent
_FRED, _TBILL = risk_free.from_fred, risk_free.from_tbill   # conftest stubs both


def _fred(monkeypatch, rows):
    monkeypatch.setattr(risk_free, "from_fred", _FRED)
    monkeypatch.setattr("routers.global_yields._fred_fetch", lambda series, limit=10, obs_start=None: rows)


def test_the_rate_is_the_currency_s_own(monkeypatch):
    monkeypatch.setattr("routers.bot.get_policy_rate", lambda: {"rate": 1.75, "effective_datetime": "2026-06-24"})
    _fred(monkeypatch, [{"date": "2026-08-13", "value": 4.25}])
    thb, usd = risk_free.short_rate("THB"), risk_free.short_rate("USD")
    assert (thb["rate"], thb["currency"]) == (pytest.approx(0.0175), "THB") and "BOT" in thb["source"]
    assert (usd["rate"], usd["series"], usd["as_of"]) == (pytest.approx(0.0425), "DGS3MO", "2026-08-13")


def test_it_falls_back_without_hiding_it(monkeypatch):
    """A silent default is worse than a stated one — the source says so."""
    def boom(*a, **k):
        raise RuntimeError("provider down")
    monkeypatch.setattr("routers.bot.get_policy_rate", boom)
    out = risk_free.short_rate("THB")
    assert out["rate"] == risk_free.FALLBACK["THB"] and out["series"] is None and "fallback" in out["source"]


def test_a_fallback_is_asked_again_sooner_than_a_real_rate(monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr("cache.time.time", lambda: clock[0])
    assert risk_free.short_rate()["series"] is None
    _fred(monkeypatch, [{"date": "2026-12-22", "value": 3.6}])
    assert risk_free.short_rate()["series"] is None           # an outage is not asked every call
    clock[0] += risk_free.FALLBACK_TTL_S + 1
    assert risk_free.short_rate()["rate"] == pytest.approx(0.036)
    _fred(monkeypatch, [{"date": "2026-12-23", "value": 9.9}])
    clock[0] += risk_free.FALLBACK_TTL_S + 1
    assert risk_free.short_rate()["rate"] == pytest.approx(0.036)


def test_options_get_it_continuously_compounded():
    assert risk_free.continuous({"rate": 0.05}) == pytest.approx(math.log(1.05))
    assert risk_free.continuous() == pytest.approx(math.log1p(risk_free.FALLBACK["USD"]))


#: A short rate written down: `r = 0.05`, `_RF_ANNUAL = 0.043`, `risk_free: float = 0.0525`.
_LITERAL = re.compile(
    r"\b(?:_?RISK_FREE\w*|_?RF_\w+|RATE|risk_?free\w*|r|rf|rate)\s*(?::\s*(?:float|number)\s*)?=\s*0\.0[1-9]\d*\b", re.I)
ALLOWED = {
    "analytics/dcf.py": "the 10-year yield, a discount rate for cash flows years away",
}
_SKIP = {"tests", "__tests__", "scripts", "__pycache__", "venv", ".venv", "backups", "cache", "native", "node_modules"}


def _hits():
    for base, kinds in ((ROOT / "backend", ("*.py",)), (ROOT / "components" / "ceres", ("*.ts", "*.tsx"))):
        for path in sorted(p for k in kinds for p in base.rglob(k)):
            rel = path.relative_to(base)
            if _SKIP & set(rel.parts):
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if _LITERAL.search(line):
                    yield rel.as_posix(), f"{rel.as_posix()}:{n}: {line.strip()}"


def test_nobody_else_writes_a_short_rate_down():
    hits = list(_hits())
    offenders = [line for f, line in hits if f not in ALLOWED]
    assert not offenders, "Read risk_free.py (the page: useOptionTerms) instead:\n" + "\n".join(offenders)
    assert {f for f, _ in hits} == set(ALLOWED), "the allowed list is stale"


def test_the_rule_sees_the_shapes_it_replaced():
    for line in ("  const r = 0.05;", "sigma: number, r = 0.05) {", "_RISK_FREE_RATE = 0.0525", "RATE = 0.04  # x",
                 "_RF_ANNUAL = 0.043", "    risk_free: float = 0.0525,"):
        assert _LITERAL.search(line), line
