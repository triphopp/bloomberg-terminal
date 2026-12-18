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
