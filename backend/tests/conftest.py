"""
Shared pytest configuration and fixtures for backend tests.
Run all tests: cd backend && python -m pytest tests/ -v
Run specific:  cd backend && python -m pytest tests/test_greeks.py -v
"""
import sys
import os

# Ensure backend/ is on path for all tests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# No test may reach the real cloud folder. SYNC_AUTODETECT finds the machine's
# Google Drive, and the sync worker a TestClient starts outlives its test: it
# kept pulling the real cloud into whichever temp DB was current and pushing
# the result as this machine's device — two test trades reached the Mac on
# 2026-09-27. Set before config is imported (load_dotenv never overrides);
# sync tests opt back in with their own temp SYNC_DIR via monkeypatch.
os.environ["SYNC_ENABLED"] = "false"
os.environ["SYNC_AUTODETECT"] = "false"
os.environ["SYNC_DIR"] = ""  # empty, not unset: backend/.env sets it and would fill a gap
# The monthly fact-sheet builder (main.py starts it) must not write a real PDF during a long run.
os.environ["FACT_SHEET_AUTO"] = "0"
# Op-log mode turns the snapshot sync off (sync.config.enabled), so a machine
# whose backend/.env sets OPLOG_ENABLED=true failed every sync test with
# status "disabled". Tests that want op-log mode set it themselves.
os.environ["OPLOG_ENABLED"] = "false"
# The SIP archive (sip_archive.py) starts with `import main` and would file GEX and pull
# Alpaca into the real backend/cache a minute later. Tests drive it by hand.
os.environ["SIP_ARCHIVE"] = "off"
# Same for the news archive (news_archive.py): every NEWS test would write headlines
# into the real backend/cache/news-tone. tests/test_news_archive.py turns it on.
os.environ["NEWS_ARCHIVE"] = "off"
os.environ["RS_RATING"] = "off"
# No test reads the real themes or sends a headline to the model (macro_themes.py, theme_labels.py).
os.environ["MACRO_THEMES"] = "off"
# Nor an earnings release (earnings_briefs.py).
os.environ["EARNINGS_BRIEF"] = "off"
# No test files an option chain on this machine or the Drive (chain_store.py).
os.environ["OPTIONS_CHAIN_STORE"] = "off"
# No test asks the running ceres-stream for a feed: it would fetch the real site (rss.py).
os.environ["FEED_ENGINE"] = "python"
# No test searches this machine's saved listing, or reads Yahoo's screener (symbol_listing.py).
os.environ["SYMBOL_LISTING"] = "off"
# No test files its staged failures among this machine's real ones (error_log.py).
os.environ["ERROR_LOG"] = "off"
# `import main` starts the app's loops, and they outlive the test that imported it: the TAIL
# recorder pulled FRED for real and answered in the middle of another test (CI, 2026-12-30).
for _loop in ("ALERT_SCAN", "TRADE_GUARD_SCAN", "MARGIN_SCAN", "CALENDAR_SCAN", "WEBULL_SCAN", "SYSTEM_STATUS",
              "DIVIDEND_AUTO", "TAIL_SNAPSHOT", "IV_SNAPSHOT", "OI_SNAPSHOT"):
    os.environ[f"{_loop}_INTERVAL"] = "0"
# The tests are written against the default risk rules, not the ones this machine's user set
# in SETTINGS (trade_guard.rule).
_ENV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
if os.path.exists(_ENV):
    with open(_ENV, encoding="utf-8") as _f:
        for _line in _f:
            if _line.startswith(("GUARD_", "CHECK_")):
                os.environ[_line.split("=", 1)[0].strip()] = ""


import pytest


@pytest.fixture(autouse=True)
def _no_v7_quote_network(monkeypatch):
    """The batched v7 quote runs ahead of every fast_info load. Tests that stub
    `get_ticker` must not have it answered by real Yahoo first, so it answers
    nothing (→ the per-symbol path) unless a test stubs `_v7_fetch` itself."""
    import market_snapshots
    monkeypatch.setattr(market_snapshots, "_v7_fetch", lambda chunk: [])
    market_snapshots._v7_cache.clear()
    market_snapshots._v7_inflight.clear()
    yield
    market_snapshots._v7_cache.clear()
    market_snapshots._v7_inflight.clear()


