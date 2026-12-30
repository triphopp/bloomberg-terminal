"""
Market Data API — Python/FastAPI backend
Run: uvicorn main:app --port 9317 --reload --timeout-graceful-shutdown 3
""" # reload trigger
import stdio_utf8  # noqa: F401 — UTF-8 log output; a print() of Thai text raised on Windows
import blas_threads  # noqa: F401 — caps OpenBLAS/OMP pools; must run before numpy loads
import logging
import sqlite3
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import log_setup

log_setup.install()  # every line timed, WARNING+ also in logs/errors.jsonl; before the routers
logger = logging.getLogger("api")


class _SuppressReloadShutdownRace(logging.Filter):
    """Hide one specific benign traceback from `uvicorn --reload` on Ctrl+C.

    The reloader's parent supervisor SIGTERMs the worker child while the child
    is already mid-shutdown from its own SIGINT — uvicorn's capture_signals()
    then re-raises the captured signal into asyncio.Runner's default SIGINT
    handler, which raises KeyboardInterrupt inside whichever coroutine happens
    to be resuming at that instant (usually the lifespan's `await receive()`).
    The server has already exited 0 and freed its port by the time this logs;
    it's cosmetic, not a real failure, and reproduces even without `npm run
    dev:all` in the picture (confirmed with a bare `python -m uvicorn --reload`
    under a plain process-group SIGINT). Verified 2026-08-01: never triggers
    without --reload, and the message carries no exc_info (asyncio's own
    default_exception_handler pre-formats the traceback into the string), so
    matching has to be on the message text itself.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info is not None:
            return True
        msg = record.getMessage()
        if "Traceback (most recent call last):" not in msg:
            return True
        return not ("KeyboardInterrupt" in msg and "asyncio.exceptions.CancelledError" in msg)


logging.getLogger("uvicorn.error").addFilter(_SuppressReloadShutdownRace())

import dev_status  # noqa: F401 — snapshots source mtimes; must load before routers
from config import CORS_ORIGINS
import upstream_health  # noqa: F401 — observes every outbound call; must load before routers
import yahoo_gate  # noqa: F401 — caps concurrent Yahoo requests app-wide; must load before routers
import http_tls  # noqa: F401 — one preloaded TLS context for requests (was 0.3 s CPU per connection)
import request_latency  # per-request queue/db/run timing → logs/latency.jsonl, /api/health/latency
from db import (
    init_db,
    init_portfolio_v2,
    init_sync_layer,
    init_oplog_layer,
    init_audit_layer,
    init_alerts_schema,
    init_thesis_schema,
    init_guard_schema,
    init_margin_schema,
    init_fund_schema,
    init_zettel_schema,
    init_questions_schema,
    init_tracking_schema,
    init_antithesis_schema,
    init_graphs_schema,
    init_series_schema,
    init_etf_aum_schema,
    init_bond_issuance_schema,
    init_cot_schema,
    init_tail_snapshot_schema,
    seed_symbol_lists,
    sync_symbol_lists,
)
from analytics.regime_calibration import ensure_model_fresh
from analytics.regime_v2 import ensure_v2_fresh
from contextlib import asynccontextmanager

from analytics.bc_calibration import ensure_calibrated
from routers import market, stock, options, pins, clippings, news, news_watchlist, news_rotation, news_archive as news_archive_router, news_themes, news_research, news_ai, social, macro, global_yields, rates, crisis, sovereign, portfolio, portfolio_v2, backtest_v2, fx, crypto, etf, footprint, central_banks, polymarket, polymarket_stock, company_filings, bot, screener, config_router, circuit_breaker, listing_gate, sectors, risk, allocation, country_rotation, sector, sec, sec_v2, bonds, regime, rotation, alerts, alert_rules, ticker, analytics, fear_greed, tail_risk, paper_trading, providers, sync_router, watchlist_signals, theses, zettel, questions, tracking, antithesis, graphs, reads, series, ir_stress, market_state, dcf, discover, market_heatmap, cot, perps, stream, google_trends, fiscal_ai, trade_history, trade_journal as trade_journal_router, webull, tape, fund, cycle as cycle_router, subscriptions as subscriptions_router, loans as loans_router, portfolio_themes as portfolio_themes_router
from routers import health as upstream_health_router
from routers import chart_drawings
from routers import changes as changes_router
from change_feed import init_change_feed
from routers.chart_drawings import init_chart_drawings_schema
from routers import dev as dev_router
from routers import margin as margin_router
from routers import calendar_feed as calendar_router
from routers import rs_rating as rs_rating_router
from routers import gcal as gcal_router
from routers import ledger as ledger_router
import ledger as ledger_core
import native_ext
import sync
from sync import oplog
from sources.errors import UpstreamRateLimited, is_rate_limit
from sync.gate import is_synced_write, should_gate
from alerts import scheduler as alert_scheduler
import guard_scheduler
import margin_scheduler
import calendar_scheduler
import research_figures
import webull_scheduler
import system_status
import iv_scheduler
import chain_store
import option_oi
import sip_archive
import series_scheduler
import fact_sheet_scheduler
import tail_snapshots
import news_archive
import macro_themes
import rs_rating
import symbol_listing

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Work that belongs to a server actually serving, not to importing this
    module.

    The other background starts below run at import. That is fine for a process
    whose only reason to import main.py is to run it, but a unit test that does
    `import main` for a single helper gets them too — and the ticker prewarm is
    a live market fan-out that then runs through the rest of the suite and into
    interpreter shutdown, where building a thread pool aborts the process. It
    hangs off the lifespan instead, which only a real server enters.
    """
    ticker.prewarm()
    yield


