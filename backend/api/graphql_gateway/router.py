"""Schema and router factory for the GraphQL gateway."""

from __future__ import annotations

from typing import Any, cast

import strawberry
from strawberry.fastapi import GraphQLRouter

from backend.api.graphql_gateway.context import build_context_getter
from backend.api.graphql_gateway.limits import (
    MAX_QUERY_ALIASES,
    MAX_QUERY_DEPTH,
    MAX_QUERY_TOKENS,
    RateLimitAndAuditExtension,
)
from backend.api.graphql_gateway.queries import Query

schema = strawberry.Schema(
    query=Query,
    extensions=[
        cast(Any, strawberry.extensions.QueryDepthLimiter(max_depth=MAX_QUERY_DEPTH)),
        cast(Any, strawberry.extensions.MaxTokensLimiter(max_token_count=MAX_QUERY_TOKENS)),
        cast(Any, strawberry.extensions.MaxAliasesLimiter(max_alias_count=MAX_QUERY_ALIASES)),
        RateLimitAndAuditExtension,
    ],
)


def build_graphql_router() -> GraphQLRouter:
    from backend.config import settings

    return GraphQLRouter(
        schema,
        context_getter=build_context_getter(),
        graphql_ide="graphiql" if getattr(settings, "environment", "dev") != "production" else None,
        path="/graphql",
    )


__all__ = ["build_graphql_router", "schema"]
