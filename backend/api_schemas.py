"""
Response shapes the frontend gets as generated TypeScript (2026-12-11).

Until now every response type was written twice — the backend returns a dict,
and a hand-written `interface` in the frontend guesses its fields. Nothing kept
the two together. A model here is the one place a shape is written:

1. The route names it with `responses={200: {"model": X}}`. That puts it in
   the OpenAPI document and changes nothing at run time: unlike
   `response_model`, the response is not validated, filtered or re-serialised,
   so adding a model can never break an endpoint.
2. `python backend/scripts/dump_api_schema.py` writes `lib/api-schema.json`
   (the models of `SCHEMAS`, as OpenAPI components), and
   `npm run gen:api-types` turns it into `lib/api-types.gen.ts`.
3. `tests/test_api_schemas.py` holds it honest: the committed JSON must equal
   what the models produce, and each route in `CONTRACTS` is called and its
   real answer validated against the model with extra fields forbidden — a
   field added to, renamed in or dropped from the response fails the test
   until the model (and so the TypeScript) follows. CI's frontend job checks
   the generated TypeScript is up to date with the JSON.

Adding a shape: a model here (+ `SCHEMAS`), the route's `responses=`, a row in
`CONTRACTS` with how the test can call it offline, then run the two
generators. A frontend type for that response imports from
`@/lib/api-types.gen` — never hand-write it again.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Shape(BaseModel):
    # forbid = the contract test fails on a field the model does not know.
    model_config = ConfigDict(extra="forbid")


# ── /api/providers ──────────────────────────────────────────────────────────


class ProviderStatus(_Shape):
    """One quote vendor as `sources.registry.status()` reports it."""

    name: str
    label: str
    healthy: bool
    active: bool
    auto_failover: bool
    last_served: bool = Field(
        description="True when this vendor served (part of) the latest quote batch."
    )


class ProvidersOut(_Shape):
    """GET /api/providers — also the `providers` part of the heartbeat."""

    active: str
    providers: list[ProviderStatus]


#: Every model that goes into lib/api-schema.json, in a stable order.
SCHEMAS: list[type[BaseModel]] = [ProvidersOut]