@pytest.fixture(autouse=True)
def _no_kept_prices():
    """A price one test stubbed must not answer the next one (position_quotes.py, price_frames.py,
    guard_book.py, rebalance_rules.py, session_quotes.py, earnings_dates.py)."""
    import position_quotes
    import price_frames
    for kept in (position_quotes._price_cache, position_quotes._prev_cache, position_quotes._stale_quotes,
                 price_frames._returns_cache):
        kept.clear()
    for module, name in (("guard_book", "_cache"), ("rebalance_rules", "plans"), ("session_quotes", "_cache"),
                         ("session_quotes", "_last_good"), ("earnings_dates", "_cache")):
        if module in sys.modules:
            getattr(sys.modules[module], name).clear()


@pytest.fixture(autouse=True)
def _no_real_dividend_dates(monkeypatch):
    """No test asks SETTRADE, Alpaca or Yahoo for a pay date (dividend_dates.py)."""
    import dividend_dates
    monkeypatch.setattr(dividend_dates, "_source", lambda symbol: None)
    monkeypatch.setattr(dividend_dates, "_from_yahoo_calendar", lambda symbol, ex_date: None)


@pytest.fixture(autouse=True)
def _no_real_short_rate(monkeypatch):
    """The US short rate comes from FRED / Yahoo (risk_free.py): tests get its fallback."""
    import risk_free
    monkeypatch.setattr(risk_free, "from_fred", lambda: None)
    monkeypatch.setattr(risk_free, "from_tbill", lambda: None)
    risk_free._cache.clear()
    yield
    risk_free._cache.clear()


@pytest.fixture(autouse=True)
def _no_real_gcal_token(tmp_path, monkeypatch):
    """No test reads or writes this machine's Google Calendar token (gcal_sync.py):
    the calendar scheduler's tick calls gcal_sync.run_if_connected()."""
    monkeypatch.setenv("GCAL_TOKEN_DIR", str(tmp_path / "gcal-token"))


@pytest.fixture(autouse=True)
def _no_real_persisted_cache(tmp_path, monkeypatch):
    """TTLCache.get_or_refresh(persist=...) keeps last-good copies in
    backend/cache/. A test's stubbed quotes written there were served to the
    real app after its next restart (swr_tick_custom_IXG.pkl, 2026-10-21), and a
    real copy read back would answer a test instead of its stub."""
    import cache
    monkeypatch.setattr(cache, "PERSIST_DIR", tmp_path / "persisted-cache")
    # The last open book (book_last.py): the real one must never meet a test, nor a test's the app.
    import book_last
    from persist_cache import PersistentStore
    monkeypatch.setattr(book_last, "_store", PersistentStore(None, max_age=book_last.MAX_AGE_S))
    import overnight_quotes
    monkeypatch.setattr(overnight_quotes, "_kept", PersistentStore(None, max_age=8 * 3600))


@pytest.fixture(autouse=True)
def _no_real_alpaca(monkeypatch):
    """No test pulls SIP prints from Alpaca with this machine's keys: the order-flow
    routes then answer 424.
    A test that needs the keys monkeypatches `alpaca_client.configured` itself."""
    import config
    monkeypatch.setattr(config, "ALPACA_API_KEY_ID", "")
    monkeypatch.setattr(config, "ALPACA_API_SECRET_KEY", "")


@pytest.fixture(autouse=True)
def _no_real_earnings_briefs(tmp_path, monkeypatch):
    """No test reads this machine's saved earnings briefs."""
    import earnings_briefs
    monkeypatch.setattr(earnings_briefs, "LOCAL_ROOT", tmp_path / "earnings-briefs")
    earnings_briefs._held.clear()


@pytest.fixture(autouse=True)
def _no_real_rotation_themes(tmp_path, monkeypatch):
    """No test reads or writes the user's own theme list (portfolio_themes.py)."""
    import portfolio_themes
    monkeypatch.setattr(portfolio_themes, "LOCAL_ROOT", tmp_path / "rotation-themes")


@pytest.fixture(autouse=True)
def _no_real_proxy_levels(tmp_path, monkeypatch):
    """No test files levels in this machine's cache or on the Drive (proxy_levels.py)."""
    import proxy_levels
    monkeypatch.setattr(proxy_levels, "CACHE_DIR", tmp_path / "proxy-levels")
    monkeypatch.setattr(proxy_levels, "drive_root", lambda: None)


@pytest.fixture(autouse=True)
def _no_real_gex_log(tmp_path, monkeypatch):
    """No test reads or files a GEX reading in this machine's cache (gex_log.py)."""
    import gex_log
    monkeypatch.setattr(gex_log, "CACHE_DIR", tmp_path / "gex-readings")
    gex_log._listed.clear()
    gex_log._no_backfill.clear()