app = FastAPI(title="Market Data API", lifespan=lifespan)

# Ledger v2: X-Ledger-Correction header → reason for booking a legacy edit that
# reaches into a closed period (backend/ledger.py).
app.add_middleware(ledger_router.LedgerCorrectionMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=["*"],
)

# ── Initialize database ───────────────────────────────────────────────────────
init_db()
init_portfolio_v2()
init_thesis_schema()   # must precede init_sync_layer(): it adds updated_at + triggers
init_guard_schema()    # same: guard_overrides is synced
init_margin_schema()   # same: margin_settings is synced
init_fund_schema()     # fund book: members, deposits, split rules (not synced yet — plans/fund-book.md)
init_zettel_schema()   # same ordering reason as the thesis schema above
init_questions_schema()  # after zettel (answers cite it); must precede init_sync_layer()
init_tracking_schema()   # after questions (a miss opens one); must precede init_sync_layer()
init_antithesis_schema() # after questions (an objection can open one); must precede init_sync_layer()
init_graphs_schema()   # index for research/graphs; no sync triggers, order free
init_series_schema()   # generic indicator series; must precede init_sync_layer()
init_etf_aum_schema()  # self-built ETF AUM record; must precede init_sync_layer()
init_chart_drawings_schema()  # trend lines / REG channels; must precede init_sync_layer()
init_bond_issuance_schema()  # BOND view EDGAR cache; not synced, order free
init_cot_schema()      # CFTC COT cache; not synced, order free
init_tail_snapshot_schema()  # TAIL board, one row per market date; not synced, order free
init_sync_layer()
init_audit_layer()     # after sync layer: needs _sync_guard + final column set
init_alerts_schema()
init_oplog_layer()     # last: its capture triggers cover every synced table
init_change_feed()     # table_versions + bump triggers on change_feed.WATCHED (after every schema)
seed_symbol_lists()
sync_symbol_lists()

# ── Cloud sync: pull latest from G: (read cloud first), then start pusher ──────
# Runs on a worker thread. Doing it inline blocked the uvicorn port bind for as
# long as the cloud round-trip took — on a cold machine boot Google Drive File
# Stream is still mounting, so the frontend (already serving) hit a dead backend
# and rendered empty views. _SYNC_GATED_PREFIXES below keeps correctness.
sync.start_startup_async()
# Op-log sync (OPLOG_ENABLED=true) replaces the snapshot merge above, which
# then reports itself disabled — see sync/oplog.py.
oplog.start()

# ── Regime model (trains in background if missing/stale) ──────────────────────
ensure_model_fresh(triggered_by="startup")
ensure_v2_fresh(triggered_by="startup")

# ── BC calibration (runs in background if missing or >90 days old) ────────────
ensure_calibrated(triggered_by="startup")

