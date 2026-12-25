"""GraphQL gateway API package."""

from backend.api.graphql_gateway.limits import (
    GRAPHQL_RATE_MAX_PER_WINDOW as _GRAPHQL_RATE_MAX_PER_WINDOW,
)
from backend.api.graphql_gateway.limits import (
    GRAPHQL_RATE_WINDOW_SECONDS as _GRAPHQL_RATE_WINDOW_SECONDS,
)
from backend.api.graphql_gateway.limits import MAX_QUERY_ALIASES as _MAX_QUERY_ALIASES
from backend.api.graphql_gateway.limits import MAX_QUERY_DEPTH as _MAX_QUERY_DEPTH
from backend.api.graphql_gateway.limits import MAX_QUERY_TOKENS as _MAX_QUERY_TOKENS
from backend.api.graphql_gateway.limits import check_graphql_rate as _check_graphql_rate
from backend.api.graphql_gateway.limits import graphql_attempts as _graphql_attempts
from backend.api.graphql_gateway.router import build_graphql_router, schema

__all__ = [
    "_GRAPHQL_RATE_MAX_PER_WINDOW",
    "_GRAPHQL_RATE_WINDOW_SECONDS",
    "_MAX_QUERY_ALIASES",
    "_MAX_QUERY_DEPTH",
    "_MAX_QUERY_TOKENS",
    "_check_graphql_rate",
    "_graphql_attempts",
    "build_graphql_router",
    "schema",
]
