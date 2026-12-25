"""Privacy-safe telemetry ingestion and admin summaries for public embeds."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.core.utils.datetime import utc_now
from backend.models.assets.embed_telemetry import PublicEmbedTelemetry
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.modules.embeds import EmbedRedeemError, validate_embed_token

public_router = APIRouter()
admin_router = APIRouter()

PublicEmbedEventType = Literal[
    "viewer_loaded",
    "graph_loaded",
    "search",
    "node_selected",
    "neighborhood_opened",
    "filter_changed",
    "view_changed",
    "cta_clicked",
    "session_ended",
    "error",
]

logger = logging.getLogger(__name__)

_MAX_EVENTS_PER_BATCH = 25
_MAX_EVENT_BYTES = 2048
_MAX_EVENTS_PER_TOKEN_MINUTE = 600
_RATE_LIMIT_NAMESPACE = "lodge:ratelimit:public_embed_telemetry"
_SLUG_PATTERN = re.compile(r"^[a-zA-Z0-9_.:-]{1,80}$")
_COMMON_KEYS = frozenset({"surface", "embedded", "referrer", "viewport"})
_BOOLEAN_KEYS = frozenset({"embedded", "centered", "picked"})
_NUMBER_KEYS = frozenset(
    {
        "latency_ms",
        "returned_nodes",
        "returned_edges",
        "total_nodes",
        "total_edges",
        "hops",
        "query_length",
        "result_count",
        "degree",
        "min_mention_count",
        "duration_seconds",
        "searches",
        "selections",
        "expansions",
        "filter_changes",
    }
)
_ENUM_VALUES: dict[str, frozenset[str]] = {
    "surface": frozenset({"public_graph"}),
    "referrer": frozenset({"direct", "joinlodge", "reddit", "github", "other"}),
    "viewport": frozenset({"compact", "standard", "wide"}),
    "action": frozenset(
        {
            "depth_1",
            "depth_2",
            "depth_3",
            "size_pagerank",
            "size_degree",
            "size_mention_count",
            "color_entity_type",
            "color_community",
            "back_to_network",
            "fit",
            "refresh",
        }
    ),
    "target": frozenset({"community", "joinlodge", "promotion"}),
    "stage": frozenset({"graph_load", "search"}),
    "status": frozenset({"failed"}),
}
_EVENT_KEYS: dict[str, frozenset[str]] = {
    "viewer_loaded": _COMMON_KEYS,
    "graph_loaded": _COMMON_KEYS
    | frozenset(
        {
            "latency_ms",
            "returned_nodes",
            "returned_edges",
            "total_nodes",
            "total_edges",
            "centered",
            "hops",
        }
    ),
    "search": _COMMON_KEYS | frozenset({"query_length", "result_count", "picked"}),
    "node_selected": _COMMON_KEYS | frozenset({"entity_type", "degree"}),
    "neighborhood_opened": _COMMON_KEYS
    | frozenset({"entity_type", "hops", "returned_nodes", "returned_edges"}),
    "filter_changed": _COMMON_KEYS
    | frozenset(
        {
            "entity_types",
            "relationship_types",
            "min_mention_count",
        }
    ),
    "view_changed": _COMMON_KEYS | frozenset({"action"}),
    "cta_clicked": _COMMON_KEYS | frozenset({"target"}),
    "session_ended": _COMMON_KEYS
    | frozenset(
        {
            "duration_seconds",
            "searches",
            "selections",
            "expansions",
            "filter_changes",
        }
    ),
    "error": _COMMON_KEYS | frozenset({"stage", "status"}),
}


class PublicEmbedTelemetryEvent(BaseModel):
    event_type: PublicEmbedEventType
    properties: dict[str, Any] = Field(default_factory=dict)


class PublicEmbedTelemetryBatch(BaseModel):
    session_id: uuid.UUID
    events: list[PublicEmbedTelemetryEvent] = Field(
        min_length=1,
        max_length=_MAX_EVENTS_PER_BATCH,
    )


class PublicEmbedTelemetryAccepted(BaseModel):
    accepted: int


class PublicEmbedTelemetrySummary(BaseModel):
    days: int
    events: int
    sessions: int
    views: int
    graph_loads: int
    searches: int
    selections: int
    neighborhood_expansions: int
    filter_changes: int
    cta_clicks: int
    promotion_clicks: int
    community_clicks: int
    errors: int
    average_session_seconds: float
    top_selected_entity_types: list[dict[str, int | str]]


@public_router.post(
    "/{token}/telemetry",
    response_model=PublicEmbedTelemetryAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def ingest_public_embed_telemetry(
    token: str,
    body: PublicEmbedTelemetryBatch,
) -> PublicEmbedTelemetryAccepted:
    with get_session() as session:
        try:
            token_row = validate_embed_token(session, plaintext=token)
        except EmbedRedeemError as exc:
            raise HTTPException(status_code=404, detail="embed not found") from exc
        if token_row.content_mode != "interactive_network":
            raise HTTPException(status_code=404, detail="embed not found")
        if not _allow_telemetry_events(token_row.id, len(body.events)):
            return PublicEmbedTelemetryAccepted(accepted=0)
        rows = [
            PublicEmbedTelemetry(
                tenant_id=token_row.tenant_id,
                embed_token_id=token_row.id,
                session_id=body.session_id,
                event_type=event.event_type,
                properties=_sanitize_properties(
                    event.event_type,
                    event.properties,
                ),
            )
            for event in body.events
        ]
        session.add_all(rows)
        session.commit()
    return PublicEmbedTelemetryAccepted(accepted=len(rows))


@admin_router.get(
    "/{token_id}/telemetry/summary",
    response_model=PublicEmbedTelemetrySummary,
)
def public_embed_telemetry_summary(
    token_id: uuid.UUID,
    days: int = Query(default=30, ge=1, le=365),
    _user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> PublicEmbedTelemetrySummary:
    cutoff = utc_now() - timedelta(days=days)
    with get_session() as session:
        token = session.get(AssetEmbedToken, token_id)
        if token is None or token.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="token not found")
        aggregates = session.execute(
            _telemetry_summary_sql(),
            {"token_id": token_id, "cutoff": cutoff},
        ).one()
        top_type_rows = session.execute(
            _top_selected_entity_types_sql(),
            {"token_id": token_id, "cutoff": cutoff},
        ).all()
    return PublicEmbedTelemetrySummary(
        days=days,
        events=int(aggregates.events or 0),
        sessions=int(aggregates.sessions or 0),
        views=int(aggregates.views or 0),
        graph_loads=int(aggregates.graph_loads or 0),
        searches=int(aggregates.searches or 0),
        selections=int(aggregates.selections or 0),
        neighborhood_expansions=int(aggregates.neighborhood_expansions or 0),
        filter_changes=int(aggregates.filter_changes or 0),
        cta_clicks=int(aggregates.cta_clicks or 0),
        promotion_clicks=int(aggregates.promotion_clicks or 0),
        community_clicks=int(aggregates.community_clicks or 0),
        errors=int(aggregates.errors or 0),
        average_session_seconds=round(float(aggregates.average_session_seconds or 0), 1),
        top_selected_entity_types=[
            {
                "entity_type": str(row.entity_type),
                "count": int(row._mapping["count"]),
            }
            for row in top_type_rows
        ],
    )


def _sanitize_properties(event_type: str, properties: dict[str, Any]) -> dict[str, Any]:
    allowed = _EVENT_KEYS[event_type]
    sanitized = {
        key: clean
        for key, value in properties.items()
        if key in allowed and (clean := _sanitize_value(key, value)) is not None
    }
    if len(json.dumps(sanitized, separators=(",", ":")).encode()) > _MAX_EVENT_BYTES:
        raise HTTPException(status_code=422, detail="telemetry event is too large")
    return sanitized


def _sanitize_value(key: str, value: object) -> object | None:
    if key in _BOOLEAN_KEYS:
        return value if isinstance(value, bool) else None
    if key in _NUMBER_KEYS and isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(-10_000_000, min(10_000_000, value))
    if key in _ENUM_VALUES and isinstance(value, str):
        return value if value in _ENUM_VALUES[key] else None
    if key == "entity_type" and isinstance(value, str):
        return value if _SLUG_PATTERN.fullmatch(value) else None
    if key in {"entity_types", "relationship_types"} and isinstance(value, list):
        return [
            item for item in value[:32] if isinstance(item, str) and _SLUG_PATTERN.fullmatch(item)
        ]
    return None


def _allow_telemetry_events(token_id: uuid.UUID, event_count: int) -> bool:
    """Bound public writes and drop analytics when the limiter is unavailable."""

    current = time.time()
    minute = int(current // 60)
    key = f"{_RATE_LIMIT_NAMESPACE}:{token_id}:{minute}"
    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
        pipe = client.pipeline(transaction=False)
        pipe.incrby(key, event_count)
        pipe.expire(key, 70, nx=True)
        count, _ = pipe.execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("public embed telemetry limiter unavailable; dropping events: %s", exc)
        return False
    return int(count) <= _MAX_EVENTS_PER_TOKEN_MINUTE


def _telemetry_summary_sql():
    return text(
        """
        SELECT
          count(*)::bigint AS events,
          count(DISTINCT session_id)::bigint AS sessions,
          count(*) FILTER (WHERE event_type = 'viewer_loaded')::bigint AS views,
          count(*) FILTER (WHERE event_type = 'graph_loaded')::bigint AS graph_loads,
          count(*) FILTER (WHERE event_type = 'search')::bigint AS searches,
          count(*) FILTER (WHERE event_type = 'node_selected')::bigint AS selections,
          count(*) FILTER (
            WHERE event_type = 'neighborhood_opened'
          )::bigint AS neighborhood_expansions,
          count(*) FILTER (WHERE event_type = 'filter_changed')::bigint AS filter_changes,
          count(*) FILTER (WHERE event_type = 'cta_clicked')::bigint AS cta_clicks,
          count(*) FILTER (
            WHERE event_type = 'cta_clicked'
              AND properties ->> 'target' = 'promotion'
          )::bigint AS promotion_clicks,
          count(*) FILTER (
            WHERE event_type = 'cta_clicked'
              AND properties ->> 'target' = 'community'
          )::bigint AS community_clicks,
          count(*) FILTER (WHERE event_type = 'error')::bigint AS errors,
          coalesce(
            avg((properties ->> 'duration_seconds')::numeric) FILTER (
              WHERE event_type = 'session_ended'
                AND jsonb_typeof(properties -> 'duration_seconds') = 'number'
            ),
            0
          ) AS average_session_seconds
        FROM public_embed_telemetry
        WHERE embed_token_id = :token_id
          AND created_at >= :cutoff
        """
    )


def _top_selected_entity_types_sql():
    return text(
        """
        SELECT properties ->> 'entity_type' AS entity_type, count(*)::bigint AS count
        FROM public_embed_telemetry
        WHERE embed_token_id = :token_id
          AND created_at >= :cutoff
          AND event_type = 'node_selected'
          AND nullif(properties ->> 'entity_type', '') IS NOT NULL
        GROUP BY properties ->> 'entity_type'
        ORDER BY count(*) DESC, properties ->> 'entity_type'
        LIMIT 8
        """
    )


__all__ = [
    "PublicEmbedTelemetryBatch",
    "PublicEmbedTelemetrySummary",
    "admin_router",
    "public_router",
]
