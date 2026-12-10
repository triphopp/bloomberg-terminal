"""config.INDEX_PROXY must equal INDEX_PROXY in components/ceres/lib/index-proxy.ts
(CHECK resolves on the backend, OPT on the page — one map, two copies)."""

import re
from pathlib import Path

from config import INDEX_PROXY
from routers.prebuy_check import applicable, resolve

TS = Path(__file__).resolve().parents[2] / "components" / "ceres" / "lib" / "index-proxy.ts"


def _ts_map() -> dict[str, str]:
    src = TS.read_text(encoding="utf-8")
    body = src.split("INDEX_PROXY", 1)[1].split("};", 1)[0]
    return dict(re.findall(r'"([^"]+)":\s*"([^"]+)"', body))


def test_twins_equal():
    assert _ts_map() == INDEX_PROXY


def test_resolve():
    assert resolve("^gspc") == ("SPY", "^GSPC")
    assert resolve("ES=F") == ("SPY", "ES=F")
    assert resolve("AAPL") == ("AAPL", None)
    assert resolve("^VIX") == ("^VIX", None)


def test_proxied_index_is_checked_fx_is_not():
    assert applicable(resolve("^GSPC")[0])
    assert applicable(resolve("EURUSD=X")[0])    # FXE
    assert applicable(resolve("BTC-USD")[0])     # IBIT
    assert not applicable(resolve("JPY=X")[0])   # FXY moves against USD/JPY — no proxy
    assert not applicable(resolve("SOL-USD")[0])
    assert not applicable(resolve("^VIX")[0])