# ── Alert rules: periodic scan (no-ops while no rule is enabled) ──────────────
alert_scheduler.start_background_scan()

# ── TRADE GUARD: flag transitions → alert feed (backend/guard_scheduler.py) ──
guard_scheduler.start_background_scan()

# ── MARGIN: account level worsens → alert feed (backend/margin_scheduler.py) ──
margin_scheduler.start_background_scan()

# ── CALENDAR: a date that has come up → alert feed (backend/calendar_scheduler.py) ──
calendar_scheduler.start_background_scan()

# ── AUTO DIVIDEND: ex-date passed + held on it → booked in PORT dividends (backend/dividend_auto.py) ──
import dividend_auto
dividend_auto.start_background_scan()

# ── WEBULL: token / entitlement about to end → alert feed (backend/webull_scheduler.py) ──
webull_scheduler.start_background_scan()

# ── STATUS: quote feed / cloud sync in trouble → this log + ceres.exe (backend/system_status.py) ──
system_status.start_background_scan()

# ── ATM IV snapshots: daily recorder (no-ops once the day is covered) ─────────
# The provider exposes no IV history, so a day nobody records is a permanent hole
# in the SD-band series — this is the only writer that does not depend on the user
# happening to open the right screen. See iv_scheduler for the gating rules.
iv_scheduler.start_background_recorder()

# ── Option OI snapshots: Yahoo shows OI only in US hours; GEX needs it all day ──
# See option_oi.py — re-takes the symbols opened on OPT → GEX, once per session.
option_oi.start_background_capture()
# Raw chains kept for the hours Yahoo has no quotes (chain_store.py, filed by the capture
# above), a second look after the close, and the live check (chain_canary.py).
chain_store.start_background()

# GEX of every session (gex_log.py) and the WATCHLIST's signed SIP prints on the shared Drive
# (sip_archive.py), read by OPT → TAPE. Pulls only while the US market is shut. SIP_ARCHIVE=off disables.
sip_archive.start_background()

# Memory spot/contract prices and anything else added to series_sources. Same
# reason as the IV recorder above: the publishers show only today's number and
# sell the history, so the series exists only if something writes it down daily.
series_scheduler.start_background_recorder()

# Fund fact sheet: last month-end's PDF, built once the month has closed
# (fact_sheet_scheduler.py, output outside the repo). FACT_SHEET_AUTO=0 disables.
fact_sheet_scheduler.start_background()

# TAIL board, one row per market date: credit / DCC / regime / events / the
# composite have no history upstream, so a day nobody records is lost for good.
tail_snapshots.start_background_recorder()

# NEWS headlines as seen, with the price at that moment: the material for building or
# replacing the tone model. Feeds and Yahoo's 1-minute bars do not go back far enough
# to rebuild it later. news_archive.py · NEWS_ARCHIVE=off disables.
news_archive.start_background_recorder()

# MACRO themes: a weekly DeepSeek pass proposes keywords / themes from the archived
# MACRO headlines; the user accepts them on the tab. macro_themes.py · MACRO_THEMES=off.
macro_themes.start_background()
# RS Rating: relative strength of every US stock, once per session after the close
# (rs_rating.py, files under <SYNC_DIR>/rs-rating/, one machine computes). RS_RATING=off.
rs_rating.start_background()
# Search box: the listing of Thai / US / Japanese shares and ETFs, read weekly from Yahoo's
# screener and searched in memory (symbol_listing.py, symbol_search.py). SYMBOL_LISTING=off.
symbol_listing.start_background()

