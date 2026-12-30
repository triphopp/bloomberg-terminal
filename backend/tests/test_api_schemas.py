"""
Typed responses (backend/api_schemas.py): the committed schema is current, and
every route in CONTRACTS answers exactly the shape its model describes.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api_schemas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dump_api_schema  # noqa: E402


def test_committed_schema_is_current():
    assert dump_api_schema.main(["--check"]) == 0, (
        "lib/api-schema.json is stale: run python backend/scripts/dump_api_schema.py "
        "&& npm run gen:api-types"
    )


def test_every_schema_model_forbids_extra_fields():
    # A model that allowed extras would let a new field through unseen.
    for model in api_schemas.SCHEMAS:
        assert model.model_config.get("extra") == "forbid", model.__name__


# ── contracts: call the real route offline, validate its answer ─────────────


@pytest.fixture
def providers_client(monkeypatch):
    from routers import providers as providers_router
    from sources import registry

    # Health is a vendor probe; the shape does not depend on its answer.
    monkeypatch.setattr(registry, "_is_healthy", lambda p: True)
    app = FastAPI()
    app.include_router(providers_router.router)
    return TestClient(app)


def test_providers_matches_model(providers_client):
    body = providers_client.get("/api/providers").json()
    out = api_schemas.ProvidersOut.model_validate(body)
    assert out.providers, "the registry lists no provider — the contract checks nothing"


def test_providers_route_documents_its_model():
    from routers import providers as providers_router

    route = next(r for r in providers_router.router.routes if r.path == "/api/providers")
    assert route.responses[200]["model"] is api_schemas.ProvidersOut


def test_model_rejects_a_field_it_does_not_know():
    # The guard the contract relies on: a new backend field must fail here.
    with pytest.raises(ValidationError):
        api_schemas.ProvidersOut.model_validate(
            {"active": "x", "providers": [], "surprise": 1}
        )


def test_orderflow_answers_match_their_models(monkeypatch, tmp_path):
    # The US footprint and DARK answers, built from a synthetic session (no Alpaca call).
    import sip_prints
    from routers import orderflow

    from tests.test_sip_prints import _rows, _session

    sess, _, _ = _session(*_rows())
    monkeypatch.setattr(orderflow.alpaca_client, "configured", lambda: True)
    monkeypatch.setattr(orderflow.sip_prints, "sessions", lambda sym, days, live=False: ([sess], {"pending": 0, "progress": [], "errors": []}))
    monkeypatch.setattr(orderflow.sip_prints, "recent_sessions", lambda n, now=None: [sess.day])
    app = FastAPI()
    app.include_router(orderflow.router)
    c = TestClient(app)
    api_schemas.FootprintOut.model_validate(c.get("/api/orderflow/TEST/footprint?interval=5m").json())
    api_schemas.DarkFlowOut.model_validate(c.get("/api/orderflow/TEST/dark?block=200000&sweep=50000").json())
    assert sip_prints.FORMAT >= 1


def test_footprint_and_dark_routes_document_their_models():
    from routers import footprint, orderflow

    def model_of(router, path):
        route = next(r for r in router.routes if r.path == path)
        return route.responses[200]["model"]

    assert model_of(footprint.router, "/api/crypto/footprint/{symbol}") is api_schemas.FootprintOut
    assert model_of(orderflow.router, "/api/orderflow/{symbol}/footprint") is api_schemas.FootprintOut
    assert model_of(orderflow.router, "/api/orderflow/{symbol}/dark") is api_schemas.DarkFlowOut


def test_risk_line_answer_matches_its_model(monkeypatch):
    # GET /api/v2/portfolio/risk/line over synthetic inputs (no database, no Yahoo).
    from contextlib import contextmanager

    import nav_pipeline
    import risk_line
    from routers import risk

    from tests.test_risk_line_native import synthetic_inputs

    @contextmanager
    def no_db():
        yield None

    monkeypatch.setattr(risk, "get_db", no_db)
    monkeypatch.setattr(nav_pipeline, "inputs_fingerprint", lambda conn: "test")
    monkeypatch.setattr(risk_line, "load_inputs", lambda *a, **k: synthetic_inputs())
    app = FastAPI()
    app.include_router(risk.router)
    body = TestClient(app).get("/api/v2/portfolio/risk/line?fresh=true").json()
    out = api_schemas.RiskLineOut.model_validate(body)
    assert out.points and out.behaviour, "empty answer — the contract checks nothing"
    route = next(r for r in risk.router.routes if r.path == "/api/v2/portfolio/risk/line")
    assert route.responses[200]["model"] is api_schemas.RiskLineOut


def test_the_book_totals_match_their_model(monkeypatch):
    # `book` of GET /api/v2/portfolio/open-positions: what the engine answers, offline.
    import book_core
    import portfolio_currency
    from routers import portfolio_v2

    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: 33.0)
    monkeypatch.setattr(book_core, "live_usd_thb", lambda: 33.0)
    stock = book_core.stock_json({"symbol": "AAA", "currency": "USD", "volume": 10, "price_entry": 90.0},
                                 "AAA", 100.0)
    option = {"underlying": "AAA", "currency": "USD", "option_type": "call", "quantity": 1, "multiplier": 100,
              "market_value_base": 500.0, "cost_basis_base": 400.0, "cost_basis_native": 400.0,
              "cost_basis_usd": 400.0, "delta": 0.5, "delta_notional_base": 5000.0,
              "delta_exp_usd": 5000.0, "gamma_exp_usd": 90.0}
    for twin in (False, True):
        totals = book_core.value_book([stock], [option], 100.0, "USD", force_twin=twin)["totals"]
        out = api_schemas.BookTotalsOut.model_validate(totals)
        assert out.nav == 1600 and out.leverage and out.option_totals.net_delta
    route = next(r for r in portfolio_v2.router.routes if r.path.endswith("/open-positions"))
    assert route.responses[200]["model"] is api_schemas.OpenPositionsOut


def test_app_errors_answer_matches_its_model(monkeypatch, tmp_path):
    # GET /api/health/errors over a file of its own: one of ours, one of a vendor's.
    import logging

    import error_log
    from routers import health

    path = tmp_path / "errors.jsonl"
    handler = error_log.ErrorLogHandler(path)
    for i, (level, group) in enumerate(((logging.ERROR, "web crash PORT"), (logging.WARNING, "once"))):
        rec = logging.LogRecord("web", level, __file__, i, "it broke", None, None)
        rec.group = group
        handler.handle(rec)
    monkeypatch.setattr(error_log, "LOG_PATH", path)
    app = FastAPI()
    app.include_router(health.router)
    body = TestClient(app).get("/api/health/errors").json()
    api_schemas.AppErrorsOut.model_validate(body)
    assert [e["group"] for e in body["errors"]] == ["web crash PORT"]
