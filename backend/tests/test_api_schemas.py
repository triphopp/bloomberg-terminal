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
