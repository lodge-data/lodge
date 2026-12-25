"""Helpers for agent-emitted provenance records."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent._citation_refs import parse_asset_refs
from backend.core.agent.contracts import AgentInvocationContext
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.lineage.service import record_citations

EDGE_TYPE_AGENT_ACTION = "agent_action"
EDGE_TYPE_GENERATED_FROM = "generated_from"


def emitter_from_invocation(
    context: AgentInvocationContext | None,
    *,
    fallback_user_id: uuid.UUID | None = None,
) -> EmitterEnvelope:
    return EmitterEnvelope(
        emitter_kind=EMITTER_KIND_AGENT,
        user_id=context.user_id if context and context.user_id is not None else fallback_user_id,
        model_id=context.model_id if context else None,
        conversation_id=context.conversation_id if context else None,
        tool_name=context.tool_name if context else None,
        turn_index=context.turn_index if context else None,
        extra={
            "tool_call_id": context.tool_call_id,
        }
        if context and context.tool_call_id
        else {},
    )


def conversation_locator(context: AgentInvocationContext | None) -> dict[str, Any] | None:
    if context is None:
        return None
    locator: dict[str, Any] = {}
    if context.turn_index is not None:
        locator["turn_index"] = context.turn_index
    if context.tool_call_id:
        locator["tool_call_id"] = context.tool_call_id
    return locator or None


def ai_provenance_metadata(
    *,
    origin_class: str,
    mark_type: str,
    traceability: str,
    action: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ai_provenance": {
            "origin_class": origin_class,
            "mark_type": mark_type,
            "traceability": traceability,
            "action": action,
        }
    }
    if extra:
        payload["ai_provenance"].update(extra)
    return payload


def record_agent_action(
    session: Session,
    *,
    context: AgentInvocationContext | None,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    action: str,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    target_locator: dict[str, Any] | None = None,
    origin_class: str = "action_only",
    mark_type: str = "action",
    traceability: str = "exact",
    extra: dict[str, Any] | None = None,
) -> bool:
    if context is None or context.conversation_id is None:
        return False
    record_edge(
        session,
        upstream_kind=AssetKind.CONVERSATION,
        upstream_id=context.conversation_id,
        downstream_kind=target_kind,
        downstream_id=target_id,
        edge_type=EDGE_TYPE_AGENT_ACTION,
        edge_metadata=ai_provenance_metadata(
            origin_class=origin_class,
            mark_type=mark_type,
            traceability=traceability,
            action=action,
            extra=extra,
        ),
        locator=conversation_locator(context),
        downstream_locator=target_locator,
        tenant_id=tenant_id,
        emitter=emitter_from_invocation(context, fallback_user_id=user_id),
    )
    return True


def record_direct_generation(
    session: Session,
    *,
    context: AgentInvocationContext | None,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    action: str,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    target_locator: dict[str, Any] | None,
    traceability: str,
    extra: dict[str, Any] | None = None,
) -> bool:
    if context is None or context.conversation_id is None:
        return False
    record_edge(
        session,
        upstream_kind=AssetKind.CONVERSATION,
        upstream_id=context.conversation_id,
        downstream_kind=target_kind,
        downstream_id=target_id,
        edge_type=EDGE_TYPE_GENERATED_FROM,
        edge_metadata=ai_provenance_metadata(
            origin_class="ai_direct",
            mark_type="content",
            traceability=traceability,
            action=action,
            extra=extra,
        ),
        locator=conversation_locator(context),
        downstream_locator=target_locator,
        tenant_id=tenant_id,
        emitter=emitter_from_invocation(context, fallback_user_id=user_id),
    )
    return True


def record_asset_ref_citations(
    session: Session,
    *,
    raw_asset_refs: Any,
    default_edge_type: str,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    target_locator: dict[str, Any] | None,
    context: AgentInvocationContext | None,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    expected_project_id: uuid.UUID | None,
) -> int:
    sources = parse_asset_refs(raw_asset_refs, default_edge_type=default_edge_type)
    if not sources:
        return 0
    edges = record_citations(
        session,
        target_kind=target_kind,
        target_id=target_id,
        target_locator=target_locator,
        sources=sources,
        emitter=emitter_from_invocation(context, fallback_user_id=user_id),
        tenant_id=tenant_id,
        expected_project_id=expected_project_id,
    )
    return len(edges)


def provenance_marker(result: dict[str, Any], *, records: int) -> dict[str, Any]:
    marked = dict(result)
    marked["_provenance"] = {"emitted": records > 0, "records": records}
    return marked


def provenance_emitted(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    marker = result.get("_provenance")
    return isinstance(marker, dict) and marker.get("emitted") is True
