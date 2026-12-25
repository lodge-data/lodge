"""GraphQL complexity limits, rate limiting, and audit extension."""

from __future__ import annotations

import logging

import strawberry

logger = logging.getLogger(__name__)

MAX_QUERY_DEPTH = 8
MAX_QUERY_TOKENS = 2_000
MAX_QUERY_ALIASES = 30
GRAPHQL_RATE_WINDOW_SECONDS = 60
GRAPHQL_RATE_MAX_PER_WINDOW = 120

graphql_attempts: dict[str, list[float]] = {}


def check_graphql_rate(key: str) -> bool:
    import time

    now = time.monotonic()
    bucket = graphql_attempts.setdefault(key, [])
    cutoff = now - GRAPHQL_RATE_WINDOW_SECONDS
    fresh = [timestamp for timestamp in bucket if timestamp > cutoff]
    if len(fresh) >= GRAPHQL_RATE_MAX_PER_WINDOW:
        graphql_attempts[key] = fresh
        return False
    fresh.append(now)
    graphql_attempts[key] = fresh
    return True


class RateLimitAndAuditExtension(strawberry.extensions.SchemaExtension):
    def on_operation(self):  # type: ignore[override]
        ctx = self.execution_context.context
        user = getattr(ctx, "user", None)
        principal_key = getattr(user, "user_id", None) if user is not None else "anonymous"

        if not check_graphql_rate(principal_key or "anonymous"):
            from graphql import GraphQLError

            raise GraphQLError(
                "GraphQL request rate limit exceeded for this principal. "
                f"Cap: {GRAPHQL_RATE_MAX_PER_WINDOW} req/min."
            )

        yield

        try:
            from backend.api.deps import get_session
            from backend.core.ops.audit_log import record_event

            op_name = self.execution_context.operation_name
            variables = self.execution_context.variables or {}
            with get_session() as session:
                record_event(
                    session=session,
                    event_type="api.graphql.query",
                    actor_email=getattr(user, "email", None) or "anonymous",
                    target_type="graphql",
                    target_id=op_name or "anonymous",
                    details={
                        "operation_name": op_name,
                        "variable_keys": sorted(variables.keys()),
                        "principal_kind": getattr(user, "principal_kind", "unknown"),
                    },
                )
        except Exception:
            logger.exception("Failed to emit api.graphql.query audit row")


__all__ = [
    "GRAPHQL_RATE_MAX_PER_WINDOW",
    "GRAPHQL_RATE_WINDOW_SECONDS",
    "MAX_QUERY_ALIASES",
    "MAX_QUERY_DEPTH",
    "MAX_QUERY_TOKENS",
    "RateLimitAndAuditExtension",
    "check_graphql_rate",
    "graphql_attempts",
]
