"""Domain proofs AI-agent directories read to confirm this deployment lists its MCP server.

* ``/.well-known/mcp-registry-auth``: the official MCP registry's HTTP namespace
  proof, so ``mcp-publisher login http`` can publish under this domain.
* ``/.well-known/openai-apps-challenge``: the OpenAI developer platform's
  domain verification token.
* ``/.well-known/glama.json``: Glama's ownership claim.

Every value is public and set per deployment (``backend/config/directory_listings.py``).
An unset proof answers 404. Answers are plain 200s without redirects, as the
registry requires.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from backend.api.oauth.config import WELL_KNOWN_CACHE
from backend.config import settings

router = APIRouter(tags=["mcp"])

GLAMA_SCHEMA = "https://glama.ai/mcp/schemas/connector.json"


def _not_configured() -> Response:
    return Response(status_code=404, headers=WELL_KNOWN_CACHE)


@router.get("/.well-known/mcp-registry-auth", include_in_schema=False)
def mcp_registry_auth() -> Response:
    proof = settings.mcp_registry_auth_proof
    return PlainTextResponse(proof, headers=WELL_KNOWN_CACHE) if proof else _not_configured()


@router.get("/.well-known/openai-apps-challenge", include_in_schema=False)
def openai_apps_challenge() -> Response:
    token = settings.openai_apps_challenge
    return PlainTextResponse(token, headers=WELL_KNOWN_CACHE) if token else _not_configured()


@router.get("/.well-known/glama.json", include_in_schema=False)
def glama_claim() -> Response:
    claim = settings.glama_claim
    if not claim:
        return _not_configured()
    return JSONResponse({"$schema": GLAMA_SCHEMA, "claim": claim}, headers=WELL_KNOWN_CACHE)


__all__ = ["router"]
