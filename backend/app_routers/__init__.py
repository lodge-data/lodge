"""FastAPI router registration grouped by product domain."""

from __future__ import annotations

from fastapi import FastAPI

from backend.app_routers import (
    admin,
    collaboration_assets,
    data_workspaces,
    identity_documents,
    integrations_internal,
    user_public,
)


def register_api_routers(target: FastAPI) -> None:
    """Mount every API router under `/api` in precedence order."""
    for router in (
        *identity_documents.routers(),
        *admin.routers(),
        *user_public.routers(),
        *data_workspaces.routers(),
        *collaboration_assets.routers(),
        *integrations_internal.routers(),
    ):
        target.include_router(router, prefix="/api")

    # OAuth discovery documents live at the origin root (RFC 8414, RFC 9728).
    from backend.api.oauth.discovery import router as oauth_discovery_router

    target.include_router(oauth_discovery_router)

    # Domain proofs AI-agent directories read when listing the MCP server.
    from backend.api.mcp.directory_proofs import router as directory_proofs_router

    target.include_router(directory_proofs_router)

    # GraphQL gateway. Strawberry's GraphQLRouter owns its own `/graphql` path,
    # so mount it with the standard `/api` prefix like the REST routes.
    from backend.api.graphql_gateway import build_graphql_router

    target.include_router(build_graphql_router(), prefix="/api")