# ── Mount routers ─────────────────────────────────────────────────────────────
app.include_router(dev_router.router)
app.include_router(market.router)
app.include_router(stock.router)
app.include_router(options.router)
app.include_router(pins.router)
app.include_router(clippings.router)
app.include_router(news.router)
app.include_router(news_watchlist.router, tags=["News"])
app.include_router(news_rotation.router, tags=["News"])
app.include_router(news_archive_router.router, tags=["News"])
app.include_router(news_themes.router, tags=["News"])
app.include_router(news_research.router, tags=["News"])
app.include_router(news_ai.router, tags=["News"])
app.include_router(social.router)
app.include_router(macro.router)
app.include_router(global_yields.router)
app.include_router(rates.router, tags=["Rates"])
app.include_router(bonds.router, tags=["Bonds"])
app.include_router(crisis.router)
app.include_router(sovereign.router)
app.include_router(portfolio.router)
app.include_router(fx.router)
app.include_router(crypto.router)
app.include_router(etf.router)
app.include_router(footprint.router)
app.include_router(central_banks.router)
app.include_router(polymarket.router)
app.include_router(polymarket_stock.router, tags=["Polymarket"])
app.include_router(company_filings.router, tags=["Company Filings"])
app.include_router(ir_stress.router, tags=["IR Stress"])
app.include_router(dcf.router, tags=["DCF"])
app.include_router(bot.router)
app.include_router(screener.router)
app.include_router(config_router.router)
app.include_router(circuit_breaker.router)
app.include_router(listing_gate.router)
app.include_router(sectors.router)
app.include_router(portfolio_v2.router)
app.include_router(subscriptions_router.router, tags=["Subscriptions"])
app.include_router(portfolio_themes_router.router, tags=["Portfolio"])
app.include_router(loans_router.router, tags=["Loans"])
app.include_router(ledger_router.router, tags=["Ledger"])
from routers import slip_ocr as slip_ocr_router  # noqa: E402  (engine in backend/slip_ocr/)
app.include_router(slip_ocr_router.router, tags=["Slip OCR"])
app.include_router(theses.router, tags=["Theses"])
app.include_router(zettel.router, tags=["Zettel"])
app.include_router(questions.router, tags=["Questions"])
app.include_router(tracking.router, tags=["Tracking"])
app.include_router(antithesis.router, tags=["Antithesis"])
app.include_router(graphs.router, tags=["Graphs"])
app.include_router(research_figures.router, tags=["Figures"])
app.include_router(reads.router, tags=["Reads"])
app.include_router(series.router, tags=["Series"])
app.include_router(chart_drawings.router)
app.include_router(changes_router.router, tags=["Changes"])
app.include_router(backtest_v2.router)
app.include_router(risk.router)
app.include_router(margin_router.router, tags=["Margin"])
app.include_router(allocation.router)
app.include_router(country_rotation.router)
app.include_router(sector.router)
app.include_router(sec.router)
app.include_router(sec_v2.router)
app.include_router(regime.router)
app.include_router(market_state.router, tags=["Market State"])
app.include_router(rotation.router)
app.include_router(alerts.router)
app.include_router(alert_rules.router)
app.include_router(ticker.router)
app.include_router(analytics.router)
app.include_router(fear_greed.router)
app.include_router(tail_risk.router)
app.include_router(cycle_router.router)
app.include_router(calendar_router.router, tags=["Calendar"])
app.include_router(gcal_router.router, tags=["Calendar"])
app.include_router(upstream_health_router.router)
app.include_router(paper_trading.router, tags=["Paper Trading"])
app.include_router(providers.router, tags=["Providers"])
app.include_router(sync_router.router, tags=["Sync"])
app.include_router(watchlist_signals.router)
app.include_router(discover.router, tags=["Discover"])
app.include_router(market_heatmap.router, tags=["Heatmap"])
app.include_router(cot.router, tags=["COT"])
app.include_router(perps.router, tags=["Perps"])
app.include_router(stream.router, tags=["Stream"])
app.include_router(google_trends.router, tags=["Google Trends"])
app.include_router(fiscal_ai.router, tags=["Fiscal.ai"])
app.include_router(trade_history.router, tags=["Trade History"])
app.include_router(trade_journal_router.router, tags=["Trade Journal"])
app.include_router(fund.router, tags=["Fund"])
app.include_router(webull.router, tags=["Webull"])
app.include_router(tape.router, tags=["Tape"])
from routers import prebuy_check as prebuy_check_router  # noqa: E402
app.include_router(prebuy_check_router.router, tags=["Pre-buy CHECK"])
app.include_router(rs_rating_router.router, tags=["RS Rating"])
from routers import volume_profile as volume_profile_router  # noqa: E402
app.include_router(volume_profile_router.router, tags=["Volume profile"])
from routers import orderflow as orderflow_router  # noqa: E402
app.include_router(orderflow_router.router, tags=["Order flow (SIP)"])


# ── Sync gate ─────────────────────────────────────────────────────────────────
# 503 + Retry-After tells the client to keep retrying while the startup pull is
# still merging cloud snapshots — see sync/gate.py for which paths and why.
@app.middleware("http")
async def _gate_on_sync(request: Request, call_next):
    if should_gate(request.url.path):
        return JSONResponse(
            status_code=503,
            content={"detail": "Cloud sync in progress", "syncing": True},
            headers={"Retry-After": "2"},
        )
    response = await call_next(request)
    # Push shortly after a successful write to a synced table, instead of
    # waiting out the 60s background tick. Debounced in sync.request_push, so a
    # burst of edits still costs one snapshot write.
    if (request.method in ("POST", "PUT", "PATCH", "DELETE")
            and response.status_code < 400
            and is_synced_write(request.url.path)):
        sync.request_push()
        oplog.request_sync()
    return response


# ── Request latency — outermost, so its clock starts before every other layer ──
# (starlette: the last add_middleware wraps all the others). See request_latency.py.
request_latency.install()
app.add_middleware(request_latency.LatencyMiddleware)


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Log 5xx details server-side; return a generic message to the client so
    internal paths / stack info never leak. <500 errors pass through unchanged."""
    if exc.status_code >= 500:
        # `exc_info` stays out: the line is enough here, and error_log.py finds the
        # exception (with what it was raised from) and keeps its traceback once.
        logger.error("%s %s -> %s: %s", request.method, request.url.path,
                     exc.status_code, exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": "Internal server error"},
            headers=getattr(exc, "headers", None),
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )


def _rate_limited_response(request: Request, exc: BaseException) -> JSONResponse:
    """A vendor throttle is not our failure — say so, with something actionable.

    Most rate limits are converted at the source layer (see
    sources/yfinance_source._RateLimitAwareTicker) and never reach here. This
    catches the paths that bypass a Ticker entirely — `yf.download` called
    directly inside an analytics module, for instance — so no code path can
    report a throttle as an internal error.
    """
    logger.warning("%s %s -> upstream rate limit: %s", request.method, request.url.path, exc)
    err = UpstreamRateLimited("Yahoo Finance")
    return JSONResponse(status_code=err.status_code, content={"detail": err.detail},
                        headers=err.headers)


@app.exception_handler(native_ext.NativeUnavailable)
async def _native_unavailable_handler(request: Request, exc: native_ext.NativeUnavailable):
    """A Rust kernel without a Python twin and no current build of it here: say
    what to run, never answer with another number."""
    return JSONResponse(status_code=503, content={"code": "rust_build", "detail": str(exc)})


@app.exception_handler(ledger_core.LedgerError)
async def _ledger_error_handler(request: Request, exc: ledger_core.LedgerError):
    """Refusals from the ledger — including a legacy PORT write refused because
    it reaches into a closed period (db.get_db → ledger.flush_dirty)."""
    return JSONResponse(status_code=exc.status, content=exc.as_dict())


@app.exception_handler(sqlite3.IntegrityError)
async def _integrity_error_handler(request: Request, exc: sqlite3.IntegrityError):
    """A trade write the period-lock triggers refused (period_lock.py) on a path
    the routers do not check first — an import, a rematch, a replay — is a 409
    the user can act on, not an internal error. Anything else stays a 500."""
    import period_lock
    if period_lock.is_lock_error(exc):
        return JSONResponse(status_code=409, content={
            "code": period_lock.CODE,
            "detail": "This change reaches a trade inside a period already closed against the "
                      "broker statement. Reopen the period first (ledger reopen, with a reason), "
                      "make the change, then close it again.",
            "evidence": {}})
    return await _unhandled_exception_handler(request, exc)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Catch-all for uncaught exceptions — log full trace, return generic 500."""
    # A throttle reaching this point would be logged as an unhandled error and
    # returned as "Internal server error", which is the exact confusion this
    # module exists to remove.
    if is_rate_limit(exc):
        return _rate_limited_response(request, exc)
    logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    setattr(exc, log_setup.LOGGED_MARK, True)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/health")
def health():
    return {"status": "ok", "ts": datetime.utcnow().isoformat()}
